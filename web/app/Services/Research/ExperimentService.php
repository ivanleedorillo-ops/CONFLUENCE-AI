<?php

namespace App\Services\Research;

use App\Models\AuditEvent;
use App\Models\BacktestRun;
use App\Models\Experiment;
use App\Models\MarketDataset;
use App\Models\ResearchAgent;
use App\Models\Strategy;
use DomainException;
use Illuminate\Support\Facades\DB;
use InvalidArgumentException;

class ExperimentService
{
    /**
     * Explicit finite state machine for experiment lifecycle transitions.
     *
     * @var array<string, list<string>>
     */
    private const ALLOWED_TRANSITIONS = [
        Experiment::STATUS_PENDING => [
            Experiment::STATUS_RUNNING,
            Experiment::STATUS_CANCELLED,
        ],
        Experiment::STATUS_RUNNING => [
            Experiment::STATUS_COMPLETED,
            Experiment::STATUS_FAILED,
            Experiment::STATUS_CANCELLED,
        ],
        Experiment::STATUS_COMPLETED => [],
        Experiment::STATUS_FAILED => [],
        Experiment::STATUS_CANCELLED => [],
    ];

    public function __construct(
        private readonly SafePathValidator $pathValidator,
        private readonly AuditEventService $audit,
    ) {
    }

    /**
     * Create a pending experiment pinned to an identifiable strategy version and dataset.
     *
     * @param  array<string, mixed>  $input
     */
    public function create(
        Strategy $strategy,
        MarketDataset $dataset,
        array $input,
        ?ResearchAgent $agent = null,
        ?string $correlationId = null
    ): Experiment {
        if ($dataset->status === MarketDataset::STATUS_INVALID) {
            throw new DomainException("Cannot create an experiment using invalid dataset [{$dataset->uuid}].");
        }

        if (in_array($strategy->status, [Strategy::STATUS_DEPRECATED, Strategy::STATUS_ARCHIVED], true)) {
            throw new DomainException("Cannot create an experiment using {$strategy->status} strategy [{$strategy->name} v{$strategy->version}].");
        }

        $name = trim((string) ($input['name'] ?? ''));
        if ($name === '' || strlen($name) > 150) {
            throw new InvalidArgumentException('Experiment name must be between 1 and 150 characters.');
        }

        $randomSeed = null;
        if (array_key_exists('random_seed', $input) && $input['random_seed'] !== null) {
            $seed = filter_var($input['random_seed'], FILTER_VALIDATE_INT);
            if ($seed === false || $seed < 0) {
                throw new InvalidArgumentException('Experiment random_seed must be a non-negative integer.');
            }
            $randomSeed = $seed;
        }

        $configuration = $input['configuration'] ?? [];
        if (! is_array($configuration)) {
            throw new InvalidArgumentException('Experiment configuration must be an array.');
        }

        // Pin immutable provenance metadata referencing the exact strategy version and dataset.
        $configuration['provenance'] = [
            'strategy_uuid' => $strategy->uuid,
            'strategy_name' => $strategy->name,
            'strategy_version' => $strategy->version,
            'dataset_uuid' => $dataset->uuid,
            'dataset_sha256' => $dataset->sha256,
            'research_only' => true,
        ];

        $resultsPath = null;
        if (isset($input['results_path']) && trim((string) $input['results_path']) !== '') {
            $resultsPath = $this->pathValidator->assertSafePathWithinRoot((string) $input['results_path']);
        }

        return DB::transaction(function () use (
            $strategy,
            $dataset,
            $agent,
            $name,
            $randomSeed,
            $configuration,
            $resultsPath,
            $correlationId
        ): Experiment {
            $experiment = new Experiment();
            $experiment->strategy_id = $strategy->id;
            $experiment->market_dataset_id = $dataset->id;
            $experiment->research_agent_id = $agent?->id;
            $experiment->name = $name;
            $experiment->status = Experiment::STATUS_PENDING;
            $experiment->random_seed = $randomSeed;
            $experiment->configuration = $configuration;
            $experiment->results_path = $resultsPath;
            $experiment->save();

            $this->audit->record(
                eventType: AuditEventService::EVENT_EXPERIMENT_CREATED,
                context: [
                    'experiment_name' => $experiment->name,
                    'strategy_uuid' => $strategy->uuid,
                    'strategy_version' => $strategy->version,
                    'dataset_uuid' => $dataset->uuid,
                    'random_seed' => $experiment->random_seed,
                ],
                subjectType: Experiment::class,
                subjectIdentifier: $experiment->uuid,
                agent: $agent,
                correlationId: $correlationId,
            );

            return $experiment;
        });
    }

    /**
     * Atomically start a pending experiment, preventing duplicate execution.
     */
    public function start(Experiment $experiment, ?string $correlationId = null): Experiment
    {
        return DB::transaction(function () use ($experiment, $correlationId): Experiment {
            $locked = Experiment::query()->whereKey($experiment->id)->lockForUpdate()->firstOrFail();

            $this->assertTransitionAllowed($locked->status, Experiment::STATUS_RUNNING);

            $hasRunningBacktest = BacktestRun::query()
                ->where('experiment_id', $locked->id)
                ->where('status', BacktestRun::STATUS_RUNNING)
                ->exists();

            if ($hasRunningBacktest) {
                throw new DomainException("Experiment [{$locked->uuid}] already has a running backtest.");
            }

            $locked->status = Experiment::STATUS_RUNNING;
            $locked->started_at = now();
            $locked->finished_at = null;
            $locked->save();

            $this->audit->record(
                eventType: AuditEventService::EVENT_EXPERIMENT_STARTED,
                context: [
                    'experiment_name' => $locked->name,
                    'started_at' => $locked->started_at?->toIso8601String(),
                ],
                subjectType: Experiment::class,
                subjectIdentifier: $locked->uuid,
                agent: $locked->researchAgent,
                correlationId: $correlationId,
            );

            return $locked;
        });
    }

    public function complete(
        Experiment $experiment,
        ?string $resultsPath = null,
        ?string $correlationId = null
    ): Experiment {
        $validatedPath = null;
        if ($resultsPath !== null && trim($resultsPath) !== '') {
            $validatedPath = $this->pathValidator->assertSafePathWithinRoot($resultsPath);
        }

        return DB::transaction(function () use ($experiment, $validatedPath, $correlationId): Experiment {
            $locked = Experiment::query()->whereKey($experiment->id)->lockForUpdate()->firstOrFail();
            $this->assertTransitionAllowed($locked->status, Experiment::STATUS_COMPLETED);

            $locked->status = Experiment::STATUS_COMPLETED;
            $locked->finished_at = now();
            if ($validatedPath !== null) {
                $locked->results_path = $validatedPath;
            }
            $locked->save();

            $this->audit->record(
                eventType: AuditEventService::EVENT_EXPERIMENT_COMPLETED,
                context: [
                    'experiment_name' => $locked->name,
                    'finished_at' => $locked->finished_at?->toIso8601String(),
                    'results_path' => $locked->results_path,
                ],
                subjectType: Experiment::class,
                subjectIdentifier: $locked->uuid,
                agent: $locked->researchAgent,
                correlationId: $correlationId,
            );

            return $locked;
        });
    }

    public function fail(
        Experiment $experiment,
        string $reason,
        ?string $correlationId = null
    ): Experiment {
        $reason = trim($reason);
        if ($reason === '') {
            throw new InvalidArgumentException('Failure reason is required.');
        }

        return DB::transaction(function () use ($experiment, $reason, $correlationId): Experiment {
            $locked = Experiment::query()->whereKey($experiment->id)->lockForUpdate()->firstOrFail();
            $this->assertTransitionAllowed($locked->status, Experiment::STATUS_FAILED);

            $locked->status = Experiment::STATUS_FAILED;
            $locked->finished_at = now();
            $locked->save();

            $this->audit->record(
                eventType: AuditEventService::EVENT_EXPERIMENT_FAILED,
                context: [
                    'experiment_name' => $locked->name,
                    'reason' => $reason,
                ],
                severity: AuditEvent::SEVERITY_ERROR,
                subjectType: Experiment::class,
                subjectIdentifier: $locked->uuid,
                agent: $locked->researchAgent,
                correlationId: $correlationId,
            );

            return $locked;
        });
    }

    public function cancel(
        Experiment $experiment,
        ?string $reason = null,
        ?string $correlationId = null
    ): Experiment {
        return DB::transaction(function () use ($experiment, $reason, $correlationId): Experiment {
            $locked = Experiment::query()->whereKey($experiment->id)->lockForUpdate()->firstOrFail();
            $this->assertTransitionAllowed($locked->status, Experiment::STATUS_CANCELLED);

            $locked->status = Experiment::STATUS_CANCELLED;
            $locked->finished_at = now();
            $locked->save();

            $this->audit->record(
                eventType: AuditEventService::EVENT_EXPERIMENT_CANCELLED,
                context: [
                    'experiment_name' => $locked->name,
                    'reason' => $reason,
                ],
                severity: AuditEvent::SEVERITY_WARNING,
                subjectType: Experiment::class,
                subjectIdentifier: $locked->uuid,
                agent: $locked->researchAgent,
                correlationId: $correlationId,
            );

            return $locked;
        });
    }

    public function canTransition(string $from, string $to): bool
    {
        return in_array($to, self::ALLOWED_TRANSITIONS[$from] ?? [], true);
    }

    private function assertTransitionAllowed(string $from, string $to): void
    {
        if (! $this->canTransition($from, $to)) {
            throw new DomainException("Invalid experiment state transition from [{$from}] to [{$to}].");
        }
    }
}
