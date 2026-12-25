<?php

namespace Tests\Feature;

use App\Models\AuditEvent;
use App\Models\BacktestRun;
use App\Models\Experiment;
use App\Models\MarketDataset;
use App\Models\ResearchAgent;
use App\Models\Strategy;
use Carbon\CarbonInterface;
use Illuminate\Database\Eloquent\ModelNotFoundException;
use Illuminate\Database\QueryException;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Str;
use InvalidArgumentException;
use Tests\TestCase;

class ResearchModelsPersistenceTest extends TestCase
{
    use RefreshDatabase;

    protected function setUp(): void
    {
        parent::setUp();

        // Hard safety guard: never run destructive RefreshDatabase against MariaDB confluence_ai.
        $this->assertSame('sqlite', config('database.default'));
        $this->assertSame(':memory:', config('database.connections.sqlite.database'));
    }

    private function createDataset(string $symbol = 'XAUUSD', string $timeframe = 'H1'): MarketDataset
    {
        $dataset = new MarketDataset();
        $dataset->symbol = $symbol;
        $dataset->timeframe = $timeframe;
        $dataset->source = 'mt5';
        $dataset->source_server = 'Demo-ReadOnly';
        $dataset->status = MarketDataset::STATUS_VALIDATED;
        $dataset->period_start = '2026-09-25 00:00:00';
        $dataset->period_end = '2026-12-24 23:00:00';
        $dataset->bar_count = 1520;
        $dataset->storage_path = 'E:\\CONFLUENCE-DATA\\market_data\\processed\\XAUUSD_H1.parquet';
        $dataset->sha256 = str_repeat('a', 64);
        $dataset->metadata = ['digits' => 2, 'point' => 0.01, 'timezone' => 'UTC'];
        $dataset->save();

        return $dataset;
    }

    private function createAgent(string $name = 'market-analyst-1'): ResearchAgent
    {
        $agent = new ResearchAgent();
        $agent->name = $name;
        $agent->role = 'market_analyst';
        $agent->provider = 'local_deterministic';
        $agent->model = 'rule-based-v1';
        $agent->status = ResearchAgent::STATUS_ACTIVE;
        $agent->configuration = ['temperature' => 0.25, 'max_tokens' => 2048];
        $agent->last_active_at = '2026-12-25 12:00:00';
        $agent->save();

        return $agent;
    }

    private function createStrategy(string $name = 'ma_crossover', int $version = 1): Strategy
    {
        $strategy = new Strategy();
        $strategy->name = $name;
        $strategy->version = $version;
        $strategy->description = 'Simple moving average crossover research benchmark';
        $strategy->status = Strategy::STATUS_ACTIVE;
        $strategy->implementation_ref = 'confluence_engine.strategies.ma_crossover:MovingAverageCrossover';
        $strategy->code_sha256 = str_repeat('b', 64);
        $strategy->parameters = ['fast_window' => 10, 'slow_window' => 30];
        $strategy->save();

        return $strategy;
    }

    private function createExperiment(
        Strategy $strategy,
        MarketDataset $dataset,
        ?ResearchAgent $agent = null,
        string $name = 'XAUUSD H1 Baseline'
    ): Experiment {
        $experiment = new Experiment();
        $experiment->strategy_id = $strategy->id;
        $experiment->market_dataset_id = $dataset->id;
        $experiment->research_agent_id = $agent?->id;
        $experiment->name = $name;
        $experiment->status = Experiment::STATUS_PENDING;
        $experiment->random_seed = 42;
        $experiment->configuration = ['split' => ['train' => 0.7, 'test' => 0.3], 'execution' => 'next_bar_open'];
        $experiment->results_path = 'E:\\CONFLUENCE-DATA\\experiments\\exp_001';
        $experiment->started_at = '2026-12-25 13:00:00';
        $experiment->finished_at = '2026-12-25 13:01:30';
        $experiment->save();

        return $experiment;
    }

    public function test_uuid_generation_and_numeric_primary_keys_on_persistence(): void
    {
        $dataset = $this->createDataset();
        $agent = $this->createAgent();
        $strategy = $this->createStrategy();
        $experiment = $this->createExperiment($strategy, $dataset, $agent);

        $run = new BacktestRun();
        $run->experiment_id = $experiment->id;
        $run->status = BacktestRun::STATUS_COMPLETED;
        $run->engine_version = '0.1.0';
        $run->save();

        $audit = new AuditEvent();
        $audit->research_agent_id = $agent->id;
        $audit->event_type = 'backtest.completed';
        $audit->save();

        foreach ([$dataset, $agent, $strategy, $experiment, $run, $audit] as $model) {
            $this->assertIsInt($model->id);
            $this->assertGreaterThan(0, $model->id);
            $this->assertTrue(Str::isUuid($model->uuid), get_class($model) . ' did not generate a valid UUID');
            $this->assertSame($model->uuid, $model->getRouteKey());
        }

        // Route binding resolves by UUID and rejects invalid non-UUID strings.
        $resolved = (new MarketDataset())->resolveRouteBinding($dataset->uuid);
        $this->assertNotNull($resolved);
        $this->assertSame($dataset->id, $resolved->id);

        $this->expectException(ModelNotFoundException::class);
        (new MarketDataset())->resolveRouteBinding('not-a-valid-uuid');
    }

    public function test_explicit_valid_uuid_is_preserved_on_persistence(): void
    {
        $explicitUuid = (string) Str::uuid7();

        $strategy = new Strategy();
        $strategy->uuid = $explicitUuid;
        $strategy->name = 'rsi_baseline';
        $strategy->version = 1;
        $strategy->save();

        $fresh = Strategy::query()->where('uuid', $explicitUuid)->firstOrFail();
        $this->assertSame($explicitUuid, $fresh->uuid);
        $this->assertIsInt($fresh->id);
    }

    public function test_full_relationship_graph_persistence_and_casts(): void
    {
        $dataset = $this->createDataset();
        $agent = $this->createAgent();
        $strategy = $this->createStrategy();
        $experiment = $this->createExperiment($strategy, $dataset, $agent);

        $run = new BacktestRun();
        $run->experiment_id = $experiment->id;
        $run->status = BacktestRun::STATUS_COMPLETED;
        $run->engine_version = '0.1.0';
        $run->initial_equity = '10000.0000';
        $run->final_equity = '10425.1234';
        $run->net_profit = '425.1234';
        $run->max_drawdown_pct = '3.4567';
        $run->win_rate_pct = '54.1250';
        $run->profit_factor = '1.625432';
        $run->trade_count = 24;
        $run->cost_assumptions = ['spread_points' => 20, 'slippage_points' => 5, 'commission_per_lot' => 7.0];
        $run->metrics = ['sharpe' => 1.12, 'expectancy' => 17.71, 'in_sample' => false];
        $run->started_at = '2026-12-25 13:00:05';
        $run->finished_at = '2026-12-25 13:01:25';
        $run->save();

        $audit = new AuditEvent();
        $audit->research_agent_id = $agent->id;
        $audit->event_type = 'experiment.completed';
        $audit->severity = AuditEvent::SEVERITY_INFO;
        $audit->actor_type = 'agent';
        $audit->actor_identifier = $agent->uuid;
        $audit->subject_type = Experiment::class;
        $audit->subject_identifier = $experiment->uuid;
        $audit->correlation_id = 'corr-001';
        $audit->context = ['experiment_uuid' => $experiment->uuid, 'total_tokens' => 420];
        $audit->save();

        // Reload fresh from database to verify actual persistence and casts.
        $freshDataset = MarketDataset::query()->with('experiments')->findOrFail($dataset->id);
        $freshExperiment = Experiment::query()
            ->with(['strategy', 'marketDataset', 'researchAgent', 'backtestRuns'])
            ->findOrFail($experiment->id);
        $freshRun = BacktestRun::query()->with('experiment')->findOrFail($run->id);
        $freshAudit = AuditEvent::query()->with('researchAgent')->findOrFail($audit->id);

        // Relationships
        $this->assertCount(1, $freshDataset->experiments);
        $this->assertSame($experiment->id, $freshDataset->experiments->first()->id);
        $this->assertSame($strategy->id, $freshExperiment->strategy->id);
        $this->assertSame($dataset->id, $freshExperiment->marketDataset->id);
        $this->assertSame($agent->id, $freshExperiment->researchAgent->id);
        $this->assertCount(1, $freshExperiment->backtestRuns);
        $this->assertSame($experiment->id, $freshRun->experiment->id);
        $this->assertSame($agent->id, $freshAudit->researchAgent->id);
        $this->assertCount(1, $agent->auditEvents()->get());

        // JSON array casts
        $this->assertSame(['digits' => 2, 'point' => 0.01, 'timezone' => 'UTC'], $freshDataset->metadata);
        $this->assertSame(['temperature' => 0.25, 'max_tokens' => 2048], $agent->fresh()->configuration);
        $this->assertSame(['fast_window' => 10, 'slow_window' => 30], $strategy->fresh()->parameters);
        $this->assertSame(['split' => ['train' => 0.7, 'test' => 0.3], 'execution' => 'next_bar_open'], $freshExperiment->configuration);
        $this->assertSame(['spread_points' => 20, 'slippage_points' => 5, 'commission_per_lot' => 7], $freshRun->cost_assumptions);
        $this->assertSame(['sharpe' => 1.12, 'expectancy' => 17.71, 'in_sample' => false], $freshRun->metrics);
        $this->assertSame(['experiment_uuid' => $experiment->uuid, 'total_tokens' => 420], $freshAudit->context);

        // Timestamp casts
        $this->assertInstanceOf(CarbonInterface::class, $freshDataset->period_start);
        $this->assertInstanceOf(CarbonInterface::class, $freshDataset->period_end);
        $this->assertInstanceOf(CarbonInterface::class, $agent->fresh()->last_active_at);
        $this->assertInstanceOf(CarbonInterface::class, $freshExperiment->started_at);
        $this->assertInstanceOf(CarbonInterface::class, $freshExperiment->finished_at);
        $this->assertInstanceOf(CarbonInterface::class, $freshRun->started_at);
        $this->assertInstanceOf(CarbonInterface::class, $freshRun->finished_at);
        $this->assertInstanceOf(CarbonInterface::class, $freshAudit->occurred_at);

        // Exact decimal casts preserving scale
        $this->assertSame('10000.0000', $freshRun->initial_equity);
        $this->assertSame('10425.1234', $freshRun->final_equity);
        $this->assertSame('425.1234', $freshRun->net_profit);
        $this->assertSame('3.4567', $freshRun->max_drawdown_pct);
        $this->assertSame('54.1250', $freshRun->win_rate_pct);
        $this->assertSame('1.625432', $freshRun->profit_factor);
        $this->assertSame(24, $freshRun->trade_count);
    }

    public function test_backtest_run_preserves_null_when_metrics_cannot_be_calculated(): void
    {
        $dataset = $this->createDataset();
        $strategy = $this->createStrategy();
        $experiment = $this->createExperiment($strategy, $dataset);

        $run = new BacktestRun();
        $run->experiment_id = $experiment->id;
        $run->status = BacktestRun::STATUS_COMPLETED;
        $run->initial_equity = '10000.0000';
        $run->final_equity = '10000.0000';
        $run->net_profit = '0.0000';
        $run->trade_count = 0;
        $run->profit_factor = null;
        $run->win_rate_pct = null;
        $run->save();

        $fresh = $run->fresh();
        $this->assertNull($fresh->profit_factor);
        $this->assertNull($fresh->win_rate_pct);
        $this->assertNull($fresh->max_drawdown_pct);
        $this->assertSame('10000.0000', $fresh->initial_equity);
        $this->assertSame(0, $fresh->trade_count);
    }

    public function test_foreign_key_constraints_and_delete_policies_are_enforced(): void
    {
        $dataset = $this->createDataset();
        $agent = $this->createAgent();
        $strategy = $this->createStrategy();
        $experiment = $this->createExperiment($strategy, $dataset, $agent);

        $run = new BacktestRun();
        $run->experiment_id = $experiment->id;
        $run->status = BacktestRun::STATUS_PENDING;
        $run->save();

        $audit = new AuditEvent();
        $audit->research_agent_id = $agent->id;
        $audit->event_type = 'agent.initialized';
        $audit->save();

        // restrictOnDelete: cannot delete Strategy used by Experiment
        try {
            $strategy->delete();
            $this->fail('Expected QueryException when deleting referenced Strategy.');
        } catch (QueryException) {
            $this->assertNotNull(Strategy::find($strategy->id));
        }

        // restrictOnDelete: cannot delete MarketDataset used by Experiment
        try {
            $dataset->delete();
            $this->fail('Expected QueryException when deleting referenced MarketDataset.');
        } catch (QueryException) {
            $this->assertNotNull(MarketDataset::find($dataset->id));
        }

        // restrictOnDelete: cannot delete Experiment used by BacktestRun
        try {
            $experiment->delete();
            $this->fail('Expected QueryException when deleting referenced Experiment.');
        } catch (QueryException) {
            $this->assertNotNull(Experiment::find($experiment->id));
        }

        // nullOnDelete: deleting ResearchAgent nulls FK on Experiment and AuditEvent
        $agent->delete();
        $this->assertNull($experiment->fresh()->research_agent_id);
        $this->assertNull($audit->fresh()->research_agent_id);

        // Invalid foreign key on BacktestRun must fail
        $badRun = new BacktestRun();
        $badRun->experiment_id = 999999;
        $this->expectException(QueryException::class);
        $badRun->save();
    }

    public function test_unique_constraints_prevent_duplicate_strategy_versions_and_agent_names(): void
    {
        $this->createStrategy('breakout_v1', 1);

        // Version 2 with same name succeeds
        $v2 = $this->createStrategy('breakout_v1', 2);
        $this->assertSame(2, $v2->version);

        // Duplicate (name, version) fails
        try {
            $this->createStrategy('breakout_v1', 1);
            $this->fail('Expected QueryException on duplicate strategy (name, version).');
        } catch (QueryException) {
            $this->assertSame(2, Strategy::where('name', 'breakout_v1')->count());
        }

        // Duplicate agent name fails
        $this->createAgent('risk-analyst');
        $this->expectException(QueryException::class);
        $this->createAgent('risk-analyst');
    }

    public function test_models_reject_credentials_and_secrets_in_json_columns(): void
    {
        $agent = new ResearchAgent();
        $agent->name = 'nim-analyst';
        $agent->role = 'market_analyst';
        $agent->configuration = [
            'provider' => 'nvidia_nim',
            'nested' => ['api_key' => 'nvapi-secret-value-1234567890'],
        ];

        try {
            $agent->save();
            $this->fail('Expected InvalidArgumentException when storing api_key in JSON configuration.');
        } catch (InvalidArgumentException) {
            $this->assertSame(0, ResearchAgent::count());
        }

        // Value-based secret detection even under an innocuous key name
        $audit = new AuditEvent();
        $audit->event_type = 'provider.test';
        $audit->context = ['note' => 'Bearer supersecretjwtvalue'];

        $this->expectException(InvalidArgumentException::class);
        $audit->save();
    }
}
