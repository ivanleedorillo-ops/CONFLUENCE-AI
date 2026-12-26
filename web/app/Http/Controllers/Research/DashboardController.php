<?php

namespace App\Http\Controllers\Research;

use App\Http\Controllers\Controller;
use App\Models\AuditEvent;
use App\Models\BacktestRun;
use App\Models\Experiment;
use App\Models\MarketDataset;
use App\Models\ResearchAgent;
use App\Models\Strategy;
use App\Services\Research\PythonEngineBridge;
use App\Services\Research\SafePathValidator;
use Illuminate\Http\JsonResponse;
use Illuminate\Support\Facades\DB;
use Inertia\Inertia;
use Inertia\Response;
use Throwable;

class DashboardController extends Controller
{
    public function __construct(
        private readonly PythonEngineBridge $engineBridge,
        private readonly SafePathValidator $pathValidator,
    ) {
    }

    public function index(): Response
    {
        $datasets = MarketDataset::query()
            ->orderByDesc('created_at')
            ->get()
            ->map(fn (MarketDataset $d) => [
                'uuid' => $d->uuid,
                'symbol' => $d->symbol,
                'timeframe' => $d->timeframe,
                'source' => $d->source,
                'status' => $d->status,
                'period_start' => $d->period_start?->toIso8601String(),
                'period_end' => $d->period_end?->toIso8601String(),
                'bar_count' => $d->bar_count,
                'sha256_short' => $d->sha256 ? substr($d->sha256, 0, 12) : null,
                'validation' => $d->metadata['validation'] ?? null,
                'created_at' => $d->created_at?->toIso8601String(),
            ])
            ->values();

        $agents = ResearchAgent::query()
            ->orderBy('role')
            ->orderBy('name')
            ->get()
            ->map(fn (ResearchAgent $a) => [
                'uuid' => $a->uuid,
                'name' => $a->name,
                'role' => $a->role,
                'provider' => $a->provider,
                'model' => $a->model,
                'status' => $a->status,
                'last_active_at' => $a->last_active_at?->toIso8601String(),
            ])
            ->values();

        $strategies = Strategy::query()
            ->withCount('experiments')
            ->orderBy('name')
            ->orderByDesc('version')
            ->get()
            ->map(fn (Strategy $s) => [
                'uuid' => $s->uuid,
                'name' => $s->name,
                'version' => $s->version,
                'description' => $s->description,
                'status' => $s->status,
                'implementation_ref' => $s->implementation_ref,
                'parameters' => $s->parameters ?? [],
                'experiments_count' => $s->experiments_count,
                'created_at' => $s->created_at?->toIso8601String(),
            ])
            ->values();

        $experiments = Experiment::query()
            ->with(['strategy', 'marketDataset', 'researchAgent', 'backtestRuns'])
            ->orderByDesc('created_at')
            ->limit(50)
            ->get()
            ->map(function (Experiment $e) {
                $latestRun = $e->backtestRuns->sortByDesc('id')->first();

                return [
                    'uuid' => $e->uuid,
                    'name' => $e->name,
                    'status' => $e->status,
                    'random_seed' => $e->random_seed,
                    'strategy' => $e->strategy ? [
                        'uuid' => $e->strategy->uuid,
                        'name' => $e->strategy->name,
                        'version' => $e->strategy->version,
                    ] : null,
                    'dataset' => $e->marketDataset ? [
                        'uuid' => $e->marketDataset->uuid,
                        'symbol' => $e->marketDataset->symbol,
                        'timeframe' => $e->marketDataset->timeframe,
                        'bar_count' => $e->marketDataset->bar_count,
                    ] : null,
                    'agent' => $e->researchAgent ? [
                        'uuid' => $e->researchAgent->uuid,
                        'name' => $e->researchAgent->name,
                        'role' => $e->researchAgent->role,
                    ] : null,
                    'started_at' => $e->started_at?->toIso8601String(),
                    'finished_at' => $e->finished_at?->toIso8601String(),
                    'created_at' => $e->created_at?->toIso8601String(),
                    'lab_mode' => (bool) ($e->configuration['lab_mode'] ?? false) || isset($latestRun?->metrics['ai_lab']),
                    'ai_provider' => $e->configuration['ai_provider'] ?? 'local_deterministic',
                    'ai_model' => $e->configuration['ai_model'] ?? 'local-deterministic-v1',
                    'cycle_status' => $latestRun?->metrics['ai_lab']['cycle_status']
                        ?? ((((int) ($latestRun?->metrics['ai_lab']['api_usage']['fallback_count'] ?? 0)) > 0) ? 'completed_degraded' : null),
                    'degraded' => (bool) (
                        $latestRun?->metrics['ai_lab']['degraded']
                        ?? (((int) ($latestRun?->metrics['ai_lab']['api_usage']['fallback_count'] ?? 0)) > 0)
                    ),
                    'degraded_reason' => $latestRun?->metrics['ai_lab']['degraded_reason'] ?? null,
                    'agent_execution_summary' => $latestRun?->metrics['ai_lab']['agent_execution_summary'] ?? null,
                    'evidence_validation_status' => $latestRun?->metrics['ai_lab']['evidence_validation_summary']['status'] ?? null,
                    'evidence_contradiction_count' => (int) ($latestRun?->metrics['ai_lab']['evidence_contradiction_count'] ?? 0),
                    'parameters_pinned' => (bool) ($latestRun?->metrics['ai_lab']['parameters_pinned'] ?? ($e->configuration['pin_params'] ?? false)),
                    'hard_budget_maintained' => $latestRun?->metrics['ai_lab']['hard_budget_maintained'] ?? null,
                    'holdout_previously_inspected' => $latestRun?->metrics['ai_lab']['holdout_exposure']['holdout_previously_inspected'] ?? null,
                    'latest_run' => $latestRun ? $this->serializeRun($latestRun) : null,
                ];
            })
            ->values();

        $backtestRuns = BacktestRun::query()
            ->with(['experiment.strategy', 'experiment.marketDataset'])
            ->orderByDesc('created_at')
            ->limit(50)
            ->get()
            ->map(fn (BacktestRun $r) => array_merge($this->serializeRun($r), [
                'experiment_uuid' => $r->experiment?->uuid,
                'experiment_name' => $r->experiment?->name,
                'strategy_name' => $r->experiment?->strategy?->name,
                'strategy_version' => $r->experiment?->strategy?->version,
                'symbol' => $r->experiment?->marketDataset?->symbol,
                'timeframe' => $r->experiment?->marketDataset?->timeframe,
            ]))
            ->values();

        $auditEvents = AuditEvent::query()
            ->with('researchAgent')
            ->orderByDesc('occurred_at')
            ->orderByDesc('id')
            ->limit(50)
            ->get()
            ->map(fn (AuditEvent $ev) => [
                'uuid' => $ev->uuid,
                'event_type' => $ev->event_type,
                'severity' => $ev->severity,
                'actor_type' => $ev->actor_type,
                'actor_identifier' => $ev->actor_identifier,
                'subject_type' => $ev->subject_type ? class_basename($ev->subject_type) : null,
                'subject_identifier' => $ev->subject_identifier,
                'context' => $ev->context ?? [],
                'occurred_at' => $ev->occurred_at?->toIso8601String(),
            ])
            ->values();

        $researchMemory = $this->readResearchMemoryEntries(40);
        $systemHealth = $this->collectSystemHealth();
        $labState = $this->collectLabAndWorkerState();

        $overview = [
            'datasets_total' => MarketDataset::count(),
            'datasets_validated' => MarketDataset::where('status', MarketDataset::STATUS_VALIDATED)->count(),
            'strategies_total' => Strategy::count(),
            'agents_total' => ResearchAgent::count(),
            'experiments_total' => Experiment::count(),
            'experiments_completed' => Experiment::where('status', Experiment::STATUS_COMPLETED)->count(),
            'experiments_failed' => Experiment::where('status', Experiment::STATUS_FAILED)->count(),
            'backtests_completed' => BacktestRun::where('status', BacktestRun::STATUS_COMPLETED)->count(),
            'audit_events_total' => AuditEvent::count(),
            'memory_entries_total' => count($researchMemory),
        ];

        return Inertia::render('Dashboard', [
            'overview' => $overview,
            'datasets' => $datasets,
            'agents' => $agents,
            'strategies' => $strategies,
            'experiments' => $experiments,
            'backtestRuns' => $backtestRuns,
            'researchMemory' => $researchMemory,
            'auditEvents' => $auditEvents,
            'systemHealth' => $systemHealth,
            'labState' => $labState,
        ]);
    }

    public function health(): JsonResponse
    {
        return response()->json($this->collectSystemHealth());
    }

    /**
     * @return array<string, mixed>
     */
    private function serializeRun(BacktestRun $run): array
    {
        $oosEval = $run->metrics['validation']['out_of_sample_evaluation'] ?? null;

        return [
            'uuid' => $run->uuid,
            'status' => $run->status,
            'engine_version' => $run->engine_version,
            'initial_equity' => $run->initial_equity,
            'final_equity' => $run->final_equity,
            'net_profit' => $run->net_profit,
            'max_drawdown_pct' => $run->max_drawdown_pct,
            'win_rate_pct' => $run->win_rate_pct,
            'profit_factor' => $run->profit_factor,
            'trade_count' => $run->trade_count,
            'cost_assumptions' => $run->cost_assumptions,
            'risk_halted' => (bool) ($run->metrics['risk_halted'] ?? false),
            'anti_leakage_passed' => $oosEval['anti_leakage_check']['passed'] ?? null,
            'in_sample_net_profit' => $oosEval['in_sample']['metrics']['net_profit'] ?? null,
            'out_of_sample_net_profit' => $oosEval['out_of_sample']['metrics']['net_profit'] ?? null,
            'benchmark_oos_net_profit' => $oosEval['out_of_sample_benchmark']['metrics']['net_profit'] ?? null,
            'error_message' => $run->error_message,
            'started_at' => $run->started_at?->toIso8601String(),
            'finished_at' => $run->finished_at?->toIso8601String(),
        ];
    }

    /**
     * @return list<array<string, mixed>>
     */
    private function readResearchMemoryEntries(int $limit): array
    {
        $root = $this->pathValidator->dataRoot();
        $memoryFile = $root.DIRECTORY_SEPARATOR.'research_memory'.DIRECTORY_SEPARATOR.'memory_log.jsonl';
        if (! is_file($memoryFile) || ! is_readable($memoryFile)) {
            return [];
        }

        $lines = @file($memoryFile, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        if (! is_array($lines)) {
            return [];
        }

        $entries = [];
        foreach (array_reverse($lines) as $line) {
            $decoded = json_decode($line, true);
            if (is_array($decoded)) {
                $entries[] = $decoded;
                if (count($entries) >= $limit) {
                    break;
                }
            }
        }

        return $entries;
    }

    /**
     * Collect safe, non-secret V1.2 AI provider status, daily API telemetry, provider comparison, and worker status.
     *
     * @return array<string, mixed>
     */
    private function collectLabAndWorkerState(): array
    {
        $root = $this->pathValidator->dataRoot();

        // 1. Daily API usage telemetry (never contains keys)
        $today = now()->utc()->format('Y-m-d');
        $todayUsage = ['requests' => 0, 'tokens' => 0, 'rate_limits' => 0, 'errors' => 0];
        $telemetryFile = $root.DIRECTORY_SEPARATOR.'logs'.DIRECTORY_SEPARATOR.'nim_usage_telemetry.json';
        if (is_file($telemetryFile) && is_readable($telemetryFile)) {
            $decoded = json_decode((string) file_get_contents($telemetryFile), true);
            if (is_array($decoded) && isset($decoded['days'][$today]) && is_array($decoded['days'][$today])) {
                $todayUsage = array_merge($todayUsage, $decoded['days'][$today]);
            }
        }

        // 2. Provider comparison from research memory index
        $providerComparison = null;
        $memoryIndex = $root.DIRECTORY_SEPARATOR.'research_memory'.DIRECTORY_SEPARATOR.'summary_index.json';
        if (is_file($memoryIndex) && is_readable($memoryIndex)) {
            $decoded = json_decode((string) file_get_contents($memoryIndex), true);
            if (is_array($decoded) && isset($decoded['provider_comparison'])) {
                $providerComparison = $decoded['provider_comparison'];
            }
        }

        // 3. Optional background worker state, lock, shared budget ledger, registry & market-library telemetry
        $workerState = [
            'enabled' => false,
            'status' => 'stopped',
            'max_concurrent_experiments' => 1,
            'max_experiments_per_session' => 5,
            'max_requests_per_experiment' => 5,
            'daily_request_budget' => 50,
            'token_budget' => 12000,
            'max_job_duration_seconds' => 660,
            'automatic_external_retries' => 0,
            'max_queue_depth' => 20,
            'schedule_interval_seconds' => 60,
            'allow_external_provider' => false,
            'broker_orders_prohibited' => true,
            'emergency_stop' => false,
            'emergency_stop_reason' => null,
            'shutdown_requested' => false,
            'session_completed_count' => 0,
            'failed_job_count' => 0,
            'recovered_job_count' => 0,
            'interrupted_job_count' => 0,
            'current_job_id' => null,
            'current_stage' => null,
            'current_agent' => null,
            'completed_agents' => [],
            'worker_heartbeat_utc' => null,
            'last_successful_cycle_utc' => null,
            'next_scheduled_cycle_utc' => null,
        ];
        $workerStateFile = $root.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'worker_state.json';
        if (is_file($workerStateFile) && is_readable($workerStateFile)) {
            $decoded = json_decode((string) file_get_contents($workerStateFile), true);
            if (is_array($decoded)) {
                $workerState = array_merge($workerState, $decoded);
            }
        }

        $workerLock = ['locked' => false, 'age_seconds' => 0.0, 'details' => null];
        $workerLockFile = $root.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'worker.lock';
        if (is_file($workerLockFile) && is_readable($workerLockFile)) {
            $lockDecoded = json_decode((string) file_get_contents($workerLockFile), true);
            $lockDetails = is_array($lockDecoded) ? $lockDecoded : null;
            $hbRaw = is_array($lockDetails) ? ($lockDetails['heartbeat_utc'] ?? $lockDetails['acquired_at_utc'] ?? null) : null;
            $ageSec = 0.0;
            if (is_string($hbRaw) && $hbRaw !== '') {
                try {
                    $ageSec = max(0.0, round(now()->utc()->diffInMilliseconds(\Illuminate\Support\Carbon::parse($hbRaw)->utc(), true) / 1000.0, 1));
                } catch (Throwable) {
                    $ageSec = max(0.0, round(time() - (int) @filemtime($workerLockFile), 1));
                }
            }
            $workerLock = [
                'locked' => true,
                'age_seconds' => $ageSec,
                'details' => $lockDetails,
            ];
        }

        // Single-job external authorization store (strictly non-secret summary)
        $externalAuthorization = [
            'healthy' => true,
            'error' => null,
            'active_grant' => null,
            'recent_grants' => [],
        ];
        $grantsFile = $root.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'external_grants.json';
        if (is_file($grantsFile) && is_readable($grantsFile)) {
            $grantsRaw = json_decode((string) file_get_contents($grantsFile), true);
            if (! is_array($grantsRaw)) {
                $externalAuthorization['healthy'] = false;
                $externalAuthorization['error'] = 'External grant store is corrupted; fail-closed.';
            } else {
                $nowUtc = now()->utc();
                $recentGrants = [];
                foreach ($grantsRaw as $g) {
                    if (! is_array($g)) {
                        continue;
                    }
                    $st = (string) ($g['status'] ?? 'unknown');
                    $expRaw = (string) ($g['expires_at_utc'] ?? '');
                    if ($st === 'active' && $expRaw !== '') {
                        try {
                            if ($nowUtc->greaterThanOrEqualTo(\Illuminate\Support\Carbon::parse($expRaw)->utc())) {
                                $st = 'expired';
                            }
                        } catch (Throwable) {
                            $st = 'expired';
                        }
                    }
                    $maxR = (int) ($g['max_requests'] ?? 0);
                    $consR = (int) ($g['consumed_requests'] ?? 0);
                    $maxT = (int) ($g['max_tokens'] ?? 0);
                    $consT = (int) ($g['consumed_tokens'] ?? 0);
                    $summary = [
                        'grant_id' => (string) ($g['grant_id'] ?? ''),
                        'authorized_job_id' => (string) ($g['authorized_job_id'] ?? ''),
                        'authorized_model' => (string) ($g['authorized_model'] ?? ''),
                        'authorized_strategy' => $g['authorized_strategy'] ?? null,
                        'config_fingerprint_short' => substr((string) ($g['config_fingerprint'] ?? ''), 0, 16),
                        'status' => $st,
                        'issued_at_utc' => $g['issued_at_utc'] ?? null,
                        'expires_at_utc' => $g['expires_at_utc'] ?? null,
                        'revoked_at_utc' => $g['revoked_at_utc'] ?? null,
                        'revocation_reason' => $g['revocation_reason'] ?? null,
                        'max_requests' => $maxR,
                        'consumed_requests' => $consR,
                        'remaining_requests' => max(0, $maxR - $consR),
                        'max_tokens' => $maxT,
                        'consumed_tokens' => $consT,
                        'remaining_tokens' => max(0, $maxT - $consT),
                        'ever_started' => (bool) ($g['ever_started'] ?? false),
                    ];
                    if ($st === 'active' && $externalAuthorization['active_grant'] === null) {
                        $externalAuthorization['active_grant'] = $summary;
                    }
                    $recentGrants[] = $summary;
                }
                $externalAuthorization['recent_grants'] = array_slice(array_reverse($recentGrants), 0, 10);
            }
        }

        $allWorkerJobs = [];
        $queueHealthy = true;
        $queueError = null;
        $workerQueueFile = $root.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'worker_queue.json';
        if (is_file($workerQueueFile) && is_readable($workerQueueFile)) {
            $decoded = json_decode((string) file_get_contents($workerQueueFile), true);
            if (is_array($decoded)) {
                $allWorkerJobs = $decoded;
            } else {
                $queueHealthy = false;
                $queueError = 'Worker queue file is corrupted; fail-closed until resolved.';
            }
        }
        $workerQueue = array_slice(array_reverse($allWorkerJobs), 0, 15);
        $countsByStatus = [];
        foreach ($allWorkerJobs as $j) {
            $st = (string) ($j['status'] ?? 'unknown');
            $countsByStatus[$st] = ($countsByStatus[$st] ?? 0) + 1;
        }

        // 4. Centralized shared budget ledger, global concurrency, accounting & storage usage
        $budgetLedger = [
            'healthy' => true,
            'corrupted' => false,
            'error' => null,
            'policy' => [
                'max_concurrent_experiments' => 1,
                'daily_job_limit' => 20,
                'min_interval_between_experiments_seconds' => 60,
                'daily_api_request_limit' => 50,
                'daily_token_limit' => 60000,
                'storage_quota_mb' => 2048,
                'max_consecutive_failures' => 3,
                'max_requests_per_job' => 5,
                'max_tokens_per_job' => 12000,
                'max_job_duration_seconds' => 660,
                'automatic_external_retries' => 0,
                'broker_orders_prohibited' => true,
            ],
            'emergency_stop' => false,
            'emergency_stop_reason' => null,
            'consecutive_failures' => 0,
            'global_concurrency' => [
                'max_concurrent_experiments' => 1,
                'active_executions_count' => 0,
                'locked' => false,
                'active_executions' => [],
            ],
            'unresolved_requests_count' => 0,
            'unresolved_requests' => [],
            'reconciled_requests_count' => 0,
            'late_reconciliations_count' => 0,
            'late_reconciliations' => [],
            'integrity_warnings' => [],
            'budget_violations' => [],
            'accounting' => [
                'date_utc' => $today,
                'baseline_imported_requests' => (int) ($todayUsage['requests'] ?? 0),
                'baseline_imported_tokens' => (int) ($todayUsage['tokens'] ?? 0),
                'confirmed_requests' => (int) ($todayUsage['requests'] ?? 0),
                'confirmed_tokens' => (int) ($todayUsage['tokens'] ?? 0),
                'reserved_requests' => 0,
                'reserved_tokens' => 0,
                'unresolved_requests' => 0,
                'unresolved_tokens' => 0,
                'released_unused_tokens' => 0,
                'available_requests' => max(0, 50 - (int) ($todayUsage['requests'] ?? 0)),
                'available_tokens' => max(0, 60000 - (int) ($todayUsage['tokens'] ?? 0)),
                'daily_api_request_limit' => 50,
                'daily_token_limit' => 60000,
                'budget_violation_count' => 0,
            ],
            'today' => [
                'date_utc' => $today,
                'jobs_started' => 0,
                'jobs_completed' => 0,
                'jobs_failed' => 0,
                'manual_jobs' => 0,
                'background_jobs' => 0,
                'api_requests' => (int) ($todayUsage['requests'] ?? 0),
                'api_tokens' => (int) ($todayUsage['tokens'] ?? 0),
            ],
        ];
        $ledgerFile = $root.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'shared_budget_ledger.json';
        if (is_file($ledgerFile) && is_readable($ledgerFile)) {
            $decoded = json_decode((string) file_get_contents($ledgerFile), true);
            if (! is_array($decoded)) {
                $budgetLedger['healthy'] = false;
                $budgetLedger['corrupted'] = true;
                $budgetLedger['error'] = 'Shared budget ledger is corrupted; fail-closed until resolved.';
                $budgetLedger['emergency_stop'] = true;
                $budgetLedger['emergency_stop_reason'] = $budgetLedger['error'];
            } else {
                if (isset($decoded['policy']) && is_array($decoded['policy'])) {
                    $budgetLedger['policy'] = array_merge($budgetLedger['policy'], $decoded['policy']);
                }
                $budgetLedger['emergency_stop'] = (bool) ($decoded['emergency_stop'] ?? false);
                $budgetLedger['emergency_stop_reason'] = $decoded['emergency_stop_reason'] ?? null;
                $budgetLedger['consecutive_failures'] = (int) ($decoded['consecutive_failures'] ?? 0);

                $activeRes = is_array($decoded['active_reservations'] ?? null) ? $decoded['active_reservations'] : [];
                $budgetLedger['global_concurrency'] = [
                    'max_concurrent_experiments' => (int) ($budgetLedger['policy']['max_concurrent_experiments'] ?? 1),
                    'active_executions_count' => count($activeRes),
                    'locked' => count($activeRes) >= (int) ($budgetLedger['policy']['max_concurrent_experiments'] ?? 1),
                    'active_executions' => array_map(fn ($r) => [
                        'source' => $r['source'] ?? 'unknown',
                        'job_id' => $r['job_id'] ?? null,
                        'pid' => $r['pid'] ?? null,
                        'created_at_utc' => $r['created_at_utc'] ?? null,
                    ], $activeRes),
                ];

                $dayRec = (isset($decoded['days'][$today]) && is_array($decoded['days'][$today])) ? $decoded['days'][$today] : [];
                $baseRec = (isset($decoded['reconciled_telemetry_baselines'][$today]) && is_array($decoded['reconciled_telemetry_baselines'][$today]))
                    ? $decoded['reconciled_telemetry_baselines'][$today]
                    : null;
                $baseReqs = $baseRec !== null ? (int) ($baseRec['imported_requests'] ?? 0) : max(0, (int) ($todayUsage['requests'] ?? 0) - (int) ($dayRec['api_requests'] ?? 0));
                $baseToks = $baseRec !== null ? (int) ($baseRec['imported_tokens'] ?? 0) : max(0, (int) ($todayUsage['tokens'] ?? 0) - (int) ($dayRec['api_tokens'] ?? 0));
                $confReqs = $baseReqs + (int) ($dayRec['api_requests'] ?? 0);
                $confToks = $baseToks + (int) ($dayRec['api_tokens'] ?? 0);

                $resReqs = 0;
                $resToks = 0;
                foreach ($activeRes as $r) {
                    if (($r['day_utc'] ?? $today) === $today) {
                        $resReqs += (int) ($r['requests_reserved'] ?? 0);
                        $resToks += (int) ($r['tokens_reserved'] ?? 0);
                    }
                }
                $unresList = is_array($decoded['unresolved_requests'] ?? null) ? $decoded['unresolved_requests'] : [];
                $unresReqs = 0;
                $unresToks = 0;
                foreach ($unresList as $u) {
                    if (($u['day_utc'] ?? $today) === $today) {
                        $unresReqs += 1;
                        $unresToks += (int) ($u['reserved_tokens'] ?? 0);
                    }
                }
                $reqLimit = (int) ($budgetLedger['policy']['daily_api_request_limit'] ?? 50);
                $tokLimit = (int) ($budgetLedger['policy']['daily_token_limit'] ?? 60000);

                $budgetLedger['unresolved_requests_count'] = count($unresList);
                $budgetLedger['unresolved_requests'] = array_slice(array_reverse($unresList), 0, 10);
                $reconciledMap = is_array($decoded['reconciled_requests'] ?? null) ? $decoded['reconciled_requests'] : [];
                $lateRecList = is_array($decoded['late_reconciliations'] ?? null) ? $decoded['late_reconciliations'] : [];
                $integrityWarns = is_array($decoded['integrity_warnings'] ?? null) ? $decoded['integrity_warnings'] : [];
                $budgetLedger['reconciled_requests_count'] = count($reconciledMap);
                $budgetLedger['late_reconciliations_count'] = count($lateRecList);
                $budgetLedger['late_reconciliations'] = array_slice(array_reverse($lateRecList), 0, 10);
                $budgetLedger['integrity_warnings'] = array_slice(array_reverse($integrityWarns), 0, 10);
                $budgetLedger['budget_violations'] = is_array($decoded['budget_violations'] ?? null)
                    ? array_slice(array_reverse($decoded['budget_violations']), 0, 10)
                    : [];
                $budgetLedger['accounting'] = [
                    'date_utc' => $today,
                    'baseline_imported_requests' => $baseReqs,
                    'baseline_imported_tokens' => $baseToks,
                    'confirmed_requests' => $confReqs,
                    'confirmed_tokens' => $confToks,
                    'reserved_requests' => $resReqs,
                    'reserved_tokens' => $resToks,
                    'unresolved_requests' => $unresReqs,
                    'unresolved_tokens' => $unresToks,
                    'released_unused_tokens' => (int) ($dayRec['released_unused_tokens'] ?? 0),
                    'available_requests' => max(0, $reqLimit - $confReqs - $resReqs - $unresReqs),
                    'available_tokens' => max(0, $tokLimit - $confToks - $resToks - $unresToks),
                    'daily_api_request_limit' => $reqLimit,
                    'daily_token_limit' => $tokLimit,
                    'budget_violation_count' => (int) ($dayRec['budget_violation_count'] ?? 0),
                ];
                $budgetLedger['today'] = array_merge($budgetLedger['today'], $dayRec, [
                    'api_requests' => $confReqs,
                    'api_tokens' => $confToks,
                ]);
            }
        }

        // Actual storage usage inside E:\CONFLUENCE-DATA
        $usedBytes = 0;
        if (is_dir($root)) {
            try {
                $it = new \RecursiveIteratorIterator(
                    new \RecursiveDirectoryIterator($root, \FilesystemIterator::SKIP_DOTS)
                );
                foreach ($it as $fileInfo) {
                    if ($fileInfo->isFile()) {
                        $usedBytes += $fileInfo->getSize();
                    }
                }
            } catch (Throwable) {
                $usedBytes = 0;
            }
        }
        $quotaMb = (int) ($budgetLedger['policy']['storage_quota_mb'] ?? 2048);
        $budgetLedger['storage'] = [
            'used_bytes' => $usedBytes,
            'used_mb' => round($usedBytes / (1024 * 1024), 2),
            'quota_mb' => $quotaMb,
            'within_quota' => $usedBytes < ($quotaMb * 1024 * 1024),
        ];

        // 5. Structured Research Registry, Failure Categories & Follow-Up Proposals
        $registryRecords = [];
        $registryFile = $root.DIRECTORY_SEPARATOR.'research_memory'.DIRECTORY_SEPARATOR.'research_registry.json';
        if (is_file($registryFile) && is_readable($registryFile)) {
            $decoded = json_decode((string) file_get_contents($registryFile), true);
            if (is_array($decoded)) {
                $registryRecords = $decoded;
            }
        }
        $failureCategoryCounts = [];
        foreach ($registryRecords as $rec) {
            foreach (($rec['failure_categories'] ?? []) as $cat) {
                $failureCategoryCounts[$cat] = ($failureCategoryCounts[$cat] ?? 0) + 1;
            }
        }

        $proposals = [];
        $proposalsFile = $root.DIRECTORY_SEPARATOR.'research_memory'.DIRECTORY_SEPARATOR.'followup_proposals.json';
        if (is_file($proposalsFile) && is_readable($proposalsFile)) {
            $decoded = json_decode((string) file_get_contents($proposalsFile), true);
            if (is_array($decoded)) {
                $proposals = array_slice(array_reverse($decoded), 0, 8);
            }
        }

        // 6. Holdout exposure & memory growth summary
        $memoryTotalLines = 0;
        $memFile = $root.DIRECTORY_SEPARATOR.'research_memory'.DIRECTORY_SEPARATOR.'memory_log.jsonl';
        if (is_file($memFile) && is_readable($memFile)) {
            $memLines = @file($memFile, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
            $memoryTotalLines = is_array($memLines) ? count($memLines) : 0;
        }
        $holdoutRegistryCount = 0;
        $holdoutRegFile = $root.DIRECTORY_SEPARATOR.'research_memory'.DIRECTORY_SEPARATOR.'holdout_exposure_registry.json';
        if (is_file($holdoutRegFile) && is_readable($holdoutRegFile)) {
            $hDec = json_decode((string) file_get_contents($holdoutRegFile), true);
            if (is_array($hDec)) {
                $holdoutRegistryCount = count($hDec);
            }
        }
        $holdoutWarnings = [];
        foreach (MarketDataset::query()->where('status', MarketDataset::STATUS_VALIDATED)->get() as $dsItem) {
            if ($dsItem->period_start && $dsItem->period_end) {
                $spanDays = $dsItem->period_start->diffInDays($dsItem->period_end);
                if ($spanDays < 180) {
                    $holdoutWarnings[] = "{$dsItem->symbol} {$dsItem->timeframe} spans only {$spanDays} days (< 180d minimum for multi-regime durability).";
                }
            }
        }

        return [
            'default_provider' => (string) config('confluence.ai_provider', 'local'),
            'nvidia_nim' => [
                'enabled' => (bool) config('confluence.nvidia_nim.enabled', false),
                'api_key_configured' => ! empty(config('confluence.nvidia_nim.api_key')),
                'base_url' => (string) config('confluence.nvidia_nim.base_url'),
                'default_model' => (string) config('confluence.nvidia_nim.model'),
                'supported_models' => (array) config('confluence.nvidia_nim.supported_models', []),
                'daily_request_budget' => (int) config('confluence.nvidia_nim.daily_request_budget', 200),
                'daily_token_budget' => (int) config('confluence.nvidia_nim.daily_token_budget', 250000),
            ],
            'today_api_usage' => $todayUsage,
            'provider_comparison' => $providerComparison,
            'worker' => [
                'state' => $workerState,
                'queue_healthy' => $queueHealthy,
                'queue_corrupted' => ! $queueHealthy,
                'queue_error' => $queueError,
                'lock' => $workerLock,
                'external_authorization' => $externalAuthorization,
                'queue_depth' => count(array_filter($allWorkerJobs, fn ($j) => ($j['status'] ?? '') === 'queued')),
                'counts_by_status' => $countsByStatus,
                'recent_jobs' => $workerQueue,
                'budget' => $budgetLedger,
                'memory_growth' => [
                    'total_memory_entries' => $memoryTotalLines,
                    'registry_records' => count($registryRecords),
                    'holdout_inspections' => $holdoutRegistryCount,
                    'pending_proposals' => count(array_filter($proposals, fn ($p) => ($p['status'] ?? '') === 'proposed_pending_approval')),
                ],
                'failure_categories' => $failureCategoryCounts,
                'recent_findings' => array_slice(array_reverse($registryRecords), 0, 8),
                'recent_proposals' => $proposals,
                'holdout_integrity_warnings' => array_slice($holdoutWarnings, 0, 8),
            ],
        ];
    }

    /**
     * @return array<string, mixed>
     */
    private function collectSystemHealth(): array
    {
        $dbConnected = false;
        $dbDriver = (string) config('database.default');
        try {
            DB::connection()->getPdo();
            $dbConnected = true;
        } catch (Throwable) {
            $dbConnected = false;
        }

        $dataRoot = $this->pathValidator->dataRoot();
        $storageAccessible = is_dir($dataRoot) && is_writable($dataRoot);
        $pythonReady = $this->engineBridge->isPythonAvailable();

        return [
            'research_only' => (bool) config('confluence.research_only', true),
            'live_trading_enabled' => false,
            'database_connected' => $dbConnected,
            'database_driver' => $dbDriver,
            'data_root' => $dataRoot,
            'storage_accessible' => $storageAccessible,
            'python_venv_available' => $pythonReady,
            'nvidia_nim_enabled' => (bool) config('confluence.nvidia_nim.enabled', false),
            'nvidia_nim_key_configured' => ! empty(config('confluence.nvidia_nim.api_key')),
            'checked_at_utc' => now()->utc()->toIso8601String(),
        ];
    }
}
