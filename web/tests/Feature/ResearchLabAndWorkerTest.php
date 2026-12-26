<?php

namespace Tests\Feature;

use App\Jobs\RunBackgroundWorkerTickJob;
use App\Jobs\RunLabExperimentJob;
use App\Models\BacktestRun;
use App\Models\Experiment;
use App\Models\MarketDataset;
use App\Models\Strategy;
use App\Services\Research\MarketDatasetRegistry;
use App\Services\Research\PythonEngineBridge;
use App\Services\Research\StrategyRegistry;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Process;
use Illuminate\Support\Facades\Queue;
use Illuminate\Support\Str;
use Tests\TestCase;

class ResearchLabAndWorkerTest extends TestCase
{
    use RefreshDatabase;

    private string $tempDataRoot;

    protected function setUp(): void
    {
        parent::setUp();

        $this->assertSame('sqlite', config('database.default'));
        $this->assertSame(':memory:', config('database.connections.sqlite.database'));

        $this->tempDataRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.'confluence_lab_'.Str::random(8);
        mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'processed', 0777, true);
        mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results', 0777, true);
        mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.'experiments', 0777, true);
        config(['confluence.data_root' => $this->tempDataRoot]);
    }

    protected function tearDown(): void
    {
        $this->cleanDir($this->tempDataRoot);
        parent::tearDown();
    }

    private function cleanDir(string $dir): void
    {
        if (! is_dir($dir)) {
            return;
        }
        foreach (scandir($dir) ?: [] as $item) {
            if ($item === '.' || $item === '..') {
                continue;
            }
            $p = $dir.DIRECTORY_SEPARATOR.$item;
            is_dir($p) ? $this->cleanDir($p) : @unlink($p);
        }
        @rmdir($dir);
    }

    private function makeDatasetAndStrategy(): array
    {
        $file = $this->tempDataRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'processed'.DIRECTORY_SEPARATOR.'XAUUSD_H1.parquet';
        file_put_contents($file, 'sample-parquet-bytes');

        $dataset = app(MarketDatasetRegistry::class)->register([
            'symbol' => 'XAUUSD',
            'timeframe' => 'H1',
            'source' => 'mt5',
            'status' => MarketDataset::STATUS_VALIDATED,
            'period_start' => '2026-09-28T00:00:00Z',
            'period_end' => '2026-12-25T00:00:00Z',
            'bar_count' => 1410,
            'storage_path' => $file,
        ]);

        $strategy = app(StrategyRegistry::class)->register([
            'name' => 'ma_crossover',
            'status' => Strategy::STATUS_ACTIVE,
            'parameters' => ['fast_window' => 10, 'slow_window' => 30],
        ]);

        return [$dataset, $strategy];
    }

    public function test_nvidia_connection_endpoint_returns_configuration_required_without_exposing_secrets(): void
    {
        Process::fake([
            '*' => Process::result(output: json_encode([
                'ok' => false,
                'status' => 'configuration_required',
                'model' => 'meta/llama-3.1-70b-instruct',
                'message' => 'NVIDIA_NIM_API_KEY is not configured in server environment (.env).',
                'errors' => ['NVIDIA_NIM_API_KEY missing'],
            ], JSON_THROW_ON_ERROR)),
        ]);

        $this->postJson('/research/nvidia/test-connection', [
            'model' => 'meta/llama-3.1-70b-instruct',
            'approve_external' => false,
        ])
            ->assertOk()
            ->assertJson([
                'ok' => false,
                'status' => 'configuration_required',
            ]);

        $this->assertDatabaseHas('audit_events', [
            'event_type' => 'nvidia.connection_test',
        ]);
    }

    public function test_lab_blocks_unapproved_or_unconfigured_nvidia_provider(): void
    {
        [$dataset, $strategy] = $this->makeDatasetAndStrategy();
        config(['confluence.nvidia_nim.enabled' => false, 'confluence.nvidia_nim.api_key' => null]);

        $this->post('/research/lab/experiments', [
            'name' => 'Blocked NVIDIA Lab Run',
            'dataset_uuid' => $dataset->uuid,
            'strategy_uuid' => $strategy->uuid,
            'provider' => 'nvidia_nim',
            'approve_external' => true,
        ])->assertRedirect();

        $this->assertSame(0, Experiment::count());
    }

    public function test_lab_executes_five_agent_sync_cycle_exports_report_and_queues_async_job(): void
    {
        [$dataset, $strategy] = $this->makeDatasetAndStrategy();

        $tradesPath = $this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results'.DIRECTORY_SEPARATOR.'lab_trades.json';
        $reportPath = $this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results'.DIRECTORY_SEPARATOR.'lab_report.json';
        file_put_contents($tradesPath, json_encode([['trade_id' => 1, 'net_pnl_usd' => -45.0]]));
        file_put_contents($reportPath, json_encode(['ok' => true]));

        Process::fake([
            '*' => Process::result(output: json_encode([
                'ok' => true,
                'engine_version' => '0.1.0',
                'research_only' => true,
                'requested_provider' => 'local_deterministic',
                'rounds_completed' => 1,
                'messages' => [
                    ['agent' => 'market-analyst-agent', 'role' => 'market_analyst', 'provider_mode' => 'local_deterministic', 'hypothesis_or_result' => 'Hypothesis'],
                    ['agent' => 'strategy-researcher-agent', 'role' => 'strategy_researcher', 'provider_mode' => 'local_deterministic', 'hypothesis_or_result' => 'Spec'],
                    ['agent' => 'risk-analyst-agent', 'role' => 'risk_analyst', 'provider_mode' => 'local_deterministic', 'hypothesis_or_result' => 'Risk'],
                    ['agent' => 'backtest-reviewer-agent', 'role' => 'backtest_reviewer', 'provider_mode' => 'local_deterministic', 'hypothesis_or_result' => 'Review'],
                    ['agent' => 'research-coordinator-agent', 'role' => 'research_coordinator', 'provider_mode' => 'local_deterministic', 'hypothesis_or_result' => 'Synthesis'],
                ],
                'backtest_summary' => [
                    'execution_model' => 'next_bar_open',
                    'risk_halted' => false,
                    'cost_assumptions' => ['spread_mode' => 'bar_spread'],
                    'disclaimer' => 'Simulation only.',
                    'metrics' => [
                        'initial_equity' => 10000.0,
                        'final_equity' => 9955.0,
                        'net_profit' => -45.0,
                        'trade_count' => 1,
                        'max_drawdown_pct' => 0.45,
                        'win_rate_pct' => 0.0,
                        'profit_factor' => 0.0,
                    ],
                ],
                'out_of_sample_evaluation' => [
                    'anti_leakage_check' => ['passed' => true],
                ],
                'cost_sensitivity' => [],
                'walk_forward' => null,
                'artifacts' => [
                    'trades_path' => $tradesPath,
                    'report_path' => $reportPath,
                ],
                'api_usage' => ['requests_used' => 0, 'tokens_used' => 0],
            ], JSON_THROW_ON_ERROR)),
        ]);

        $this->post('/research/lab/experiments', [
            'name' => 'Local 5-Agent Lab Test',
            'dataset_uuid' => $dataset->uuid,
            'strategy_uuid' => $strategy->uuid,
            'provider' => 'local_deterministic',
            'max_rounds' => 1,
            'execution_mode' => 'sync',
        ])->assertRedirect();

        $exp = Experiment::query()->where('name', 'Local 5-Agent Lab Test')->firstOrFail();
        $this->assertSame(Experiment::STATUS_COMPLETED, $exp->status);
        $this->assertSame(1, BacktestRun::where('experiment_id', $exp->id)->count());

        // Inspect agent timeline API & JSON report download
        $this->getJson("/api/research/lab/experiments/{$exp->uuid}")
            ->assertOk()
            ->assertJsonCount(5, 'lab_report.messages');

        $this->get("/api/research/lab/experiments/{$exp->uuid}/export")
            ->assertOk()
            ->assertHeader('Content-Type', 'application/json');

        // Async queued execution + duplicate guard
        Queue::fake();
        $this->post('/research/lab/experiments', [
            'name' => 'Async Lab Run',
            'dataset_uuid' => $dataset->uuid,
            'strategy_uuid' => $strategy->uuid,
            'provider' => 'local_deterministic',
            'execution_mode' => 'async',
        ])->assertRedirect();

        Queue::assertPushed(RunLabExperimentJob::class, 1);

        // Submitting duplicate active name must be blocked
        $this->post('/research/lab/experiments', [
            'name' => 'Async Lab Run',
            'dataset_uuid' => $dataset->uuid,
            'strategy_uuid' => $strategy->uuid,
            'provider' => 'local_deterministic',
            'execution_mode' => 'async',
        ])->assertRedirect();

        Queue::assertPushed(RunLabExperimentJob::class, 1);
    }

    public function test_background_worker_control_and_enqueue_routes_audit_safely(): void
    {
        [$dataset] = $this->makeDatasetAndStrategy();

        Process::fake([
            '*' => Process::result(output: json_encode([
                'ok' => true,
                'state' => ['enabled' => false, 'status' => 'stopped'],
                'job' => ['job_id' => 'job-test-123'],
                'processed' => false,
                'reason' => 'Worker is stopped',
            ], JSON_THROW_ON_ERROR)),
        ]);

        $this->post('/research/worker/control', ['action' => 'stop'])->assertRedirect();
        $this->post('/research/worker/enqueue', [
            'dataset_uuid' => $dataset->uuid,
            'strategy_name' => 'ma_crossover',
            'provider' => 'local_deterministic',
        ])->assertRedirect();

        $this->assertDatabaseHas('audit_events', ['event_type' => 'worker.control']);
        $this->assertDatabaseHas('audit_events', ['event_type' => 'worker.enqueued']);
    }

    public function test_subprocess_environment_preserves_windows_systemroot_and_redacts_secrets(): void
    {
        config([
            'confluence.nvidia_nim.enabled' => true,
            'confluence.nvidia_nim.api_key' => 'nvapi-secret-test-key-12345',
            'confluence.nvidia_nim.base_url' => '  https://integrate.api.nvidia.com/v1  ',
        ]);

        $bridge = app(PythonEngineBridge::class);
        $mockHostEnv = [
            'SystemRoot' => 'C:\\WINDOWS',
            'WINDIR' => 'C:\\WINDOWS',
            'PATH' => 'C:\\WINDOWS\\system32',
            'TEMP' => 'C:\\Temp',
            'DB_PASSWORD' => 'super-secret-db-pass',
        ];

        // When NOT approved for external NVIDIA calls: SystemRoot preserved, API key withheld, DB_PASSWORD excluded
        $unapprovedEnv = $bridge->buildSubprocessEnvironment(false, $mockHostEnv);
        $this->assertSame('C:\\WINDOWS', $unapprovedEnv['SystemRoot']);
        $this->assertSame('C:\\WINDOWS', $unapprovedEnv['WINDIR']);
        $this->assertSame('https://integrate.api.nvidia.com/v1', $unapprovedEnv['NVIDIA_NIM_BASE_URL']);
        $this->assertSame('true', $unapprovedEnv['NVIDIA_NIM_API_KEY_CONFIGURED']);
        $this->assertFalse($unapprovedEnv['NVIDIA_NIM_API_KEY']);
        $this->assertFalse($unapprovedEnv['DB_PASSWORD']);
        $this->assertFalse($unapprovedEnv['APP_KEY']);

        // When approved: SystemRoot preserved AND API key forwarded strictly in child env
        $approvedEnv = $bridge->buildSubprocessEnvironment(true, $mockHostEnv);
        $this->assertSame('C:\\WINDOWS', $approvedEnv['SystemRoot']);
        $this->assertSame('nvapi-secret-test-key-12345', $approvedEnv['NVIDIA_NIM_API_KEY']);
        $this->assertSame('true', $approvedEnv['NVIDIA_NIM_ENABLED']);
        $this->assertSame('120', $approvedEnv['NVIDIA_NIM_RESEARCH_TIMEOUT_SECONDS']);
    }

    public function test_qwen_research_timeouts_and_degraded_nvidia_cycle_provenance_are_enforced(): void
    {
        [$dataset, $strategy] = $this->makeDatasetAndStrategy();
        config([
            'confluence.nvidia_nim.enabled' => true,
            'confluence.nvidia_nim.api_key' => 'nvapi-offline-laravel-test-key-999',
            'confluence.nvidia_nim.research_timeout_seconds' => 120,
            'confluence.nvidia_nim.experiment_deadline_seconds' => 660,
        ]);

        /** @var PythonEngineBridge $bridge */
        $bridge = app(PythonEngineBridge::class);
        $timeouts = $bridge->resolveLabTimeouts('nvidia_nim', 'qwen/qwen4-35b-a3b', 1, 5);
        $this->assertSame(120, $timeouts['request_timeout_seconds']);
        $this->assertSame(660, $timeouts['experiment_deadline_seconds']);
        $this->assertSame(720, $timeouts['subprocess_timeout_seconds']);
        $this->assertGreaterThan($timeouts['request_timeout_seconds'], $timeouts['subprocess_timeout_seconds']);
        $this->assertGreaterThan($timeouts['experiment_deadline_seconds'], $timeouts['subprocess_timeout_seconds']);
        $this->assertGreaterThan($timeouts['subprocess_timeout_seconds'], (new RunLabExperimentJob('dummy'))->timeout);

        $tradesPath = $this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results'.DIRECTORY_SEPARATOR.'deg_trades.json';
        $reportPath = $this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results'.DIRECTORY_SEPARATOR.'deg_report.json';
        file_put_contents($tradesPath, json_encode([['trade_id' => 1, 'net_pnl_usd' => -55.0]]));
        file_put_contents($reportPath, json_encode(['ok' => true]));

        Process::fake([
            '*' => Process::result(output: json_encode([
                'ok' => true,
                'engine_version' => '0.1.0',
                'research_only' => true,
                'requested_provider' => 'nvidia_nim',
                'cycle_status' => 'completed_degraded',
                'degraded' => true,
                'degraded_reason' => '2/5 requested nvidia_nim agent call(s) degraded to local deterministic fallback (1 timeout, 1 schema_validation_failed).',
                'agent_execution_summary' => [
                    'total_agents' => 5,
                    'real_nvidia_count' => 3,
                    'local_deterministic_count' => 0,
                    'deterministic_fallback_count' => 2,
                    'no_usable_output_count' => 0,
                    'timeout_count' => 1,
                    'schema_failure_count' => 1,
                    'fallback_roles' => ['market_analyst', 'backtest_reviewer'],
                ],
                'rounds_completed' => 1,
                'messages' => [
                    [
                        'agent' => 'market-analyst-agent',
                        'role' => 'market_analyst',
                        'provider_mode' => 'local_deterministic',
                        'execution_outcome' => 'deterministic_fallback',
                        'used_fallback' => true,
                        'fallback_category' => 'timeout',
                        'latency_ms' => 120015.0,
                        'hypothesis_or_result' => 'Fallback hypothesis',
                    ],
                ],
                'backtest_summary' => [
                    'execution_model' => 'next_bar_open',
                    'risk_halted' => false,
                    'cost_assumptions' => ['spread_mode' => 'bar_spread'],
                    'disclaimer' => 'Simulation only.',
                    'metrics' => [
                        'initial_equity' => 10000.0,
                        'final_equity' => 9945.0,
                        'net_profit' => -55.0,
                        'trade_count' => 1,
                        'max_drawdown_pct' => 0.55,
                        'win_rate_pct' => 0.0,
                        'profit_factor' => 0.0,
                    ],
                ],
                'out_of_sample_evaluation' => ['anti_leakage_check' => ['passed' => true]],
                'cost_sensitivity' => [],
                'walk_forward' => null,
                'artifacts' => ['trades_path' => $tradesPath, 'report_path' => $reportPath],
                'api_usage' => ['requests_used' => 5, 'tokens_used' => 3100, 'fallback_count' => 2],
            ], JSON_THROW_ON_ERROR)),
        ]);

        $this->post('/research/lab/experiments', [
            'name' => 'Degraded NVIDIA Lab Test',
            'dataset_uuid' => $dataset->uuid,
            'strategy_uuid' => $strategy->uuid,
            'provider' => 'nvidia_nim',
            'model' => 'qwen/qwen4-35b-a3b',
            'max_rounds' => 1,
            'max_api_requests' => 5,
            'approve_external' => true,
            'execution_mode' => 'sync',
        ])->assertRedirect()->assertSessionHas('flash.type', 'warning');

        // Verify --timeout-seconds 120 and --experiment-deadline-seconds 660 were forwarded to Python CLI
        Process::assertRan(function ($process) {
            $cmd = is_array($process->command) ? implode(' ', $process->command) : (string) $process->command;

            return str_contains($cmd, '--timeout-seconds 120')
                && str_contains($cmd, '--experiment-deadline-seconds 660');
        });

        $exp = Experiment::query()->where('name', 'Degraded NVIDIA Lab Test')->firstOrFail();
        $run = BacktestRun::query()->where('experiment_id', $exp->id)->firstOrFail();
        $this->assertSame('completed_degraded', $run->metrics['ai_lab']['cycle_status']);
        $this->assertTrue($run->metrics['ai_lab']['degraded']);
        $this->assertSame(120, $run->metrics['ai_lab']['timeouts']['request_timeout_seconds']);
        $this->assertSame(720, $run->metrics['ai_lab']['timeouts']['subprocess_timeout_seconds']);

        $this->assertDatabaseHas('audit_events', [
            'event_type' => 'ai.review_completed',
            'severity' => 'warning',
            'subject_identifier' => $exp->uuid,
        ]);

        $this->getJson("/api/research/lab/experiments/{$exp->uuid}")
            ->assertOk()
            ->assertJson([
                'cycle_status' => 'completed_degraded',
                'degraded' => true,
            ]);
    }

    public function test_lab_forwards_pinned_params_reasoning_mode_and_surfaces_budget_violation_status(): void
    {
        [$dataset, $strategy] = $this->makeDatasetAndStrategy();
        config([
            'confluence.nvidia_nim.enabled' => true,
            'confluence.nvidia_nim.api_key' => 'nvapi-offline-v131-test-key-444',
            'confluence.nvidia_nim.max_completion_tokens' => 2048,
            'confluence.nvidia_nim.reasoning_mode' => 'auto',
        ]);

        $tradesPath = $this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results'.DIRECTORY_SEPARATOR.'v131_trades.json';
        $reportPath = $this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results'.DIRECTORY_SEPARATOR.'v131_report.json';
        file_put_contents($tradesPath, json_encode([['trade_id' => 1, 'net_pnl_usd' => -20.0]]));
        file_put_contents($reportPath, json_encode(['ok' => true]));

        Process::fake([
            '*' => Process::result(output: json_encode([
                'ok' => true,
                'engine_version' => '0.1.0',
                'research_only' => true,
                'requested_provider' => 'nvidia_nim',
                'cycle_status' => 'completed_degraded',
                'degraded' => true,
                'degraded_reason' => '1/5 requested nvidia_nim agent call(s) degraded (1 output_truncated_max_tokens, provider_budget_violation_detected).',
                'agent_execution_summary' => [
                    'total_agents' => 5,
                    'real_nvidia_count' => 4,
                    'deterministic_fallback_count' => 1,
                    'truncated_count' => 1,
                    'budget_violation_detected' => true,
                    'hard_budget_maintained' => false,
                    'parameters_pinned' => true,
                ],
                'rounds_completed' => 1,
                'messages' => [
                    [
                        'agent' => 'risk-analyst-agent',
                        'role' => 'risk_analyst',
                        'provider_mode' => 'local_deterministic',
                        'execution_outcome' => 'deterministic_fallback',
                        'finish_reason' => 'length',
                        'used_fallback' => true,
                        'fallback_category' => 'output_truncated_max_tokens',
                        'latency_ms' => 12345.0,
                        'hypothesis_or_result' => 'Fallback risk audit',
                    ],
                ],
                'backtest_summary' => [
                    'execution_model' => 'next_bar_open',
                    'risk_halted' => false,
                    'cost_assumptions' => ['spread_mode' => 'bar_spread'],
                    'disclaimer' => 'Simulation only.',
                    'metrics' => [
                        'initial_equity' => 10000.0,
                        'final_equity' => 9980.0,
                        'net_profit' => -20.0,
                        'trade_count' => 1,
                        'max_drawdown_pct' => 0.2,
                        'win_rate_pct' => 0.0,
                        'profit_factor' => 0.0,
                    ],
                ],
                'out_of_sample_evaluation' => ['anti_leakage_check' => ['passed' => true]],
                'cost_sensitivity' => [],
                'walk_forward' => null,
                'artifacts' => ['trades_path' => $tradesPath, 'report_path' => $reportPath],
                'api_usage' => [
                    'requests_used' => 5,
                    'tokens_used' => 12500,
                    'truncated_output_count' => 1,
                    'budget_violation_detected' => true,
                    'hard_budget_maintained' => false,
                    'fallback_count' => 1,
                ],
            ], JSON_THROW_ON_ERROR)),
        ]);

        $expectedPinnedB64 = base64_encode(json_encode(['fast_window' => 10, 'slow_window' => 30], JSON_THROW_ON_ERROR));

        $this->post('/research/lab/experiments', [
            'name' => 'V1.3.1 Pinned Params Lab Test',
            'dataset_uuid' => $dataset->uuid,
            'strategy_uuid' => $strategy->uuid,
            'provider' => 'nvidia_nim',
            'model' => 'qwen/qwen4-35b-a3b',
            'max_rounds' => 1,
            'max_api_requests' => 5,
            'token_budget' => 12000,
            'max_completion_tokens' => 1536,
            'reasoning_mode' => 'disable_thinking',
            'pin_strategy' => true,
            'pin_params' => true,
            'approve_external' => true,
            'execution_mode' => 'sync',
        ])->assertRedirect()->assertSessionHas('flash.type', 'warning');

        Process::assertRan(function ($process) use ($expectedPinnedB64) {
            $cmd = is_array($process->command) ? implode(' ', $process->command) : (string) $process->command;

            return str_contains($cmd, "--pin-params-b64 {$expectedPinnedB64}")
                && str_contains($cmd, '--max-completion-tokens 1536')
                && str_contains($cmd, '--reasoning-mode disable_thinking');
        });

        $exp = Experiment::query()->where('name', 'V1.3.1 Pinned Params Lab Test')->firstOrFail();
        $run = BacktestRun::query()->where('experiment_id', $exp->id)->firstOrFail();
        $this->assertTrue($run->metrics['ai_lab']['parameters_pinned']);
        $this->assertTrue($run->metrics['ai_lab']['budget_violation_detected']);
        $this->assertFalse($run->metrics['ai_lab']['hard_budget_maintained']);

        $this->getJson("/api/research/lab/experiments/{$exp->uuid}")
            ->assertOk()
            ->assertJson([
                'cycle_status' => 'completed_degraded',
                'degraded' => true,
                'budget_violation_detected' => true,
                'hard_budget_maintained' => false,
            ]);
    }

    public function test_v132_forwards_dataset_provenance_and_surfaces_evidence_contradictions_and_holdout_audit(): void
    {
        [$dataset, $strategy] = $this->makeDatasetAndStrategy();
        config([
            'confluence.nvidia_nim.enabled' => true,
            'confluence.nvidia_nim.api_key' => 'nvapi-offline-v132-test-key-777',
        ]);

        $tradesPath = $this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results'.DIRECTORY_SEPARATOR.'v132_trades.json';
        $reportPath = $this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results'.DIRECTORY_SEPARATOR.'v132_report.json';
        file_put_contents($tradesPath, json_encode([['trade_id' => 1, 'net_pnl_usd' => -30.0]]));
        file_put_contents($reportPath, json_encode(['ok' => true]));

        Process::fake([
            '*' => Process::result(output: json_encode([
                'ok' => true,
                'engine_version' => '0.1.0',
                'research_only' => true,
                'requested_provider' => 'nvidia_nim',
                'cycle_status' => 'completed_degraded',
                'degraded' => true,
                'degraded_reason' => 'Transport completed with 0 fallback(s), but Deterministic Evidence Guard rejected 1 analytical contradiction(s) in: market_analyst.',
                'agent_execution_summary' => [
                    'total_agents' => 5,
                    'real_nvidia_count' => 5,
                    'deterministic_fallback_count' => 0,
                    'transport_clean' => true,
                    'analytical_integrity_passed' => false,
                    'evidence_validation_status' => 'contradiction_rejected',
                    'evidence_contradiction_count' => 1,
                    'parameters_pinned' => true,
                ],
                'evidence_validation_summary' => [
                    'status' => 'contradiction_rejected',
                    'passed' => false,
                    'agents_checked' => 5,
                    'passed_count' => 4,
                    'flagged_count' => 0,
                    'contradiction_rejected_count' => 1,
                    'total_contradictions' => 1,
                    'total_warnings' => 0,
                    'flagged_roles' => ['market_analyst'],
                ],
                'holdout_exposure' => [
                    'prior_holdout_evaluations_count' => 3,
                    'holdout_previously_inspected' => true,
                    'is_untouched_independent_holdout' => false,
                    'warning' => 'Repeated holdout evaluation notice: XAUUSD H1 has already been evaluated in 3 prior experiment(s).',
                ],
                'memory_retrieval_audit' => [
                    'retrieved_count' => 2,
                    'excluded_total_count' => 12,
                    'excluded_holdout_direct_count' => 4,
                    'excluded_holdout_derived_count' => 6,
                    'excluded_legacy_quarantined_count' => 2,
                    'holdout_protection_enforced' => true,
                    'legacy_quarantine_enforced' => true,
                ],
                'research_integrity_warnings' => [
                    '[market_analyst / POSITIVE_AUTOCORR_LABELED_MEAN_REVERSION] Analytical contradiction.',
                    'Repeated holdout evaluation notice: XAUUSD H1 has already been evaluated in 3 prior experiment(s).',
                ],
                'rounds_completed' => 1,
                'messages' => [
                    [
                        'agent' => 'market-analyst-agent',
                        'role' => 'market_analyst',
                        'provider_mode' => 'nvidia_nim',
                        'execution_outcome' => 'real_nvidia',
                        'finish_reason' => 'stop',
                        'schema_validation_passed' => true,
                        'used_fallback' => false,
                        'reserved_tokens' => 2000,
                        'effective_max_tokens' => 1536,
                        'tokens_used' => 620,
                        'latency_ms' => 8120.0,
                        'evidence_validation' => [
                            'status' => 'contradiction_rejected',
                            'passed' => false,
                            'contradiction_count' => 1,
                            'warning_count' => 0,
                            'original_output_preserved' => true,
                        ],
                        'hypothesis_or_result' => 'Original unedited LLM claim.',
                    ],
                ],
                'backtest_summary' => [
                    'execution_model' => 'next_bar_open',
                    'risk_halted' => false,
                    'cost_assumptions' => ['spread_mode' => 'bar_spread'],
                    'disclaimer' => 'Simulation only.',
                    'metrics' => [
                        'initial_equity' => 10000.0,
                        'final_equity' => 9970.0,
                        'net_profit' => -30.0,
                        'trade_count' => 1,
                        'max_drawdown_pct' => 0.3,
                        'win_rate_pct' => 0.0,
                        'profit_factor' => 0.0,
                    ],
                ],
                'out_of_sample_evaluation' => ['anti_leakage_check' => ['passed' => true]],
                'cost_sensitivity' => [],
                'walk_forward' => null,
                'artifacts' => ['trades_path' => $tradesPath, 'report_path' => $reportPath],
                'api_usage' => [
                    'requests_used' => 5,
                    'tokens_used' => 4200,
                    'token_budget' => 12000,
                    'budget_violation_detected' => false,
                    'hard_budget_maintained' => true,
                    'fallback_count' => 0,
                ],
            ], JSON_THROW_ON_ERROR)),
        ]);

        $this->post('/research/lab/experiments', [
            'name' => 'V1.3.2 Integrity Guard Lab Test',
            'dataset_uuid' => $dataset->uuid,
            'strategy_uuid' => $strategy->uuid,
            'provider' => 'nvidia_nim',
            'model' => 'qwen/qwen4-35b-a3b',
            'max_rounds' => 1,
            'max_api_requests' => 5,
            'token_budget' => 12000,
            'pin_strategy' => true,
            'pin_params' => true,
            'approve_external' => true,
            'execution_mode' => 'sync',
        ])->assertRedirect()->assertSessionHas('flash.type', 'warning');

        Process::assertRan(function ($process) use ($dataset) {
            $cmd = is_array($process->command) ? implode(' ', $process->command) : (string) $process->command;

            return str_contains($cmd, "--dataset-id {$dataset->uuid}")
                && str_contains($cmd, "--dataset-sha256 {$dataset->sha256}");
        });

        $exp = Experiment::query()->where('name', 'V1.3.2 Integrity Guard Lab Test')->firstOrFail();
        $run = BacktestRun::query()->where('experiment_id', $exp->id)->firstOrFail();
        $this->assertSame(1, $run->metrics['ai_lab']['evidence_contradiction_count']);
        $this->assertTrue($run->metrics['ai_lab']['degraded']);
        $this->assertTrue($run->metrics['ai_lab']['holdout_exposure']['holdout_previously_inspected']);
        $this->assertSame(12, $run->metrics['ai_lab']['memory_retrieval_audit']['excluded_total_count']);

        $this->assertDatabaseHas('audit_events', [
            'event_type' => 'ai.review_completed',
            'severity' => 'warning',
            'subject_identifier' => $exp->uuid,
        ]);

        $this->getJson("/api/research/lab/experiments/{$exp->uuid}")
            ->assertOk()
            ->assertJson([
                'cycle_status' => 'completed_degraded',
                'degraded' => true,
                'evidence_contradiction_count' => 1,
                'parameters_pinned' => true,
                'holdout_exposure' => [
                    'holdout_previously_inspected' => true,
                    'prior_holdout_evaluations_count' => 3,
                ],
                'memory_retrieval_audit' => [
                    'retrieved_count' => 2,
                    'excluded_total_count' => 12,
                ],
            ]);
    }

    public function test_v14_background_control_center_controls_cancel_emergency_stop_and_status_api(): void
    {
        [$dataset] = $this->makeDatasetAndStrategy();

        Process::fake([
            '*' => Process::result(output: json_encode([
                'ok' => true,
                'state' => [
                    'enabled' => false,
                    'status' => 'emergency_stopped',
                    'emergency_stop' => true,
                    'allow_external_provider' => false,
                ],
                'job' => ['job_id' => 'job-v14-001', 'status' => 'cancelled'],
                'recovery' => ['total_recovered' => 1, 'reclaimed_stale_lock' => true],
                'queue_depth' => 0,
            ], JSON_THROW_ON_ERROR)),
        ]);

        // External NVIDIA background enqueue is blocked by default safety gate
        $this->post('/research/worker/enqueue', [
            'dataset_uuid' => $dataset->uuid,
            'strategy_name' => 'breakout',
            'provider' => 'nvidia_nim',
            'evaluation_mode' => 'research_60_20_20',
        ])->assertRedirect()->assertSessionHas('flash.type', 'warning');

        // Local deterministic enqueue forwards 60/20/20 mode and reconsideration reason
        $this->post('/research/worker/enqueue', [
            'dataset_uuid' => $dataset->uuid,
            'strategy_name' => 'ma_crossover',
            'provider' => 'local_deterministic',
            'evaluation_mode' => 'research_60_20_20',
            'reconsideration_reason' => 'Testing fresh 60/20/20 partition methodology',
        ])->assertRedirect()->assertSessionHas('flash.type', 'success');

        Process::assertRan(function ($process) {
            $cmd = is_array($process->command) ? implode(' ', $process->command) : (string) $process->command;

            return str_contains($cmd, 'worker-enqueue')
                && str_contains($cmd, '--evaluation-mode research_60_20_20')
                && str_contains($cmd, '--reconsideration-reason');
        });

        // Control Center lifecycle actions: resume, shutdown, emergency_stop, clear_emergency_stop, recover, cancel
        $this->post('/research/worker/control', ['action' => 'resume'])->assertRedirect();
        $this->post('/research/worker/control', ['action' => 'shutdown'])->assertRedirect();
        $this->post('/research/worker/control', ['action' => 'emergency_stop', 'reason' => 'Test drill'])
            ->assertRedirect()
            ->assertSessionHas('flash.type', 'warning');
        $this->post('/research/worker/control', ['action' => 'clear_emergency_stop'])->assertRedirect();
        $this->post('/research/worker/control', ['action' => 'recover'])->assertRedirect();
        $this->post('/research/worker/cancel', ['job_id' => 'job-v14-001'])->assertRedirect();

        $this->getJson('/api/research/worker/status')
            ->assertOk()
            ->assertJson(['ok' => true]);

        $this->assertDatabaseHas('audit_events', [
            'event_type' => 'worker.control',
            'severity' => 'warning',
        ]);
        $this->assertDatabaseHas('audit_events', ['event_type' => 'worker.cancelled']);
        $this->assertDatabaseHas('audit_events', ['event_type' => 'worker.recover']);
    }

    public function test_v141_laravel_timeout_hierarchy_queue_retry_after_async_tick_and_scoped_credential_isolation(): void
    {
        [$dataset] = $this->makeDatasetAndStrategy();
        mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.'checkpoints', 0777, true);

        config([
            'confluence.nvidia_nim.enabled' => true,
            'confluence.nvidia_nim.api_key' => 'nvapi-v141-strict-secret-key-9999',
            'confluence.nvidia_nim.research_timeout_seconds' => 120,
            'confluence.nvidia_nim.experiment_deadline_seconds' => 660,
        ]);

        // 1. Strict timeout hierarchy: 120s req < 660s deadline < 720s subprocess < 780s job < 900s queue retry_after
        $labJob = new RunLabExperimentJob('dummy-uuid');
        $tickJob = new RunBackgroundWorkerTickJob(null);
        $retryAfter = (int) config('queue.connections.database.retry_after');
        $this->assertSame(1, $tickJob->tries);
        $this->assertSame(780, $tickJob->timeout);
        $this->assertSame(780, $labJob->timeout);
        $this->assertGreaterThan($tickJob->timeout, $retryAfter);
        $this->assertGreaterThanOrEqual(900, $retryAfter);

        // 2. Async tick route queues RunBackgroundWorkerTickJob without blocking HTTP!
        Queue::fake();
        $this->post('/research/worker/control', [
            'action' => 'tick',
            'execution_mode' => 'async',
        ])->assertRedirect()->assertSessionHas('flash.type', 'success');
        Queue::assertPushed(RunBackgroundWorkerTickJob::class, 1);

        /** @var PythonEngineBridge $bridge */
        $bridge = app(PythonEngineBridge::class);

        // 3. Single-job grant validation before credential forwarding (Checkpoint 2):
        //    - Missing grant -> FALSE
        //    - Revoked / expired / ever_started grant -> FALSE
        //    - Active valid unexpired unstarted grant -> TRUE
        //    - Emergency stop active -> FALSE (even with active grant!)
        //    - Corrupted ledger -> FALSE (fail closed!)
        $this->assertFalse($bridge->hasValidSingleJobGrant(null));
        $this->assertFalse($bridge->hasValidSingleJobGrant('grant-nonexistent'));

        $grantsFile = $this->tempDataRoot.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'external_grants.json';
        $validGrantId = 'grant-valid-001';
        $expiredGrantId = 'grant-expired-002';
        $startedGrantId = 'grant-started-003';
        $revokedGrantId = 'grant-revoked-004';
        file_put_contents($grantsFile, json_encode([
            [
                'grant_id' => $validGrantId,
                'authorized_job_id' => 'job-001',
                'authorized_provider' => 'nvidia_nim',
                'status' => 'active',
                'ever_started' => false,
                'expires_at_utc' => now()->utc()->addMinutes(10)->toIso8601String(),
                'max_requests' => 5,
                'consumed_requests' => 0,
                'max_tokens' => 12000,
                'consumed_tokens' => 0,
            ],
            [
                'grant_id' => $expiredGrantId,
                'authorized_job_id' => 'job-002',
                'authorized_provider' => 'nvidia_nim',
                'status' => 'active',
                'ever_started' => false,
                'expires_at_utc' => now()->utc()->subMinutes(2)->toIso8601String(),
                'max_requests' => 5,
                'consumed_requests' => 0,
                'max_tokens' => 12000,
                'consumed_tokens' => 0,
            ],
            [
                'grant_id' => $startedGrantId,
                'authorized_job_id' => 'job-003',
                'authorized_provider' => 'nvidia_nim',
                'status' => 'active',
                'ever_started' => true,
                'expires_at_utc' => now()->utc()->addMinutes(10)->toIso8601String(),
                'max_requests' => 5,
                'consumed_requests' => 0,
                'max_tokens' => 12000,
                'consumed_tokens' => 0,
            ],
            [
                'grant_id' => $revokedGrantId,
                'authorized_job_id' => 'job-004',
                'authorized_provider' => 'nvidia_nim',
                'status' => 'revoked',
                'ever_started' => false,
                'expires_at_utc' => now()->utc()->addMinutes(10)->toIso8601String(),
                'max_requests' => 5,
                'consumed_requests' => 0,
                'max_tokens' => 12000,
                'consumed_tokens' => 0,
            ],
        ], JSON_THROW_ON_ERROR));

        $this->assertTrue($bridge->hasValidSingleJobGrant($validGrantId));
        $this->assertFalse($bridge->hasValidSingleJobGrant($expiredGrantId));
        $this->assertFalse($bridge->hasValidSingleJobGrant($startedGrantId));
        $this->assertFalse($bridge->hasValidSingleJobGrant($revokedGrantId));

        // 4. Verify workerTick() subprocess env & 720s timeout:
        //    - Unauthorized/local tick: timeout=720, NVIDIA_NIM_API_KEY === false!
        //    - Authorized single-job tick: timeout=720, --grant-id passed, NVIDIA_NIM_API_KEY forwarded!
        //    - workerStatus / workerRecover / workerEnqueue: NEVER forward NVIDIA_NIM_API_KEY!
        Process::fake([
            '*' => Process::result(output: json_encode(['ok' => true, 'processed' => false, 'reason' => 'idle', 'recovery' => []], JSON_THROW_ON_ERROR)),
        ]);

        $bridge->workerTick(null);
        Process::assertRan(function ($process) {
            $cmd = is_array($process->command) ? implode(' ', $process->command) : (string) $process->command;

            return str_contains($cmd, 'worker-tick')
                && ! str_contains($cmd, '--grant-id')
                && $process->timeout === 720
                && ($process->environment['NVIDIA_NIM_API_KEY'] ?? null) === false;
        });

        $bridge->workerTick($validGrantId);
        Process::assertRan(function ($process) use ($validGrantId) {
            $cmd = is_array($process->command) ? implode(' ', $process->command) : (string) $process->command;

            return str_contains($cmd, "worker-tick --grant-id {$validGrantId}")
                && $process->timeout === 720
                && ($process->environment['NVIDIA_NIM_API_KEY'] ?? null) === 'nvapi-v141-strict-secret-key-9999';
        });

        $bridge->workerStatus();
        $bridge->workerRecover();
        $bridge->workerEnqueue($dataset, 'breakout', 'local_deterministic', null, 42, 1, 'research_60_20_20', null, [
            'experiment_name' => 'Parity Check',
            'pinned_params' => ['entry_window' => 20, 'exit_window' => 10, 'allow_short' => true],
            'max_completion_tokens' => 2048,
            'reasoning_mode' => 'auto',
            'timeout_seconds' => 120,
            'deadline_seconds' => 660,
        ]);
        Process::assertRan(function ($process) {
            $cmd = is_array($process->command) ? implode(' ', $process->command) : (string) $process->command;

            return str_contains($cmd, 'worker-enqueue')
                && str_contains($cmd, '--pin-params-b64')
                && str_contains($cmd, '--timeout-seconds 120')
                && ($process->environment['NVIDIA_NIM_API_KEY'] ?? null) === false;
        });

        // 5. Emergency stop or corrupted ledger blocks credential forwarding EVEN for an otherwise valid grant!
        $ledgerFile = $this->tempDataRoot.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'shared_budget_ledger.json';
        file_put_contents($ledgerFile, json_encode(['emergency_stop' => true], JSON_THROW_ON_ERROR));
        $this->assertFalse($bridge->hasValidSingleJobGrant($validGrantId));

        file_put_contents($ledgerFile, '{corrupted_json');
        $this->assertFalse($bridge->hasValidSingleJobGrant($validGrantId));
    }

    public function test_v141b_dashboard_surfaces_late_reconciliations_terminal_audit_and_corrupted_queue_fail_closed(): void
    {
        mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.'checkpoints', 0777, true);
        $today = now()->utc()->format('Y-m-d');

        // 1. Seed a ledger with reconciled late response + integrity warning and a queue with interrupted deadline job
        file_put_contents(
            $this->tempDataRoot.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'shared_budget_ledger.json',
            json_encode([
                'policy' => ['daily_api_request_limit' => 50, 'daily_token_limit' => 60000],
                'emergency_stop' => false,
                'active_reservations' => [],
                'unresolved_requests' => [],
                'reconciled_requests' => ['req-late-999' => ['confirmed_tokens' => 600]],
                'late_reconciliations' => [[
                    'request_id' => 'req-late-999',
                    'job_id' => 'job-interr-1',
                    'day_utc' => $today,
                    'confirmed_tokens' => 600,
                    'released_unused_tokens' => 1400,
                    'reconciled_at_utc' => now()->utc()->toIso8601String(),
                ]],
                'integrity_warnings' => [[
                    'type' => 'conflicting_duplicate_reconciliation',
                    'request_id' => 'req-late-999',
                    'message' => 'Test conflict warning',
                ]],
                'days' => [
                    $today => ['api_requests' => 1, 'api_tokens' => 600, 'released_unused_tokens' => 1400],
                ],
            ], JSON_THROW_ON_ERROR)
        );
        file_put_contents(
            $this->tempDataRoot.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'worker_queue.json',
            json_encode([[
                'job_id' => 'job-interr-1',
                'symbol' => 'EURUSD',
                'timeframe' => 'H1',
                'strategy_override' => 'breakout',
                'requested_provider' => 'nvidia_nim',
                'status' => 'interrupted',
                'deadline_exceeded' => true,
                'execution_generation' => 1,
                'late_arrival_audit' => [[
                    'event' => 'late_completion_blocked_terminal_preserved',
                    'authoritative_terminal_status' => 'interrupted',
                    'recorded_at_utc' => now()->utc()->toIso8601String(),
                ]],
                'error_message' => 'Deadline exceeded',
                'created_at_utc' => now()->utc()->toIso8601String(),
            ]], JSON_THROW_ON_ERROR)
        );

        $res = $this->get('/')->assertOk();
        $html = $res->getContent();
        $this->assertStringContainsString('req-late-999', $html);
        $this->assertStringContainsString('late_completion_blocked_terminal_preserved', $html);
        $this->assertStringNotContainsString('nvapi-', $html);

        // 2. Corrupted worker_queue.json must render cleanly with queue_corrupted=true (fail-closed)
        file_put_contents(
            $this->tempDataRoot.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'worker_queue.json',
            '{corrupted_queue_json'
        );
        $resCorrupt = $this->get('/')->assertOk();
        $this->assertStringContainsString('queue_corrupted', $resCorrupt->getContent());
    }
}
