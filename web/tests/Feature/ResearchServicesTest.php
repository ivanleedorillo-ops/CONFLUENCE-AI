<?php

namespace Tests\Feature;

use App\Models\AuditEvent;
use App\Models\BacktestRun;
use App\Models\Experiment;
use App\Models\MarketDataset;
use App\Models\ResearchAgent;
use App\Models\Strategy;
use App\Services\Research\AuditEventService;
use App\Services\Research\BacktestResultService;
use App\Services\Research\ExperimentService;
use App\Services\Research\MarketDatasetRegistry;
use App\Services\Research\ResearchAgentRegistry;
use App\Services\Research\SafePathValidator;
use App\Services\Research\StrategyRegistry;
use DomainException;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Str;
use InvalidArgumentException;
use Tests\TestCase;

class ResearchServicesTest extends TestCase
{
    use RefreshDatabase;

    private string $tempDataRoot;

    protected function setUp(): void
    {
        parent::setUp();

        // Hard safety guard: isolated SQLite memory DB only.
        $this->assertSame('sqlite', config('database.default'));
        $this->assertSame(':memory:', config('database.connections.sqlite.database'));

        $this->tempDataRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.'confluence_test_'.Str::random(10);
        mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'processed', 0777, true);
        mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results', 0777, true);
        mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.'experiments', 0777, true);

        config(['confluence.data_root' => $this->tempDataRoot]);
    }

    protected function tearDown(): void
    {
        $this->removeDirectory($this->tempDataRoot);
        parent::tearDown();
    }

    private function removeDirectory(string $dir): void
    {
        if (! is_dir($dir)) {
            return;
        }

        $items = scandir($dir) ?: [];
        foreach ($items as $item) {
            if ($item === '.' || $item === '..') {
                continue;
            }
            $path = $dir.DIRECTORY_SEPARATOR.$item;
            if (is_dir($path)) {
                $this->removeDirectory($path);
            } else {
                @unlink($path);
            }
        }
        @rmdir($dir);
    }

    private function createSampleDatasetFile(string $filename = 'XAUUSD_H1.parquet', string $contents = "sample-ohlcv-bytes"): string
    {
        $path = $this->tempDataRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'processed'.DIRECTORY_SEPARATOR.$filename;
        file_put_contents($path, $contents);

        return $path;
    }

    public function test_safe_path_validator_blocks_traversal_schemes_and_outside_paths(): void
    {
        $validator = app(SafePathValidator::class);
        $validFile = $this->createSampleDatasetFile();

        $resolved = $validator->assertExistingFileWithinRoot($validFile);
        $this->assertStringContainsString('XAUUSD_H1.parquet', $resolved);

        $badPaths = [
            '',
            $this->tempDataRoot.DIRECTORY_SEPARATOR.'..'.DIRECTORY_SEPARATOR.'outside.txt',
            'file://'.$validFile,
            '\\\\server\\share\\data.parquet',
            dirname($this->tempDataRoot).DIRECTORY_SEPARATOR.'outside.parquet',
            $this->tempDataRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'missing.parquet',
        ];

        foreach ($badPaths as $badPath) {
            try {
                $validator->assertExistingFileWithinRoot($badPath);
                $this->fail("Expected InvalidArgumentException for path [{$badPath}]");
            } catch (InvalidArgumentException) {
                $this->assertTrue(true);
            }
        }
    }

    public function test_market_dataset_registry_validates_checksums_and_audits_success_and_failure(): void
    {
        $registry = app(MarketDatasetRegistry::class);
        $file = $this->createSampleDatasetFile();
        $expectedSha = hash_file('sha256', $file);

        $dataset = $registry->register([
            'symbol' => 'xauusd',
            'timeframe' => 'h1',
            'source' => 'mt5',
            'source_server' => 'ReadOnly-Server',
            'period_start' => '2026-09-25T00:00:00Z',
            'period_end' => '2026-12-24T23:00:00Z',
            'bar_count' => 1500,
            'storage_path' => $file,
            'sha256' => $expectedSha,
            'metadata' => ['timezone' => 'UTC', 'digits' => 2],
        ], 'corr-ds-1');

        $this->assertSame('XAUUSD', $dataset->symbol);
        $this->assertSame('H1', $dataset->timeframe);
        $this->assertSame($expectedSha, $dataset->sha256);
        $this->assertDatabaseHas('audit_events', [
            'event_type' => AuditEventService::EVENT_DATASET_IMPORTED,
            'subject_identifier' => $dataset->uuid,
            'correlation_id' => 'corr-ds-1',
        ]);

        // Mark validated
        $validated = $registry->markValidated($dataset, ['duplicates' => 0, 'invalid_ohlc' => 0]);
        $this->assertSame(MarketDataset::STATUS_VALIDATED, $validated->status);

        // Reject invalid date range
        try {
            $registry->register([
                'symbol' => 'EURUSD',
                'timeframe' => 'H1',
                'period_start' => '2026-12-24T00:00:00Z',
                'period_end' => '2026-09-25T00:00:00Z',
                'bar_count' => 100,
                'storage_path' => $file,
            ]);
            $this->fail('Expected InvalidArgumentException on inverted date range.');
        } catch (InvalidArgumentException) {
            $this->assertDatabaseHas('audit_events', [
                'event_type' => AuditEventService::EVENT_DATASET_VALIDATION_FAILED,
                'severity' => AuditEvent::SEVERITY_WARNING,
            ]);
        }

        // Reject unsupported timeframe
        try {
            $registry->register([
                'symbol' => 'EURUSD',
                'timeframe' => 'M3',
                'period_start' => '2026-09-25T00:00:00Z',
                'period_end' => '2026-12-24T00:00:00Z',
                'bar_count' => 100,
                'storage_path' => $file,
            ]);
            $this->fail('Expected InvalidArgumentException on unsupported timeframe.');
        } catch (InvalidArgumentException) {
            $this->assertTrue(true);
        }

        // Reject checksum mismatch
        try {
            $registry->register([
                'symbol' => 'EURUSD',
                'timeframe' => 'H1',
                'period_start' => '2026-09-25T00:00:00Z',
                'period_end' => '2026-12-24T00:00:00Z',
                'bar_count' => 100,
                'storage_path' => $file,
                'sha256' => str_repeat('0', 64),
            ]);
            $this->fail('Expected InvalidArgumentException on sha256 mismatch.');
        } catch (InvalidArgumentException) {
            $this->assertTrue(true);
        }
    }

    public function test_strategy_registry_versions_strategies_and_protects_evaluated_versions(): void
    {
        $strategyRegistry = app(StrategyRegistry::class);
        $datasetRegistry = app(MarketDatasetRegistry::class);
        $experimentService = app(ExperimentService::class);

        $v1 = $strategyRegistry->register([
            'name' => 'ma_crossover',
            'description' => 'Fast/slow SMA benchmark',
            'status' => Strategy::STATUS_ACTIVE,
            'implementation_ref' => 'engine.strategies:MovingAverageCrossover',
            'parameters' => ['fast_window' => 10, 'slow_window' => 30],
        ]);

        $v2 = $strategyRegistry->register([
            'name' => 'ma_crossover',
            'description' => 'Fast/slow SMA benchmark v2',
            'status' => Strategy::STATUS_ACTIVE,
            'implementation_ref' => 'engine.strategies:MovingAverageCrossover',
            'parameters' => ['fast_window' => 12, 'slow_window' => 36],
        ]);

        $this->assertSame(1, $v1->version);
        $this->assertSame(2, $v2->version);
        $this->assertNotSame($v1->uuid, $v2->uuid);

        // Unevaluated draft can still be edited
        $updatedV2 = $strategyRegistry->updateUnevaluatedDraft($v2, [
            'parameters' => ['fast_window' => 14, 'slow_window' => 42],
        ]);
        $this->assertSame(14, $updatedV2->parameters['fast_window']);

        // Once evaluated by an experiment, v1 cannot be mutated in place
        $dataset = $datasetRegistry->register([
            'symbol' => 'XAUUSD',
            'timeframe' => 'H1',
            'period_start' => '2026-09-25T00:00:00Z',
            'period_end' => '2026-12-24T00:00:00Z',
            'bar_count' => 1200,
            'storage_path' => $this->createSampleDatasetFile(),
        ]);

        $experiment = $experimentService->create($v1, $dataset, [
            'name' => 'Test v1 immutability',
            'random_seed' => 42,
        ]);
        $this->assertSame(1, $experiment->configuration['provenance']['strategy_version']);

        $this->expectException(DomainException::class);
        $strategyRegistry->updateUnevaluatedDraft($v1, ['parameters' => ['fast_window' => 99]]);
    }

    public function test_experiment_and_backtest_services_enforce_state_transitions_and_prevent_duplicate_runs(): void
    {
        $agentRegistry = app(ResearchAgentRegistry::class);
        $datasetRegistry = app(MarketDatasetRegistry::class);
        $strategyRegistry = app(StrategyRegistry::class);
        $experimentService = app(ExperimentService::class);
        $backtestService = app(BacktestResultService::class);

        $agent = $agentRegistry->register([
            'name' => 'coordinator-1',
            'role' => 'research_coordinator',
            'provider' => 'local_deterministic',
            'model' => 'deterministic-v1',
            'status' => ResearchAgent::STATUS_ACTIVE,
        ]);

        $dataset = $datasetRegistry->register([
            'symbol' => 'EURUSD',
            'timeframe' => 'H4',
            'period_start' => '2026-09-25T00:00:00Z',
            'period_end' => '2026-12-24T00:00:00Z',
            'bar_count' => 400,
            'storage_path' => $this->createSampleDatasetFile('EURUSD_H4.parquet'),
        ]);

        $strategy = $strategyRegistry->register([
            'name' => 'breakout_baseline',
            'status' => Strategy::STATUS_ACTIVE,
            'parameters' => ['lookback' => 20],
        ]);

        $experiment = $experimentService->create($strategy, $dataset, [
            'name' => 'EURUSD H4 Breakout',
            'random_seed' => 7,
        ], $agent);

        $this->assertSame(Experiment::STATUS_PENDING, $experiment->status);

        // Cannot complete before starting
        try {
            $experimentService->complete($experiment);
            $this->fail('Expected DomainException when completing pending experiment.');
        } catch (DomainException) {
            $this->assertSame(Experiment::STATUS_PENDING, $experiment->fresh()->status);
        }

        // Cannot start backtest while experiment is pending
        try {
            $backtestService->startRun($experiment, '0.1.0');
            $this->fail('Expected DomainException when starting backtest on pending experiment.');
        } catch (DomainException) {
            $this->assertSame(0, BacktestRun::count());
        }

        // Start experiment
        $runningExp = $experimentService->start($experiment);
        $this->assertSame(Experiment::STATUS_RUNNING, $runningExp->status);
        $this->assertNotNull($runningExp->started_at);

        // Prevent duplicate start
        try {
            $experimentService->start($runningExp);
            $this->fail('Expected DomainException on duplicate experiment start.');
        } catch (DomainException) {
            $this->assertSame(Experiment::STATUS_RUNNING, $runningExp->fresh()->status);
        }

        // Start backtest run
        $run = $backtestService->startRun($runningExp, '0.1.0', ['spread_points' => 12, 'slippage_points' => 2]);
        $this->assertSame(BacktestRun::STATUS_RUNNING, $run->status);

        // Prevent duplicate concurrent backtest run on same experiment
        try {
            $backtestService->startRun($runningExp, '0.1.0');
            $this->fail('Expected DomainException on duplicate concurrent backtest run.');
        } catch (DomainException) {
            $this->assertSame(1, BacktestRun::count());
        }

        // Reject arithmetically inconsistent net_profit
        try {
            $backtestService->recordCompletion($run, [
                'initial_equity' => 10000,
                'final_equity' => 10250,
                'net_profit' => 999,
                'trade_count' => 5,
            ]);
            $this->fail('Expected InvalidArgumentException for inconsistent net_profit.');
        } catch (InvalidArgumentException) {
            $this->assertSame(BacktestRun::STATUS_RUNNING, $run->fresh()->status);
        }

        // Record valid completion with nullable profit_factor preserved as null
        $completedRun = $backtestService->recordCompletion($run, [
            'initial_equity' => 10000.0,
            'final_equity' => 10250.5,
            'net_profit' => 250.5,
            'trade_count' => 6,
            'max_drawdown_pct' => 2.15,
            'win_rate_pct' => 66.6667,
            'profit_factor' => null,
            'metrics' => ['split' => 'out_of_sample', 'expectancy' => 41.75],
            'trades_path' => $this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results'.DIRECTORY_SEPARATOR.'trades.json',
            'report_path' => $this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results'.DIRECTORY_SEPARATOR.'report.json',
        ]);

        $this->assertSame(BacktestRun::STATUS_COMPLETED, $completedRun->status);
        $this->assertSame('10250.5000', $completedRun->final_equity);
        $this->assertSame('250.5000', $completedRun->net_profit);
        $this->assertNull($completedRun->profit_factor);
        $this->assertNotNull($completedRun->finished_at);

        // Complete experiment
        $completedExp = $experimentService->complete(
            $runningExp,
            $this->tempDataRoot.DIRECTORY_SEPARATOR.'experiments'.DIRECTORY_SEPARATOR.'exp_eurusd_h4'
        );
        $this->assertSame(Experiment::STATUS_COMPLETED, $completedExp->status);
        $this->assertNotNull($completedExp->finished_at);

        // Terminal state refuses further transitions
        $this->expectException(DomainException::class);
        $experimentService->cancel($completedExp);
    }

    public function test_failed_and_cancelled_flows_record_errors_and_audit_trails(): void
    {
        $datasetRegistry = app(MarketDatasetRegistry::class);
        $strategyRegistry = app(StrategyRegistry::class);
        $experimentService = app(ExperimentService::class);
        $backtestService = app(BacktestResultService::class);
        $auditService = app(AuditEventService::class);

        $dataset = $datasetRegistry->register([
            'symbol' => 'XAUUSD',
            'timeframe' => 'M15',
            'period_start' => '2026-09-25T00:00:00Z',
            'period_end' => '2026-12-24T00:00:00Z',
            'bar_count' => 4800,
            'storage_path' => $this->createSampleDatasetFile('XAUUSD_M15.parquet'),
        ]);

        $strategy = $strategyRegistry->register([
            'name' => 'rsi_baseline',
            'status' => Strategy::STATUS_ACTIVE,
        ]);

        // Cancel a pending experiment
        $exp1 = $experimentService->create($strategy, $dataset, ['name' => 'Cancel Pending']);
        $cancelled = $experimentService->cancel($exp1, 'User cancelled before execution');
        $this->assertSame(Experiment::STATUS_CANCELLED, $cancelled->status);

        // Fail a running experiment & backtest run
        $exp2 = $experimentService->create($strategy, $dataset, ['name' => 'Fail Runtime']);
        $running = $experimentService->start($exp2);
        $run = $backtestService->startRun($running, '0.1.0');

        $failedRun = $backtestService->recordFailure($run, 'Detected look-ahead violation in candidate signal');
        $this->assertSame(BacktestRun::STATUS_FAILED, $failedRun->status);
        $this->assertStringContainsString('look-ahead', (string) $failedRun->error_message);

        $failedExp = $experimentService->fail($running, 'Backtest aborted due to validation error');
        $this->assertSame(Experiment::STATUS_FAILED, $failedExp->status);

        // Verify recent audit log contains structured events without secrets
        $recent = $auditService->recent(20);
        $eventTypes = $recent->pluck('event_type')->all();
        $this->assertContains(AuditEventService::EVENT_EXPERIMENT_CANCELLED, $eventTypes);
        $this->assertContains(AuditEventService::EVENT_BACKTEST_FAILED, $eventTypes);
        $this->assertContains(AuditEventService::EVENT_EXPERIMENT_FAILED, $eventTypes);
    }

    public function test_invalid_dataset_cannot_be_used_to_create_experiment(): void
    {
        $datasetRegistry = app(MarketDatasetRegistry::class);
        $strategyRegistry = app(StrategyRegistry::class);
        $experimentService = app(ExperimentService::class);

        $dataset = $datasetRegistry->register([
            'symbol' => 'XAUUSD',
            'timeframe' => 'H1',
            'period_start' => '2026-09-25T00:00:00Z',
            'period_end' => '2026-12-24T00:00:00Z',
            'bar_count' => 1000,
            'storage_path' => $this->createSampleDatasetFile(),
        ]);

        $datasetRegistry->markInvalid($dataset, 'Detected duplicate UTC timestamps');
        $strategy = $strategyRegistry->register(['name' => 'buy_and_hold', 'status' => Strategy::STATUS_ACTIVE]);

        $this->expectException(DomainException::class);
        $experimentService->create($strategy, $dataset->fresh(), ['name' => 'Should Fail']);
    }
}
