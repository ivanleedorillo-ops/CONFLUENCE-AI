<?php

namespace Tests\Feature;

use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

class Rc3ResearchIntelligenceTest extends TestCase
{
    use RefreshDatabase;

    public function test_rc3_status_exposes_research_intelligence_risk_decomposition_ai_firewall_and_memory_schema(): void
    {
        $tmpRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.'confluence_rc3_status_'.uniqid();
        mkdir($tmpRoot, 0777, true);
        config(['confluence.data_root' => $tmpRoot]);

        $response = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->getJson('/api/v18/status');

        $response->assertOk()
            ->assertJsonPath('rc3_research_intelligence.policy_version', 'research-risk-v3')
            ->assertJsonPath('rc3_research_intelligence.risk_intelligence.policy_version', 'research-risk-v3')
            ->assertJsonPath('rc3_research_intelligence.risk_intelligence.legacy_policy_preserved', 'ma20-60-protected-v2')
            ->assertJsonPath('rc3_research_intelligence.risk_intelligence.cooldown_policy.simulated_time_enforced', true)
            ->assertJsonPath('rc3_research_intelligence.ai_research_intelligence.external_inference_active', false)
            ->assertJsonPath('rc3_research_intelligence.ai_research_intelligence.proposal_firewall_active', true)
            ->assertJsonPath('rc3_research_intelligence.ai_research_intelligence.nvidia_budget_policy.max_requests_per_cycle', 5)
            ->assertJsonPath('rc3_research_intelligence.ai_research_intelligence.nvidia_budget_policy.max_tokens_per_cycle', 12000)
            ->assertJsonPath('rc3_research_intelligence.ai_research_intelligence.nvidia_budget_policy.max_requests_per_day', 25)
            ->assertJsonPath('rc3_research_intelligence.ai_research_intelligence.nvidia_budget_policy.max_tokens_per_day', 50000)
            ->assertJsonPath('rc3_research_intelligence.ai_research_intelligence.nvidia_budget_policy.automatic_retries', 0)
            ->assertJsonPath('rc3_research_intelligence.strategy_comparison_and_exposure.production_strategy_status', 'NO_VALIDATED_STRATEGY_AVAILABLE')
            ->assertJsonPath('rc3_research_intelligence.research_memory_v3.schema_version', 'research-evidence-memory-v3.0')
            ->assertJsonPath('rc3_research_intelligence.research_memory_v3.proposed_admissions_distinct_from_production', true)
            ->assertJsonPath('engine_b_runtime.pause_category', 'none');

        $raw = json_encode($response->json());
        $this->assertStringNotContainsString('nvapi-', (string) $raw);
        $this->assertStringNotContainsString('bridge_secret.txt', (string) $raw);
    }
}
