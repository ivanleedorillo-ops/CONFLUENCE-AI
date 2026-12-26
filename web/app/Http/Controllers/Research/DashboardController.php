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

        // 3. Optional background worker state & bounded queue (disabled by default)
        $workerState = [
            'enabled' => false,
            'status' => 'stopped',
            'max_experiments_per_session' => 5,
            'max_requests_per_experiment' => 6,
            'daily_request_budget' => 50,
            'token_budget' => 16000,
            'max_queue_depth' => 20,
            'schedule_interval_seconds' => 300,
            'allow_external_provider' => false,
            'session_completed_count' => 0,
            'failed_job_count' => 0,
            'recovered_job_count' => 0,
            'current_job_id' => null,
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

        $workerQueue = [];
        $workerQueueFile = $root.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'worker_queue.json';
        if (is_file($workerQueueFile) && is_readable($workerQueueFile)) {
            $decoded = json_decode((string) file_get_contents($workerQueueFile), true);
            if (is_array($decoded)) {
                $workerQueue = array_slice(array_reverse($decoded), 0, 15);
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
                'queue_depth' => count(array_filter($workerQueue, fn ($j) => ($j['status'] ?? '') === 'queued')),
                'recent_jobs' => $workerQueue,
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
