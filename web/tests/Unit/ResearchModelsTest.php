<?php

namespace Tests\Unit;

use App\Models\AuditEvent;
use App\Models\BacktestRun;
use App\Models\Experiment;
use App\Models\MarketDataset;
use App\Models\ResearchAgent;
use App\Models\Strategy;
use Illuminate\Database\Eloquent\MassAssignmentException;
use Illuminate\Database\Eloquent\Relations\BelongsTo;
use Illuminate\Database\Eloquent\Relations\HasMany;
use Tests\TestCase;

class ResearchModelsTest extends TestCase
{
    public function test_all_research_models_instantiate_with_expected_table_and_key_configuration(): void
    {
        $expectedTables = [
            MarketDataset::class => 'market_datasets',
            ResearchAgent::class => 'research_agents',
            Strategy::class => 'strategies',
            Experiment::class => 'experiments',
            BacktestRun::class => 'backtest_runs',
            AuditEvent::class => 'audit_events',
        ];

        foreach ($expectedTables as $modelClass => $expectedTable) {
            $model = new $modelClass();

            $this->assertSame($expectedTable, $model->getTable(), "Table mismatch for {$modelClass}");
            $this->assertSame('id', $model->getKeyName(), "Primary key mismatch for {$modelClass}");
            $this->assertSame('int', $model->getKeyType(), "Primary key type must stay int for {$modelClass}");
            $this->assertTrue($model->getIncrementing(), "Primary key must stay incrementing for {$modelClass}");
            $this->assertSame(['uuid'], $model->uniqueIds(), "UUID column mismatch for {$modelClass}");
            $this->assertSame('uuid', $model->getRouteKeyName(), "Route key mismatch for {$modelClass}");
        }
    }

    public function test_default_model_attributes_match_domain_defaults(): void
    {
        $dataset = new MarketDataset();
        $this->assertSame('mt5', $dataset->source);
        $this->assertSame(MarketDataset::STATUS_REGISTERED, $dataset->status);
        $this->assertSame(0, $dataset->bar_count);

        $agent = new ResearchAgent();
        $this->assertSame(ResearchAgent::STATUS_INACTIVE, $agent->status);

        $strategy = new Strategy();
        $this->assertSame(1, $strategy->version);
        $this->assertSame(Strategy::STATUS_DRAFT, $strategy->status);

        $experiment = new Experiment();
        $this->assertSame(Experiment::STATUS_PENDING, $experiment->status);

        $run = new BacktestRun();
        $this->assertSame(BacktestRun::STATUS_PENDING, $run->status);
        $this->assertSame(0, $run->trade_count);

        $event = new AuditEvent();
        $this->assertSame(AuditEvent::SEVERITY_INFO, $event->severity);
        $this->assertSame('system', $event->actor_type);
    }

    public function test_model_relationship_types_and_foreign_keys(): void
    {
        $dataset = new MarketDataset();
        $datasetExperiments = $dataset->experiments();
        $this->assertInstanceOf(HasMany::class, $datasetExperiments);
        $this->assertSame('market_dataset_id', $datasetExperiments->getForeignKeyName());

        $agent = new ResearchAgent();
        $agentExperiments = $agent->experiments();
        $this->assertInstanceOf(HasMany::class, $agentExperiments);
        $this->assertSame('research_agent_id', $agentExperiments->getForeignKeyName());

        $agentAudits = $agent->auditEvents();
        $this->assertInstanceOf(HasMany::class, $agentAudits);
        $this->assertSame('research_agent_id', $agentAudits->getForeignKeyName());

        $strategy = new Strategy();
        $strategyExperiments = $strategy->experiments();
        $this->assertInstanceOf(HasMany::class, $strategyExperiments);
        $this->assertSame('strategy_id', $strategyExperiments->getForeignKeyName());

        $experiment = new Experiment();
        $expStrategy = $experiment->strategy();
        $this->assertInstanceOf(BelongsTo::class, $expStrategy);
        $this->assertSame('strategy_id', $expStrategy->getForeignKeyName());

        $expDataset = $experiment->marketDataset();
        $this->assertInstanceOf(BelongsTo::class, $expDataset);
        $this->assertSame('market_dataset_id', $expDataset->getForeignKeyName());

        $expAgent = $experiment->researchAgent();
        $this->assertInstanceOf(BelongsTo::class, $expAgent);
        $this->assertSame('research_agent_id', $expAgent->getForeignKeyName());

        $expRuns = $experiment->backtestRuns();
        $this->assertInstanceOf(HasMany::class, $expRuns);
        $this->assertSame('experiment_id', $expRuns->getForeignKeyName());

        $run = new BacktestRun();
        $runExperiment = $run->experiment();
        $this->assertInstanceOf(BelongsTo::class, $runExperiment);
        $this->assertSame('experiment_id', $runExperiment->getForeignKeyName());

        $audit = new AuditEvent();
        $auditAgent = $audit->researchAgent();
        $this->assertInstanceOf(BelongsTo::class, $auditAgent);
        $this->assertSame('research_agent_id', $auditAgent->getForeignKeyName());
    }

    public function test_all_research_models_block_unsafe_mass_assignment(): void
    {
        $payloads = [
            MarketDataset::class => ['id' => 999, 'uuid' => '00000000-0000-0000-0000-000000000000', 'symbol' => 'XAUUSD'],
            ResearchAgent::class => ['id' => 999, 'name' => 'rogue-agent', 'role' => 'analyst'],
            Strategy::class => ['id' => 999, 'name' => 'rogue-strategy', 'version' => 1],
            Experiment::class => ['id' => 999, 'name' => 'rogue-experiment', 'status' => 'completed'],
            BacktestRun::class => ['id' => 999, 'net_profit' => '999999.0000'],
            AuditEvent::class => ['id' => 999, 'event_type' => 'forged'],
        ];

        foreach ($payloads as $modelClass => $payload) {
            $model = new $modelClass();

            try {
                $model->fill($payload);
                $this->fail("Expected MassAssignmentException for {$modelClass}");
            } catch (MassAssignmentException) {
                $this->assertNull($model->getKey());
                $this->assertNull($model->getAttribute('uuid'));
            }
        }
    }
}
