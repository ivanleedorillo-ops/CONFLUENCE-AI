<?php

namespace Tests\Feature;

use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

class Rc4LiveAiActivationTest extends TestCase
{
    use RefreshDatabase;

    public function test_rc4_status_snapshot_exposes_category_aware_governance_without_fake_live_connection(): void
    {
        $tmpRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.'confluence_rc4_status_'.uniqid();
        mkdir($tmpRoot, 0777, true);
        config(['confluence.data_root' => $tmpRoot]);

        $response = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->getJson('/api/v18/status');

        $response->assertOk()
            ->assertJsonPath('version', '2.0.0-rc4')
            ->assertJsonPath('rc4_live_ai_activation.provider', 'nvidia_nim')
            ->assertJsonPath('rc4_live_ai_activation.configured_model', 'qwen/qwen4-35b-a3b')
            ->assertJsonPath('rc4_live_ai_activation.model_availability_status', 'NOT_CHECKED')
            ->assertJsonPath('rc4_live_ai_activation.external_inference_enabled_by_default', false)
            ->assertJsonPath('rc4_live_ai_activation.broker_execution_authority', 'DENIED')
            ->assertJsonPath('rc4_live_ai_activation.grant_v2_status.active_grant_present', false)
            ->assertJsonPath('rc4_live_ai_activation.grant_v2_status.per_job_ceilings.max_catalog_requests', 1)
            ->assertJsonPath('rc4_live_ai_activation.grant_v2_status.per_job_ceilings.max_inference_requests', 5)
            ->assertJsonPath('rc4_live_ai_activation.grant_v2_status.per_job_ceilings.max_total_http_requests', 6)
            ->assertJsonPath('rc4_live_ai_activation.grant_v2_status.per_job_ceilings.max_tokens', 12000)
            ->assertJsonPath('rc4_live_ai_activation.grant_v2_status.per_job_ceilings.automatic_retries', 0)
            ->assertJsonPath('rc4_live_ai_activation.operation_06_status.scored_replay_invocations', 61)
            ->assertJsonPath('rc4_live_ai_activation.operation_06_status.total_replay_invocations', 62)
            ->assertJsonPath('rc4_live_ai_activation.operation_06_status.op06_t23_cost_stress_mode', 'ANALYTICAL_COST_SENSITIVITY_ONLY')
            ->assertJsonPath('rc4_live_ai_activation.operation_07_status.status', 'PREPARED_NOT_AUTHORIZED')
            ->assertJsonPath('rc4_live_ai_activation.operation_07_status.authorized_for_execution', false)
            ->assertJsonPath('rc4_live_ai_activation.operation_07_status.proposed_inference_grant.activated', false)
            ->assertJsonPath('rc4_live_ai_activation.reviewed_memory_summary.production_memory_mutated_by_rc4', false)
            ->assertJsonPath('rc4_live_ai_activation.reviewed_memory_summary.operation_06_proposals_total', 14);

        $raw = (string) json_encode($response->json());
        $this->assertStringNotContainsString('nvapi-', $raw);
        $this->assertStringNotContainsString('bridge_secret.txt', $raw);
    }
}
