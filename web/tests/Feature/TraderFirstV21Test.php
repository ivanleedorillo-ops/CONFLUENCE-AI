<?php

namespace Tests\Feature;

use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

class TraderFirstV21Test extends TestCase
{
    use RefreshDatabase;

    private function makeIsolatedDataRoot(string $prefix): string
    {
        $tmpRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.$prefix.'_'.uniqid();
        mkdir($tmpRoot, 0777, true);
        config(['confluence.data_root' => $tmpRoot]);

        return $tmpRoot;
    }

    public function test_v21_status_exposes_trader_first_workspace_four_controls_and_six_experiment_roadmap(): void
    {
        $this->makeIsolatedDataRoot('confluence_v21_status');

        $response = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->getJson('/api/v18/status');

        $response->assertOk()
            ->assertJsonPath('version', '2.1.3')
            ->assertJsonPath('v21_trader_workspace.primary_instrument', 'XAUUSD')
            ->assertJsonPath('v21_trader_workspace.experiment_7_removed_from_active_roadmap', true)
            ->assertJsonPath('v21_trader_workspace.historical_eurusd_archives_preserved', true)
            ->assertJsonPath('v21_trader_workspace.controls.auto_trading.available', false)
            ->assertJsonPath('v21_trader_workspace.controls.auto_trading.status_label', 'Unavailable')
            ->assertJsonPath('v21_trader_workspace.genesis_iii_reconciliation.cumulative_trial_denominator_binding', 146)
            ->assertJsonPath('v21_trader_workspace.genesis_iii_reconciliation.historical_unresolved_nvidia_tokens_preserved', 7805)
            ->assertJsonPath('v21_trader_workspace.genesis_iii_reconciliation.confirmation_duration_estimate_scope.applies_to_xauusd', false)
            ->assertJsonCount(6, 'v21_trader_workspace.experiment_roadmap');
    }

    private function seedPreExposureXauusdParquet(string $dataRoot): void
    {
        $python = (string) config('confluence.python_bin');
        $repo = (string) config('confluence.repo_root');
        $script = <<<'PY'
import sys, pathlib
import numpy as np, pandas as pd
root = pathlib.Path(sys.argv[1])
out = root / "market_data" / "processed" / "XAUUSD_H1_20250101_20250601_phpunit.parquet"
out.parent.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(7)
n = 360
ts = pd.date_range("2025-01-01T00:00:00Z", periods=n, freq="1h", tz="UTC")
close = 2650.0 + np.cumsum(rng.normal(0.05, 3.5, size=n))
open_p = np.roll(close, 1); open_p[0] = close[0]
high = np.maximum(open_p, close) + np.abs(rng.normal(2.0, 1.0, size=n))
low = np.minimum(open_p, close) - np.abs(rng.normal(2.0, 1.0, size=n))
pd.DataFrame({
    "timestamp_utc": ts, "open": open_p, "high": high, "low": low, "close": close,
    "tick_volume": rng.integers(50, 400, size=n), "spread": np.full(n, 20.0),
}).to_parquet(out, index=False)
PY;
        \Illuminate\Support\Facades\Process::path($repo)
            ->timeout(30)
            ->run([$python, '-c', $script, $dataRoot])
            ->throw();
    }

    public function test_v21_four_primary_controls_enforce_safety_idempotency_and_block_auto_trading_bypass(): void
    {
        $tmpRoot = $this->makeIsolatedDataRoot('confluence_v21_controls');

        // 1. Power AI start -> safe observation mode, duplicate rejected, stop succeeds
        $pStart = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v21/control', ['control' => 'power_ai', 'action' => 'start']);
        $pStart->assertOk()
            ->assertJsonPath('powered_on', true)
            ->assertJsonPath('operating_mode', 'MT5_OBSERVATION')
            ->assertJsonPath('broker_execution_enabled', false);

        $pDup = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v21/control', ['control' => 'power_ai', 'action' => 'start']);
        $pDup->assertStatus(409)->assertJsonPath('code', 'duplicate_start_rejected');

        // 2. Data Gathering start -> DISCONNECTED when no live MT5 bridge, holdouts locked
        $dg = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v21/control', ['control' => 'data_gathering', 'action' => 'start']);
        $dg->assertOk()
            ->assertJsonPath('state', 'DISCONNECTED')
            ->assertJsonPath('sealed_holdout_locked', true)
            ->assertJsonPath('quarantined_observations_locked', 2721);

        // 3. AI Research: external NVIDIA without grant -> HTTP 403; empty datasets -> 409; Local Quick 5m on real Parquet -> queues, pauses, resumes, cancels
        $nv = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v21/control', [
                'control' => 'ai_research',
                'action' => 'start',
                'preset' => 'quick',
                'provider' => 'nvidia_nim',
            ]);
        $nv->assertStatus(403)->assertJsonPath('code', 'EXTERNAL_APPROVAL_REQUIRED');

        // Without approved historical Parquet datasets, V2.1.2 MUST refuse timer-only start!
        $noDs = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v21/control', [
                'control' => 'ai_research',
                'action' => 'start',
                'preset' => 'quick',
                'objective' => 'Should fail without datasets',
            ]);
        $noDs->assertStatus(409)->assertJsonPath('code', 'no_eligible_xauusd_datasets');

        $this->seedPreExposureXauusdParquet($tmpRoot);

        $rStart = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v21/control', [
                'control' => 'ai_research',
                'action' => 'start',
                'preset' => 'quick',
                'objective' => 'Test XAUUSD structure under 1.5x costs',
            ]);
        $rStart->assertOk()
            ->assertJsonPath('state', 'QUEUED')
            ->assertJsonPath('target_duration_minutes', 5)
            ->assertJsonPath('scientific_thresholds_preserved', true);
        $this->assertGreaterThan(0, (int) $rStart->json('enqueued_jobs'));

        $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v21/control', ['control' => 'ai_research', 'action' => 'pause'])
            ->assertOk()
            ->assertJsonPath('state', 'PAUSED');

        $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v21/control', ['control' => 'ai_research', 'action' => 'resume'])
            ->assertOk()
            ->assertJsonPath('state', 'RUNNING');

        $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v21/control', ['control' => 'ai_research', 'action' => 'stop'])
            ->assertOk()
            ->assertJsonPath('state', 'CANCELLED');

        // 4. Auto Trading browser toggle bypass MUST be rejected with HTTP 403!
        $autoBypass = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v21/control', ['control' => 'auto_trading', 'action' => 'start']);
        $autoBypass->assertStatus(403)
            ->assertJsonPath('code', 'auto_trading_browser_bypass_blocked');

        // 5. Account allocated capital configuration with small balance ($500) discloses lot flooring honestly
        $alloc = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v21/control', [
                'control' => 'account',
                'action' => 'configure_allocation',
                'allocated_budget_usd' => 500,
                'risk_per_trade_pct' => 0.5,
            ]);
        $alloc->assertOk()
            ->assertJsonPath('small_balance_feasibility.trade_available', false)
            ->assertJsonPath('small_balance_feasibility.code', 'NO_TRADE_MINIMUM_VOLUME');

        // 6. Power AI stop cleans up safely
        $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v21/control', ['control' => 'power_ai', 'action' => 'stop'])
            ->assertOk()
            ->assertJsonPath('powered_on', false)
            ->assertJsonPath('persistent_dashboard_protected', true);
    }

    public function test_v21_control_rejects_arbitrary_non_allowlisted_actions_and_non_loopback_clients(): void
    {
        $this->makeIsolatedDataRoot('confluence_v21_sec');

        // Non-allowlisted control or action rejected via 422 validation
        $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v21/control', ['control' => 'shell_exec', 'action' => 'start'])
            ->assertStatus(422);

        // Non-loopback client rejected fail-closed by LoopbackOnly middleware (403)
        $this->withServerVariables(['REMOTE_ADDR' => '192.168.1.55'])
            ->postJson('/research/v21/control', ['control' => 'power_ai', 'action' => 'start'])
            ->assertStatus(403);
    }
}
