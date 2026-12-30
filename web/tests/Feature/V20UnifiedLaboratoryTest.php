<?php

namespace Tests\Feature;

use App\Models\TradingSession;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

class V20UnifiedLaboratoryTest extends TestCase
{
    use RefreshDatabase;

    public function test_v20_status_exposes_lifecycles_isolation_resource_guard_cost_calibration_and_acceptance_matrix(): void
    {
        $tmpRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.'confluence_v20_status_'.uniqid();
        mkdir($tmpRoot, 0777, true);
        config(['confluence.data_root' => $tmpRoot]);

        $response = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->getJson('/api/v18/status');

        $response->assertOk()
            ->assertJsonPath('version', '2.0.0-rc5.3')
            ->assertJsonPath('real_money_execution_prohibited', true)
            ->assertJsonPath('demo_execution_currently_active', false)
            ->assertJsonPath('storage_reliability.atomic_replace_max_attempts', 8)
            ->assertJsonPath('storage_reliability.atomic_replace_max_sleep_budget_ms', 500)
            ->assertJsonPath('strategy_eligibility.eligibility_status', 'NO_VALIDATED_STRATEGY_AVAILABLE')
            ->assertJsonPath('cost_calibration.conservative_buffers_retained', true)
            ->assertJsonPath('engine_b_runtime.provider_governance.external_nvidia_enabled_by_default', false)
            ->assertJsonPath('engine_b_runtime.isolation_audit.process_env_allowlist_enforced', true)
            ->assertJsonPath('engine_b_runtime.isolation_audit.storage_path_guard_enforced', true)
            ->assertJsonStructure([
                'storage_reliability' => [
                    'atomic_replace_max_attempts',
                    'atomic_replace_max_sleep_budget_ms',
                    'atomic_replace_retries_total',
                    'atomic_replace_retry_recoveries_total',
                    'atomic_replace_retry_exhausted_total',
                    'atomic_replace_max_retry_delay_ms',
                    'checkpoint_write_failures_total',
                    'checkpoint_read_failures_total',
                    'last_successful_checkpoint_utc',
                    'engine_a_checkpoint',
                    'engine_b_checkpoint',
                    'fail_closed_triggered',
                ],
                'engine_a_lifecycle' => ['lifecycle_state', 'operating_mode', 'checkpoint_availability', 'recent_incidents'],
                'engine_b_runtime' => ['workload_state', 'checkpoint_availability', 'paused', 'isolation_audit', 'provider_governance', 'rejected_memory_admissions_count', 'inter_engine_pipeline', 'curriculum_summary'],
                'resource_guard' => ['pressure_level', 'pause_engine_b_recommended', 'reject_new_execution', 'local_pc_sleep_caveat'],
                'cost_calibration' => ['total_closed_native_demo_fills', 'min_sample_required_for_calibration', 'conservative_buffers_retained'],
                'v195_demo_policy' => ['policy', 'entries_today_utc', 'cooldown_remaining_seconds'],
                'release_acceptance_matrix',
                'trade_journal' => [
                    'separated_performance' => [
                        'native_demo_pure_ai',
                        'native_demo_manually_modified',
                        'native_demo_infrastructure_test',
                        'paper_simulation',
                        'shadow_signal',
                        'historical_simulation',
                    ],
                ],
            ]);

        $raw = json_encode($response->json());
        $this->assertStringNotContainsString('nvapi-', (string) $raw);
        $this->assertStringNotContainsString('bridge_secret.txt', (string) $raw);
    }

    public function test_v20_engine_b_pause_resume_and_emergency_stop_never_auto_liquidate(): void
    {
        $tmpRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.'confluence_v20_ctrl_'.uniqid();
        mkdir($tmpRoot, 0777, true);
        config(['confluence.data_root' => $tmpRoot]);

        // Start passive observation session
        $start = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v18/session/control', ['action' => 'start_observation', 'symbol' => 'XAUUSD']);
        $start->assertCreated()->assertJsonPath('broker_orders_enabled', false);

        // Pause Engine B research
        $pause = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v18/session/control', ['action' => 'pause_research', 'reason' => 'v20_test_pause']);
        $pause->assertOk();
        $this->assertTrue((bool) TradingSession::query()->latest('id')->first()?->research_paused);

        // Resume Engine B research
        $resume = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v18/session/control', ['action' => 'resume', 'reason' => 'v20_test_resume']);
        $resume->assertOk();
        $this->assertFalse((bool) TradingSession::query()->latest('id')->first()?->research_paused);

        // Emergency stop halts entries and NEVER auto-liquidates positions
        $estop = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v18/session/control', ['action' => 'emergency_stop', 'reason' => 'v20_test_estop']);
        $estop->assertOk()
            ->assertJsonPath('emergency_stop_active', true)
            ->assertJsonPath('positions_auto_liquidated', 0);
    }
}
