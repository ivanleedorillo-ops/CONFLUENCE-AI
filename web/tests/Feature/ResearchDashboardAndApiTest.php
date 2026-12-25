<?php

namespace Tests\Feature;

use App\Models\BacktestRun;
use App\Models\Experiment;
use App\Models\MarketDataset;
use App\Models\Strategy;
use App\Services\Research\MarketDatasetRegistry;
use App\Services\Research\StrategyRegistry;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Process;
use Illuminate\Support\Str;
use Tests\TestCase;

class ResearchDashboardAndApiTest extends TestCase
{
    use RefreshDatabase;

    private string $tempDataRoot;

    protected function setUp(): void
    {
        parent::setUp();

        $this->assertSame('sqlite', config('database.default'));
        $this->assertSame(':memory:', config('database.connections.sqlite.database'));

        $this->tempDataRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.'confluence_web_'.Str::random(8);
        mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'processed', 0777, true);
        mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results', 0777, true);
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

    public function test_dashboard_and_health_endpoint_return_real_stored_state(): void
    {
        $this->get('/')
            ->assertStatus(200)
            ->assertSee('CONFLUENCE');

        $this->getJson('/api/research/health')
            ->assertOk()
            ->assertJson([
                'research_only' => true,
                'live_trading_enabled' => false,
                'database_connected' => true,
                'storage_accessible' => true,
            ]);
    }

    public function test_strategy_creation_and_experiment_execution_flow_via_bridge(): void
    {
        $datasetFile = $this->tempDataRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'processed'.DIRECTORY_SEPARATOR.'XAUUSD_H1.parquet';
        file_put_contents($datasetFile, 'fake-parquet-bytes');

        $dataset = app(MarketDatasetRegistry::class)->register([
            'symbol' => 'XAUUSD',
            'timeframe' => 'H1',
            'source' => 'mt5',
            'status' => MarketDataset::STATUS_VALIDATED,
            'period_start' => '2026-09-28T00:00:00Z',
            'period_end' => '2026-12-25T00:00:00Z',
            'bar_count' => 1410,
            'storage_path' => $datasetFile,
        ]);

        // Register strategy via HTTP endpoint
        $this->post('/research/strategies', [
            'name' => 'ma_crossover',
            'description' => 'Integration test crossover',
            'parameters' => ['fast_window' => 10, 'slow_window' => 30],
        ])->assertRedirect();

        $strategy = Strategy::query()->where('name', 'ma_crossover')->firstOrFail();
        $this->assertSame(1, $strategy->version);

        $tradesPath = $this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results'.DIRECTORY_SEPARATOR.'trades.json';
        $equityPath = $this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results'.DIRECTORY_SEPARATOR.'equity_curve.json';
        $reportPath = $this->tempDataRoot.DIRECTORY_SEPARATOR.'backtest_results'.DIRECTORY_SEPARATOR.'report.json';
        file_put_contents($tradesPath, json_encode([['trade_id' => 1, 'net_pnl_usd' => 125.5]]));
        file_put_contents($equityPath, json_encode([
            ['timestamp_utc' => '2026-09-28T01:00:00+00:00', 'balance' => 10000.0, 'equity' => 10000.0, 'unrealized_pnl' => 0.0, 'drawdown_pct' => 0.0, 'position_direction' => 'flat', 'position_lots' => 0.0, 'bar_close' => 3900.0],
            ['timestamp_utc' => '2026-09-28T02:00:00+00:00', 'balance' => 10125.5, 'equity' => 10125.5, 'unrealized_pnl' => 0.0, 'drawdown_pct' => 0.0, 'position_direction' => 'flat', 'position_lots' => 0.0, 'bar_close' => 3915.0],
        ]));
        file_put_contents($reportPath, json_encode(['ok' => true, 'artifacts' => ['equity_curve_path' => $equityPath]]));

        Process::fake([
            '*' => Process::result(output: json_encode([
                'ok' => true,
                'engine_version' => '0.1.0',
                'research_only' => true,
                'summary' => [
                    'engine_version' => '0.1.0',
                    'execution_model' => 'next_bar_open',
                    'risk_halted' => false,
                    'cost_assumptions' => ['spread_mode' => 'bar_spread', 'slippage_points' => 5.0],
                    'disclaimer' => 'Simulation only.',
                    'metrics' => [
                        'initial_equity' => 10000.0,
                        'final_equity' => 10125.5,
                        'net_profit' => 125.5,
                        'trade_count' => 1,
                        'max_drawdown_pct' => 1.25,
                        'win_rate_pct' => 100.0,
                        'profit_factor' => null,
                    ],
                ],
                'artifacts' => [
                    'trades_path' => $tradesPath,
                    'report_path' => $reportPath,
                ],
                'validation' => [
                    'out_of_sample_evaluation' => [
                        'anti_leakage_check' => ['passed' => true],
                    ],
                ],
            ], JSON_THROW_ON_ERROR)),
        ]);

        $this->post('/research/experiments', [
            'name' => 'XAUUSD H1 Web Integration Test',
            'strategy_uuid' => $strategy->uuid,
            'dataset_uuid' => $dataset->uuid,
            'initial_equity' => 10000,
            'fixed_lots' => 0.10,
            'random_seed' => 42,
            'run_immediately' => true,
        ])->assertRedirect();

        $experiment = Experiment::query()->where('name', 'XAUUSD H1 Web Integration Test')->firstOrFail();
        $this->assertSame(Experiment::STATUS_COMPLETED, $experiment->status);

        $run = BacktestRun::query()->where('experiment_id', $experiment->id)->firstOrFail();
        $this->assertSame(BacktestRun::STATUS_COMPLETED, $run->status);
        $this->assertSame('125.5000', $run->net_profit);
        $this->assertNull($run->profit_factor);

        // Fetch backtest run detail via UUID API (including V1.1 equity_curve & trades visualization payloads)
        $this->getJson("/api/research/backtests/{$run->uuid}")
            ->assertOk()
            ->assertJson([
                'uuid' => $run->uuid,
                'net_profit' => '125.5000',
                'trade_count' => 1,
            ])
            ->assertJsonCount(2, 'equity_curve')
            ->assertJsonCount(1, 'trades');

        // Reject invalid non-UUID identifier cleanly with 404
        $this->getJson('/api/research/backtests/not-a-uuid')->assertNotFound();
    }

    public function test_can_create_and_cancel_pending_experiment(): void
    {
        $datasetFile = $this->tempDataRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'processed'.DIRECTORY_SEPARATOR.'EURUSD_H4.parquet';
        file_put_contents($datasetFile, 'fake-parquet');

        $dataset = app(MarketDatasetRegistry::class)->register([
            'symbol' => 'EURUSD',
            'timeframe' => 'H4',
            'period_start' => '2026-09-28T00:00:00Z',
            'period_end' => '2026-12-25T00:00:00Z',
            'bar_count' => 385,
            'storage_path' => $datasetFile,
        ]);
        $strategy = app(StrategyRegistry::class)->register(['name' => 'breakout', 'status' => Strategy::STATUS_ACTIVE]);

        $this->post('/research/experiments', [
            'name' => 'Queued Experiment',
            'strategy_uuid' => $strategy->uuid,
            'dataset_uuid' => $dataset->uuid,
            'run_immediately' => false,
        ])->assertRedirect();

        $exp = Experiment::query()->where('name', 'Queued Experiment')->firstOrFail();
        $this->assertSame(Experiment::STATUS_PENDING, $exp->status);

        $this->post("/research/experiments/{$exp->uuid}/cancel")->assertRedirect();
        $this->assertSame(Experiment::STATUS_CANCELLED, $exp->fresh()->status);
    }
}
