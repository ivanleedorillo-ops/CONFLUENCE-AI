<?php

namespace Tests\Feature;

use App\Models\BacktestRun;
use App\Models\Experiment;
use App\Models\MarketDataset;
use App\Models\Strategy;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Str;
use Tests\TestCase;

class ResearchLabV152Test extends TestCase
{
    use RefreshDatabase;

    public function test_show_lab_experiment_exposes_v152_budget_plan_digest_version_and_completeness(): void
    {
        $tmpRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.'confluence_v152_'.Str::random(8);
        $expDir = $tmpRoot.DIRECTORY_SEPARATOR.'experiments';
        mkdir($expDir, 0777, true);
        config()->set('confluence.data_root', $tmpRoot);
        $expUuid = '';

        try {
            $dataset = new MarketDataset();
            $dataset->forceFill([
                'symbol' => 'XAUUSD',
                'timeframe' => 'H1',
                'source' => 'mt5',
                'source_server' => 'MT5-ReadOnly',
                'status' => MarketDataset::STATUS_VALIDATED,
                'period_start' => '2021-12-27 01:00:00',
                'period_end' => '2026-12-25 01:00:00',
                'bar_count' => 29396,
                'storage_path' => $tmpRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'xau.parquet',
                'sha256' => str_repeat('a', 64),
            ])->save();

            $strategy = new Strategy();
            $strategy->forceFill([
                'name' => 'ma_crossover',
                'version' => 1,
                'status' => Strategy::STATUS_ACTIVE,
                'parameters' => ['fast_window' => 20, 'slow_window' => 60, 'allow_short' => true],
            ])->save();

            $experiment = new Experiment();
            $experiment->forceFill([
                'name' => 'V1.5.2 Offline Dashboard Payload Verification',
                'status' => Experiment::STATUS_COMPLETED,
                'strategy_id' => $strategy->id,
                'market_dataset_id' => $dataset->id,
                'random_seed' => 42,
                'configuration' => ['lab_mode' => true, 'ai_provider' => 'nvidia_nim'],
            ])->save();
            $expUuid = $experiment->uuid;
            $reportPath = $expDir.DIRECTORY_SEPARATOR.$expUuid.'_lab_report.json';
            $experiment->forceFill(['results_path' => $reportPath])->save();

            file_put_contents($reportPath, json_encode([
                'research_only' => true,
                'requested_provider' => 'nvidia_nim',
                'cycle_status' => 'completed',
                'degraded' => false,
                'evidence_digest_version' => 'cep_v1.5.2',
                'research_completeness' => 'completed_cycle',
                'memory_completeness' => [
                    'final_state' => 'finalized_completed',
                    'research_completeness' => 'completed_cycle',
                    'overlays_created' => 0,
                ],
                'cycle_budget_plan' => [
                    'planner_version' => 'v1.5.2',
                    'cycle_token_budget' => 12000,
                    'remaining_cycle_tokens' => 5800,
                    'confirmed_tokens_used' => 6200,
                    'coordinator_budget' => [
                        'coordinator_capacity_available' => true,
                        'status' => 'completed',
                        'coordinator_min_required_tokens' => 1856,
                        'remaining_cycle_tokens' => 5800,
                    ],
                    'agents' => [
                        [
                            'role' => 'market_analyst',
                            'round_number' => 1,
                            'target_input_tokens' => 1200,
                            'target_completion_tokens' => 600,
                            'min_completion_tokens' => 256,
                            'max_completion_cap' => 800,
                            'estimated_input_tokens' => 1529,
                            'completion_allowance' => 800,
                            'actual_prompt_tokens' => 1010,
                            'actual_completion_tokens' => 310,
                            'actual_total_tokens' => 1320,
                            'status' => 'completed',
                        ],
                    ],
                ],
                'messages' => [],
                'api_usage' => [
                    'requests_used' => 5,
                    'tokens_used' => 6200,
                    'token_budget_per_cycle' => 12000,
                    'hard_budget_maintained' => true,
                    'budget_violation_detected' => false,
                ],
            ], JSON_THROW_ON_ERROR));

            $run = new BacktestRun();
            $run->forceFill([
                'experiment_id' => $experiment->id,
                'status' => BacktestRun::STATUS_COMPLETED,
                'engine_version' => '0.1.0',
                'initial_equity' => 10000.0,
                'final_equity' => 11541.98,
                'net_profit' => 1541.98,
                'trade_count' => 406,
                'metrics' => ['ai_lab' => ['lab_report_path' => $reportPath]],
            ])->save();

            $resp = $this->getJson("/api/research/lab/experiments/{$expUuid}");
            $resp->assertOk()
                ->assertJsonPath('evidence_digest_version', 'cep_v1.5.2')
                ->assertJsonPath('research_completeness', 'completed_cycle')
                ->assertJsonPath('memory_completeness.final_state', 'finalized_completed')
                ->assertJsonPath('cycle_budget_plan.cycle_token_budget', 12000)
                ->assertJsonPath('cycle_budget_plan.remaining_cycle_tokens', 5800)
                ->assertJsonPath('cycle_budget_plan.coordinator_budget.coordinator_capacity_available', true)
                ->assertJsonPath('cycle_budget_plan.agents.0.estimated_input_tokens', 1529)
                ->assertJsonPath('cycle_budget_plan.agents.0.actual_total_tokens', 1320);

            $this->assertStringNotContainsString('nvapi-', $resp->getContent());
        } finally {
            if ($expUuid !== '') {
                @unlink($expDir.DIRECTORY_SEPARATOR.$expUuid.'_lab_report.json');
            }
            @rmdir($expDir);
            @rmdir($tmpRoot);
        }
    }
}
