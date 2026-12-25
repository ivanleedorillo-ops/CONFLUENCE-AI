<?php

namespace App\Services\Research;

use App\Models\Strategy;
use DomainException;
use Illuminate\Support\Facades\DB;
use InvalidArgumentException;

class StrategyRegistry
{
    public function __construct(
        private readonly AuditEventService $audit,
    ) {
    }

    /**
     * Register a strategy or automatically mint the next sequential version without
     * overwriting any previously stored version.
     *
     * @param  array<string, mixed>  $input
     */
    public function register(array $input, ?string $correlationId = null): Strategy
    {
        $name = trim((string) ($input['name'] ?? ''));
        if ($name === '' || strlen($name) > 150) {
            throw new InvalidArgumentException('Strategy name must be between 1 and 150 characters.');
        }

        $status = (string) ($input['status'] ?? Strategy::STATUS_DRAFT);
        if (! in_array($status, Strategy::ALLOWED_STATUSES, true)) {
            throw new InvalidArgumentException("Unsupported strategy status [{$status}].");
        }

        $parameters = $input['parameters'] ?? null;
        if ($parameters !== null && ! is_array($parameters)) {
            throw new InvalidArgumentException('Strategy parameters must be an array or null.');
        }

        $codeSha256 = isset($input['code_sha256']) && $input['code_sha256'] !== ''
            ? strtolower(trim((string) $input['code_sha256']))
            : null;
        if ($codeSha256 !== null && preg_match('/^[a-f0-9]{64}$/', $codeSha256) !== 1) {
            throw new InvalidArgumentException('Strategy code_sha256 must be a valid 64-character hex digest.');
        }

        $implementationRef = isset($input['implementation_ref']) ? trim((string) $input['implementation_ref']) ?: null : null;
        $description = isset($input['description']) ? trim((string) $input['description']) ?: null : null;

        return DB::transaction(function () use (
            $name,
            $status,
            $parameters,
            $codeSha256,
            $implementationRef,
            $description,
            $correlationId
        ): Strategy {
            $latestVersion = Strategy::query()
                ->where('name', $name)
                ->lockForUpdate()
                ->max('version');

            $nextVersion = $latestVersion === null ? 1 : ((int) $latestVersion) + 1;

            $strategy = new Strategy();
            $strategy->name = $name;
            $strategy->version = $nextVersion;
            $strategy->description = $description;
            $strategy->status = $status;
            $strategy->implementation_ref = $implementationRef;
            $strategy->code_sha256 = $codeSha256;
            $strategy->parameters = $parameters;
            $strategy->save();

            $this->audit->record(
                eventType: $nextVersion === 1
                    ? AuditEventService::EVENT_STRATEGY_REGISTERED
                    : AuditEventService::EVENT_STRATEGY_VERSION_CREATED,
                context: [
                    'name' => $strategy->name,
                    'version' => $strategy->version,
                    'status' => $strategy->status,
                    'implementation_ref' => $strategy->implementation_ref,
                ],
                subjectType: Strategy::class,
                subjectIdentifier: $strategy->uuid,
                correlationId: $correlationId,
            );

            return $strategy;
        });
    }

    /**
     * Update a strategy definition ONLY if no experiment has evaluated this version yet.
     * Once evaluated, a new version must be registered instead of mutating history.
     *
     * @param  array<string, mixed>  $changes
     */
    public function updateUnevaluatedDraft(Strategy $strategy, array $changes): Strategy
    {
        if ($strategy->experiments()->exists()) {
            throw new DomainException(
                "Strategy [{$strategy->name} v{$strategy->version}] has already been evaluated in an experiment and cannot be overwritten. Register a new version instead."
            );
        }

        if (array_key_exists('description', $changes)) {
            $strategy->description = $changes['description'] !== null ? trim((string) $changes['description']) : null;
        }

        if (array_key_exists('implementation_ref', $changes)) {
            $strategy->implementation_ref = $changes['implementation_ref'] !== null ? trim((string) $changes['implementation_ref']) : null;
        }

        if (array_key_exists('code_sha256', $changes)) {
            $sha = $changes['code_sha256'] !== null ? strtolower(trim((string) $changes['code_sha256'])) : null;
            if ($sha !== null && preg_match('/^[a-f0-9]{64}$/', $sha) !== 1) {
                throw new InvalidArgumentException('Strategy code_sha256 must be a valid 64-character hex digest.');
            }
            $strategy->code_sha256 = $sha;
        }

        if (array_key_exists('parameters', $changes)) {
            if ($changes['parameters'] !== null && ! is_array($changes['parameters'])) {
                throw new InvalidArgumentException('Strategy parameters must be an array or null.');
            }
            $strategy->parameters = $changes['parameters'];
        }

        $strategy->save();

        return $strategy;
    }

    public function transitionStatus(
        Strategy $strategy,
        string $newStatus,
        ?string $correlationId = null
    ): Strategy {
        if (! in_array($newStatus, Strategy::ALLOWED_STATUSES, true)) {
            throw new InvalidArgumentException("Unsupported strategy status [{$newStatus}].");
        }

        $previousStatus = $strategy->status;
        if ($previousStatus === $newStatus) {
            return $strategy;
        }

        return DB::transaction(function () use ($strategy, $previousStatus, $newStatus, $correlationId): Strategy {
            $strategy->status = $newStatus;
            $strategy->save();

            $this->audit->record(
                eventType: AuditEventService::EVENT_STRATEGY_STATUS_CHANGED,
                context: [
                    'name' => $strategy->name,
                    'version' => $strategy->version,
                    'from' => $previousStatus,
                    'to' => $newStatus,
                ],
                subjectType: Strategy::class,
                subjectIdentifier: $strategy->uuid,
                correlationId: $correlationId,
            );

            return $strategy;
        });
    }
}
