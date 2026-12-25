<?php

namespace App\Services\Research;

use App\Models\AuditEvent;
use App\Models\MarketDataset;
use Carbon\CarbonImmutable;
use Illuminate\Support\Facades\DB;
use InvalidArgumentException;
use Throwable;

class MarketDatasetRegistry
{
    public function __construct(
        private readonly SafePathValidator $pathValidator,
        private readonly AuditEventService $audit,
    ) {
    }

    /**
     * Validate and register an immutable historical market dataset.
     *
     * @param  array<string, mixed>  $input
     */
    public function register(array $input, ?string $correlationId = null): MarketDataset
    {
        try {
            $symbol = strtoupper(trim((string) ($input['symbol'] ?? '')));
            if ($symbol === '' || preg_match('/^[A-Z0-9._\-]{2,32}$/', $symbol) !== 1) {
                throw new InvalidArgumentException('Invalid market instrument symbol.');
            }

            $timeframe = strtoupper(trim((string) ($input['timeframe'] ?? '')));
            $allowedTimeframes = (array) config('confluence.allowed_timeframes', MarketDataset::ALLOWED_TIMEFRAMES);
            if (! in_array($timeframe, $allowedTimeframes, true)) {
                throw new InvalidArgumentException(
                    "Unsupported timeframe [{$timeframe}]. Allowed: ".implode(', ', $allowedTimeframes)
                );
            }

            $source = strtolower(trim((string) ($input['source'] ?? 'mt5')));
            $allowedSources = (array) config('confluence.allowed_sources', ['mt5', 'parquet', 'csv', 'local_archive']);
            if (! in_array($source, $allowedSources, true)) {
                throw new InvalidArgumentException("Unsupported dataset source [{$source}].");
            }

            $periodStartRaw = $input['period_start'] ?? null;
            $periodEndRaw = $input['period_end'] ?? null;
            if ($periodStartRaw === null || $periodEndRaw === null) {
                throw new InvalidArgumentException('Both period_start and period_end are required.');
            }

            $periodStart = CarbonImmutable::parse((string) $periodStartRaw)->utc();
            $periodEnd = CarbonImmutable::parse((string) $periodEndRaw)->utc();
            if ($periodEnd->lessThanOrEqualTo($periodStart)) {
                throw new InvalidArgumentException('Dataset period_end must be strictly after period_start.');
            }

            $barCount = filter_var($input['bar_count'] ?? null, FILTER_VALIDATE_INT);
            if ($barCount === false || $barCount < 1) {
                throw new InvalidArgumentException('Dataset bar_count must be a positive integer.');
            }

            $storagePath = $this->pathValidator->assertExistingFileWithinRoot((string) ($input['storage_path'] ?? ''));

            $actualSha256 = hash_file('sha256', $storagePath);
            if ($actualSha256 === false) {
                throw new InvalidArgumentException("Unable to compute SHA-256 checksum for [{$storagePath}].");
            }

            $providedSha256 = isset($input['sha256']) && $input['sha256'] !== ''
                ? strtolower(trim((string) $input['sha256']))
                : null;

            if ($providedSha256 !== null) {
                if (preg_match('/^[a-f0-9]{64}$/', $providedSha256) !== 1) {
                    throw new InvalidArgumentException('Provided sha256 checksum must be a 64-character hex digest.');
                }

                if (! hash_equals($actualSha256, $providedSha256)) {
                    throw new InvalidArgumentException('Provided sha256 checksum does not match file on disk.');
                }
            }

            $status = (string) ($input['status'] ?? MarketDataset::STATUS_REGISTERED);
            if (! in_array($status, MarketDataset::ALLOWED_STATUSES, true)) {
                throw new InvalidArgumentException("Invalid dataset status [{$status}].");
            }

            $metadata = $input['metadata'] ?? null;
            if ($metadata !== null && ! is_array($metadata)) {
                throw new InvalidArgumentException('Dataset metadata must be an associative array or null.');
            }

            $sourceServer = isset($input['source_server']) ? trim((string) $input['source_server']) : null;
            if ($sourceServer === '') {
                $sourceServer = null;
            }
        } catch (Throwable $e) {
            $this->audit->record(
                eventType: AuditEventService::EVENT_DATASET_VALIDATION_FAILED,
                context: [
                    'symbol' => isset($input['symbol']) ? (string) $input['symbol'] : null,
                    'timeframe' => isset($input['timeframe']) ? (string) $input['timeframe'] : null,
                    'reason' => $e->getMessage(),
                ],
                severity: AuditEvent::SEVERITY_WARNING,
                subjectType: MarketDataset::class,
                correlationId: $correlationId,
            );

            throw $e;
        }

        return DB::transaction(function () use (
            $symbol,
            $timeframe,
            $source,
            $sourceServer,
            $status,
            $periodStart,
            $periodEnd,
            $barCount,
            $storagePath,
            $actualSha256,
            $metadata,
            $correlationId
        ): MarketDataset {
            $dataset = new MarketDataset();
            $dataset->symbol = $symbol;
            $dataset->timeframe = $timeframe;
            $dataset->source = $source;
            $dataset->source_server = $sourceServer;
            $dataset->status = $status;
            $dataset->period_start = $periodStart;
            $dataset->period_end = $periodEnd;
            $dataset->bar_count = $barCount;
            $dataset->storage_path = $storagePath;
            $dataset->sha256 = $actualSha256;
            $dataset->metadata = $metadata;
            $dataset->save();

            $this->audit->record(
                eventType: AuditEventService::EVENT_DATASET_IMPORTED,
                context: [
                    'symbol' => $dataset->symbol,
                    'timeframe' => $dataset->timeframe,
                    'source' => $dataset->source,
                    'bar_count' => $dataset->bar_count,
                    'sha256' => $dataset->sha256,
                ],
                severity: AuditEvent::SEVERITY_INFO,
                subjectType: MarketDataset::class,
                subjectIdentifier: $dataset->uuid,
                correlationId: $correlationId,
            );

            return $dataset;
        });
    }

    /**
     * Mark a registered dataset as validated after integrity checks pass.
     *
     * @param  array<string, mixed>  $validationSummary
     */
    public function markValidated(
        MarketDataset $dataset,
        array $validationSummary = [],
        ?string $correlationId = null
    ): MarketDataset {
        $this->pathValidator->assertExistingFileWithinRoot($dataset->storage_path);

        return DB::transaction(function () use ($dataset, $validationSummary, $correlationId): MarketDataset {
            $metadata = $dataset->metadata ?? [];
            $metadata['validation'] = $validationSummary;

            $dataset->status = MarketDataset::STATUS_VALIDATED;
            $dataset->metadata = $metadata;
            $dataset->save();

            $this->audit->record(
                eventType: AuditEventService::EVENT_DATASET_VALIDATED,
                context: [
                    'symbol' => $dataset->symbol,
                    'timeframe' => $dataset->timeframe,
                    'summary' => $validationSummary,
                ],
                subjectType: MarketDataset::class,
                subjectIdentifier: $dataset->uuid,
                correlationId: $correlationId,
            );

            return $dataset;
        });
    }

    /**
     * Mark a dataset invalid when data-quality checks detect critical corruption.
     */
    public function markInvalid(
        MarketDataset $dataset,
        string $reason,
        ?string $correlationId = null
    ): MarketDataset {
        $reason = trim($reason);
        if ($reason === '') {
            throw new InvalidArgumentException('Invalidation reason is required.');
        }

        return DB::transaction(function () use ($dataset, $reason, $correlationId): MarketDataset {
            $metadata = $dataset->metadata ?? [];
            $metadata['invalidation_reason'] = $reason;

            $dataset->status = MarketDataset::STATUS_INVALID;
            $dataset->metadata = $metadata;
            $dataset->save();

            $this->audit->record(
                eventType: AuditEventService::EVENT_DATASET_VALIDATION_FAILED,
                context: [
                    'symbol' => $dataset->symbol,
                    'timeframe' => $dataset->timeframe,
                    'reason' => $reason,
                ],
                severity: AuditEvent::SEVERITY_WARNING,
                subjectType: MarketDataset::class,
                subjectIdentifier: $dataset->uuid,
                correlationId: $correlationId,
            );

            return $dataset;
        });
    }
}
