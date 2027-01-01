<?php

namespace Tests\Feature;

use App\Services\Research\PythonEngineBridge;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

class HybridResearchV22Test extends TestCase
{
    use RefreshDatabase;

    private string $tempDataRoot;

    protected function setUp(): void
    {
        parent::setUp();
        $this->tempDataRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.'confluence_v22_laravel_'.bin2hex(random_bytes(5));
        @mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.'checkpoints', 0777, true);
        @mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.'experiments'.DIRECTORY_SEPARATOR.'research_sessions', 0777, true);
        config(['confluence.data_root' => $this->tempDataRoot]);
        config(['confluence.nvidia_nim.enabled' => true]);
        config(['confluence.nvidia_nim.api_key' => 'nvapi'.'-unit-test-fixture-token']);
    }

    protected function tearDown(): void
    {
        $this->deleteDir($this->tempDataRoot);
        parent::tearDown();
    }

    private function deleteDir(string $dir): void
    {
        if (! is_dir($dir)) {
            return;
        }
        foreach (scandir($dir) ?: [] as $item) {
            if ($item === '.' || $item === '..') {
                continue;
            }
            $path = $dir.DIRECTORY_SEPARATOR.$item;
            is_dir($path) ? $this->deleteDir($path) : @unlink($path);
        }
        @rmdir($dir);
    }

    public function test_pending_hybrid_token_gate_fails_closed_on_missing_expired_and_cross_model_tokens(): void
    {
        $bridge = app(PythonEngineBridge::class);
        $this->assertFalse($bridge->hasValidPendingHybridToken(null, 'nvidia/nemotron-3.5-lightning-30b-a3b'));
        $this->assertFalse($bridge->hasValidPendingHybridToken('hybauth-missing', 'nvidia/nemotron-3.5-lightning-30b-a3b'));

        $authFile = $this->tempDataRoot.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'hybrid_auth_confirmations.json';
        file_put_contents($authFile, json_encode([
            [
                'confirm_token' => 'hybauth-valid-001',
                'status' => 'pending',
                'provider' => 'nvidia_nim',
                'model' => 'nvidia/nemotron-3.5-lightning-30b-a3b',
                'expires_at_utc' => now()->utc()->addMinutes(2)->toIso8601String(),
            ],
            [
                'confirm_token' => 'hybauth-expired-002',
                'status' => 'pending',
                'provider' => 'nvidia_nim',
                'model' => 'nvidia/nemotron-3.5-lightning-30b-a3b',
                'expires_at_utc' => now()->utc()->subMinutes(2)->toIso8601String(),
            ],
            [
                'confirm_token' => 'hybauth-used-003',
                'status' => 'consumed',
                'provider' => 'nvidia_nim',
                'model' => 'nvidia/nemotron-3.5-lightning-30b-a3b',
                'expires_at_utc' => now()->utc()->addMinutes(2)->toIso8601String(),
            ],
        ], JSON_THROW_ON_ERROR));

        // Exact model + pending + unexpired passes
        $this->assertTrue($bridge->hasValidPendingHybridToken('hybauth-valid-001', 'nvidia/nemotron-3.5-lightning-30b-a3b'));
        // Cross-model mismatch fails closed
        $this->assertFalse($bridge->hasValidPendingHybridToken('hybauth-valid-001', 'qwen/qwen4-35b-a3b'));
        // Expired token fails closed
        $this->assertFalse($bridge->hasValidPendingHybridToken('hybauth-expired-002', 'nvidia/nemotron-3.5-lightning-30b-a3b'));
        // Consumed replay token fails closed
        $this->assertFalse($bridge->hasValidPendingHybridToken('hybauth-used-003', 'nvidia/nemotron-3.5-lightning-30b-a3b'));

        // Emergency stop fails closed even for a valid token!
        file_put_contents(
            $this->tempDataRoot.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'shared_budget_ledger.json',
            json_encode(['emergency_stop' => true], JSON_THROW_ON_ERROR)
        );
        $this->assertFalse($bridge->hasValidPendingHybridToken('hybauth-valid-001', 'nvidia/nemotron-3.5-lightning-30b-a3b'));
    }

    public function test_local_subprocess_environment_never_receives_nvidia_api_key(): void
    {
        $bridge = app(PythonEngineBridge::class);
        $localEnv = $bridge->buildSubprocessEnvironment(forwardNimEnv: false);
        $this->assertFalse($localEnv['NVIDIA_NIM_API_KEY']);
        $this->assertSame('false', $localEnv['NVIDIA_NIM_ENABLED']);

        $hybEnv = $bridge->buildSubprocessEnvironment(forwardNimEnv: true);
        $this->assertSame('nvapi'.'-unit-test-fixture-token', $hybEnv['NVIDIA_NIM_API_KEY']);
        $this->assertSame('true', $hybEnv['NVIDIA_NIM_ENABLED']);
    }

    public function test_v21_control_endpoint_blocks_unconfirmed_nvidia_hybrid_start_with_403(): void
    {
        $res = $this->postJson('/research/v21/control', [
            'control' => 'ai_research',
            'action' => 'start',
            'provider' => 'nvidia_nim',
            'model' => 'nvidia/nemotron-3.5-lightning-30b-a3b',
            'objective' => 'Attempt unconfirmed hybrid start',
        ]);

        $res->assertStatus(403)
            ->assertJson([
                'ok' => false,
                'code' => 'EXTERNAL_APPROVAL_REQUIRED',
            ]);
    }

    public function test_v21_control_endpoint_rejects_holdout_objective_at_prepare_hybrid_with_403(): void
    {
        $res = $this->postJson('/research/v21/control', [
            'control' => 'ai_research',
            'action' => 'prepare_hybrid',
            'provider' => 'nvidia_nim',
            'model' => 'nvidia/nemotron-3.5-lightning-30b-a3b',
            'objective' => 'Evaluate strategy on the sealed holdout partition',
        ]);

        $res->assertStatus(403)
            ->assertJson([
                'ok' => false,
                'code' => 'OBJECTIVE_SCOPE_VIOLATION',
            ]);
    }
}
