<?php

namespace Tests\Feature;

use App\Models\ResearchAgent;
use App\Models\Strategy;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Inertia\Testing\AssertableInertia as Assert;
use Tests\TestCase;

class UnifiedWorkspaceV19Test extends TestCase
{
    use RefreshDatabase;

    public function test_v19_dashboard_operational_consistency_and_memory_count_integrity(): void
    {
        $tmpRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.'confluence_v19_dash_'.uniqid();
        mkdir($tmpRoot.DIRECTORY_SEPARATOR.'research_memory', 0777, true);
        config(['confluence.data_root' => $tmpRoot]);

        // Seed 52 synthetic research memory JSONL entries (> legacy 40 cap!) to verify exact total reporting
        $lines = [];
        for ($i = 1; $i <= 52; $i++) {
            $lines[] = json_encode([
                'entry_id' => sprintf('mem-test-%03d', $i),
                'timestamp_utc' => '2026-12-28T00:00:00Z',
                'category' => 'hypothesis_test',
                'agent' => 'Market Analyst',
                'symbol' => 'XAUUSD',
                'timeframe' => 'H1',
                'summary' => "Synthetic historical record #{$i}",
            ]);
        }
        file_put_contents(
            $tmpRoot.DIRECTORY_SEPARATOR.'research_memory'.DIRECTORY_SEPARATOR.'memory_log.jsonl',
            implode("\n", $lines)."\n"
        );

        $agent = new ResearchAgent();
        $agent->name = 'Market Analyst';
        $agent->role = 'market_analyst';
        $agent->provider = 'nvidia_nim';
        $agent->model = 'qwen/qwen4-35b-a3b';
        $agent->status = ResearchAgent::STATUS_ACTIVE;
        $agent->save();

        $strategy = new Strategy();
        $strategy->name = 'ma_crossover';
        $strategy->version = 1;
        $strategy->description = 'Deterministic moving average crossover research template';
        $strategy->status = Strategy::STATUS_ACTIVE;
        $strategy->implementation_ref = 'engine.strategies.ma_crossover';
        $strategy->parameters = ['fast_window' => 20, 'slow_window' => 60];
        $strategy->save();

        $response = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->get('/');

        $response->assertStatus(200)
            ->assertInertia(fn (Assert $page) => $page
                ->component('Dashboard')
                // V1.9 operational consistency fix #1: true memory count (52, NOT capped at 40!)
                ->where('overview.memory_entries_total', 52)
                ->has('overview.total_historical_bars')
                // V1.9 operational consistency fix #2: agents separate DB configured vs runtime state
                ->has('agents', 1, fn (Assert $a) => $a
                    ->where('configured_status', 'active')
                    ->where('runtime_activity_state', 'offline')
                    ->etc()
                )
                // V1.9 operational consistency fix #3: strategies never use ambiguous plain "Active" label
                ->has('strategies', 1, fn (Assert $s) => $s
                    ->where('lifecycle_label', 'Registered Research Template')
                    ->where('authorized_for_demo', false)
                    ->etc()
                )
            );
    }

    public function test_v19_status_snapshot_exposes_detailed_gates_clock_checks_and_no_secrets(): void
    {
        $tmpRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.'confluence_v19_status_'.uniqid();
        mkdir($tmpRoot, 0777, true);
        config(['confluence.data_root' => $tmpRoot]);

        $response = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->getJson('/api/v18/status');

        $response->assertOk()
            ->assertJsonPath('version', '2.0.0-rc5.1')
            ->assertJsonPath('real_money_execution_prohibited', true)
            ->assertJsonPath('demo_execution_currently_active', false)
            ->assertJsonPath('mql5_bridge.protocol_version', 'confluence-mt5-bridge-v1.9.2b')
            ->assertJsonPath('mql5_bridge.ipc_handshake_verified', false)
            ->assertJsonStructure([
                'mql5_bridge' => [
                    'bridge_secret_loaded',
                    'bridge_protocol_compatible',
                    'ipc_handshake_verified',
                    'ipc_last_error_code',
                    'ipc_last_successful_handshake_utc',
                ],
            ]);

        $data = $response->json();

        // All 10 Phase 18 Activation Gates with human metadata
        $gates = $data['phase18_readiness']['gates_detailed'] ?? [];
        $this->assertCount(10, $gates);
        foreach ($gates as $gate) {
            $this->assertArrayHasKey('gate_number', $gate);
            $this->assertArrayHasKey('id', $gate);
            $this->assertArrayHasKey('human_name', $gate);
            $this->assertArrayHasKey('status', $gate);
            $this->assertArrayHasKey('evidence_source', $gate);
            $this->assertArrayHasKey('required_next_action', $gate);
        }

        // All 10 Clock Integrity checks with human metadata
        $clockChecks = $data['clock_integrity']['checks_detailed'] ?? [];
        $this->assertCount(10, $clockChecks);
        foreach ($clockChecks as $chk) {
            $this->assertArrayHasKey('id', $chk);
            $this->assertArrayHasKey('human_name', $chk);
            $this->assertArrayHasKey('why_it_matters', $chk);
            $this->assertArrayHasKey('suggested_action', $chk);
        }

        // Separated live EA feed vs legacy quarantined observations
        $this->assertArrayHasKey('live_ea_feed', $data['clock_integrity'] ?? []);
        $this->assertArrayHasKey('legacy_observation_quarantine', $data['clock_integrity'] ?? []);

        // Zero secrets or raw credentials leaked
        $rawJson = strtolower($response->getContent() ?: '');
        $this->assertStringNotContainsString('nvapi-', $rawJson);
        $this->assertStringNotContainsString('mt5_password', $rawJson);
        $this->assertStringNotContainsString('shared_secret', $rawJson);
    }

    public function test_v19_local_dorillo_portfolio_fonts_and_brand_assets_present(): void
    {
        $assets = [
            public_path('fonts/dm-sans-latin-wght-normal.woff2'),
            public_path('fonts/newsreader-latin-500-normal.woff2'),
            public_path('fonts/newsreader-latin-500-italic.woff2'),
            public_path('fonts/dm-sans-OFL.txt'),
            public_path('fonts/newsreader-OFL.txt'),
            public_path('brand/brand-mark.svg'),
            public_path('brand/brand-mark-dark.svg'),
            public_path('brand/favicon.svg'),
        ];

        foreach ($assets as $asset) {
            $this->assertFileExists($asset, "Missing V1.9 local brand/font asset: {$asset}");
            $this->assertGreaterThan(100, filesize($asset), "Asset unexpectedly tiny: {$asset}");
        }
    }

    public function test_v191_python_subprocess_environment_preserves_linux_shared_library_paths_and_redacts_secrets(): void
    {
        $bridge = app(\App\Services\Research\PythonEngineBridge::class);
        $env = $bridge->buildSubprocessEnvironment(
            forwardNimEnv: false,
            hostEnvOverride: [
                'PATH' => '/usr/bin',
                'LD_LIBRARY_PATH' => '/opt/hostedtoolcache/Python/3.12.9/x64/lib',
                'VIRTUAL_ENV' => '/tmp/venv',
                'APP_KEY' => 'base64:secret-should-be-blocked',
                'NVIDIA_NIM_API_KEY' => 'nvapi-secret-should-not-forward',
            ],
        );

        $this->assertSame('/opt/hostedtoolcache/Python/3.12.9/x64/lib', $env['LD_LIBRARY_PATH'] ?? null);
        $this->assertSame('/tmp/venv', $env['VIRTUAL_ENV'] ?? null);
        $this->assertFalse($env['APP_KEY'] ?? null);
        $this->assertFalse($env['NVIDIA_NIM_API_KEY'] ?? null);
    }
}
