<?php

namespace Tests\Feature;

use App\Services\Research\PythonEngineBridge;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Mockery;
use Tests\TestCase;

class AdaptiveResearchV16Test extends TestCase
{
    use RefreshDatabase;

    public function test_adaptive_overview_api_returns_verified_state_without_exposing_secrets(): void
    {
        $mockBridge = Mockery::mock(PythonEngineBridge::class);
        $mockBridge->shouldReceive('adaptiveOverview')
            ->once()
            ->andReturn([
                'ok' => true,
                'schema_version' => 'v1.6',
                'research_only' => true,
                'broker_orders_prohibited' => true,
                'external_research_controls_disabled_by_default' => true,
                'protected_holdouts_locked' => true,
                'memory_summary' => [
                    'total_records' => 63,
                    'verified_hypothesis_eligible_count' => 1,
                    'verified_validation_meta_count' => 2,
                    'quarantined_count' => 60,
                    'counts_by_adaptive_category' => ['risk_finding' => 1],
                    'verified_in_sample_recent' => [],
                    'quarantined_recent' => [],
                ],
                'failure_taxonomy' => [
                    'infrastructure_failure_counts' => ['provider_http_5xx' => 1],
                    'quantitative_weakness_counts' => ['benchmark_underperformance' => 1],
                    'recent_audits' => [],
                    'separation_note' => 'Infrastructure failures are separated from quantitative weaknesses.',
                ],
                'hypothesis_ledger' => ['total_hypotheses' => 0, 'counts_by_status' => [], 'pending_approval_count' => 0, 'hypotheses' => []],
                'strategy_lineage' => ['total_edges' => 0, 'unique_strategy_specs' => 0, 'unique_experiment_fingerprints' => 0, 'duplicate_reconsiderations_logged' => 0, 'counts_by_mutation' => [], 'recent_edges' => []],
                'prioritized_proposals' => ['authorizes_execution' => false, 'llm_confidence_used_as_probability' => false, 'disclaimer' => 'Heuristic only', 'candidates' => []],
                'four_arm_gold_plan' => ['plan_id' => 'v1.6-plan', 'execution_status' => 'not_executed_awaiting_authorization', 'executed_in_production' => false, 'protected_holdout_locked' => true, 'epistemic_classification' => 'exploratory_post_hoc_not_independent_confirmation', 'epistemic_warning' => 'Exploratory only', 'arms' => []],
                'learning_effectiveness' => ['framework_id' => 'v1.6-three-group', 'execution_status' => 'not_executed_awaiting_authorization', 'groups' => [], 'parity_guarantees' => [], 'current_results' => ['comparison_verdict' => 'Not evaluated', 'scientific_discipline_note' => 'Distinct dimensions', 'groups' => []]],
                'trial_registry' => ['counts' => ['proposed_candidates' => 0, 'attempted_experiments' => 0, 'actual_strategy_evaluations' => 0, 'unique_parameter_configurations' => 0, 'repeated_regression_checks' => 0, 'validation_queries' => 0, 'failed_infrastructure_attempts' => 0, 'protected_holdout_queries' => 0], 'statistical_n_trials' => 0, 'inflation_guard_note' => 'Infra excluded'],
                'historical_exposure_restrictions' => ['total_exposure_records' => 24, 'cross_dataset_overlaps_count' => 6, 'protected_holdout_status' => 'locked_all_archives', 'prospective_collection_status' => 'inactive'],
                'benchmark_relative_latest' => null,
                'research_limitations' => ['Historical simulation only.'],
            ]);

        $this->app->instance(PythonEngineBridge::class, $mockBridge);

        $resp = $this->getJson('/api/research/adaptive/overview');
        $resp->assertOk()
            ->assertJsonPath('ok', true)
            ->assertJsonPath('broker_orders_prohibited', true)
            ->assertJsonPath('protected_holdouts_locked', true)
            ->assertJsonPath('four_arm_gold_plan.executed_in_production', false)
            ->assertJsonPath('learning_effectiveness.current_results.comparison_verdict', 'Not evaluated');

        $this->assertStringNotContainsString('nvapi-', $resp->getContent());
    }
}
