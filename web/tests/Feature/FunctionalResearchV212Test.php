<?php

namespace Tests\Feature;

use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Process;
use Tests\TestCase;

class FunctionalResearchV212Test extends TestCase
{
    use RefreshDatabase;

    private function makeIsolatedDataRoot(string $prefix): string
    {
        $tmpRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.$prefix.'_'.uniqid();
        mkdir($tmpRoot, 0777, true);
        config(['confluence.data_root' => $tmpRoot]);

        return $tmpRoot;
    }

    private function seedPreExposureXauusdParquet(string $dataRoot): void
    {
        $python = (string) config('confluence.python_bin');
        $repo = (string) config('confluence.repo_root');
        $script = <<<'PY'
import sys, pathlib
import numpy as np, pandas as pd
root = pathlib.Path(sys.argv[1])
out = root / "market_data" / "processed" / "XAUUSD_H1_20250101_20250601_v212_laravel.parquet"
out.parent.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(19)
n = 360
ts = pd.date_range("2025-01-01T00:00:00Z", periods=n, freq="1h", tz="UTC")
close = 2680.0 + np.cumsum(rng.normal(0.08, 3.8, size=n))
open_p = np.roll(close, 1); open_p[0] = close[0]
high = np.maximum(open_p, close) + np.abs(rng.normal(2.2, 1.1, size=n))
low = np.minimum(open_p, close) - np.abs(rng.normal(2.2, 1.1, size=n))
pd.DataFrame({
    "timestamp_utc": ts, "open": open_p, "high": high, "low": low, "close": close,
    "tick_volume": rng.integers(60, 420, size=n), "spread": np.full(n, 20.0),
}).to_parquet(out, index=False)
PY;
        Process::path($repo)
            ->timeout(30)
            ->run([$python, '-c', $script, $dataRoot])
            ->throw();
    }

    public function test_v212_research_sessions_and_report_endpoints_expose_real_persisted_execution(): void
    {
        $tmpRoot = $this->makeIsolatedDataRoot('confluence_v212_research');
        $this->seedPreExposureXauusdParquet($tmpRoot);

        // Start a real bounded Quick session via the dashboard control route
        $startRes = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->postJson('/research/v21/control', [
                'control' => 'ai_research',
                'action' => 'start',
                'preset' => 'quick',
                'provider' => 'local_deterministic',
                'objective' => 'Laravel V2.1.2 end-to-end session report test',
            ]);

        $startRes->assertOk()
            ->assertJsonPath('ok', true)
            ->assertJsonPath('state', 'QUEUED')
            ->assertJsonPath('provider', 'local_deterministic');

        $sessionId = (string) $startRes->json('session_id');
        $this->assertMatchesRegularExpression('/^res-[a-f0-9]{10}$/', $sessionId);
        $this->assertGreaterThan(0, (int) $startRes->json('enqueued_jobs'));

        // Verify worker_queue.json was genuinely written with queued jobs!
        $queueFile = $tmpRoot.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'worker_queue.json';
        $this->assertFileExists($queueFile);
        $queueData = json_decode((string) file_get_contents($queueFile), true);
        $this->assertIsArray($queueData);
        $this->assertNotEmpty($queueData);

        // Session list & live report endpoints return real persisted state before Engine B finishes
        $listBefore = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->getJson('/api/v21/research/sessions');
        $listBefore->assertOk()
            ->assertJsonPath('active_session_id', $sessionId)
            ->assertJsonCount(1, 'sessions');

        $liveReport = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->getJson("/api/v21/research/sessions/{$sessionId}");
        $liveReport->assertOk()
            ->assertJsonPath('ok', true)
            ->assertJsonPath('report_ready', false)
            ->assertJsonPath('session.session_id', $sessionId);

        // Execute one bounded Engine B loop via CLI to genuinely run all deterministic backtests & write report.json
        $python = (string) config('confluence.python_bin');
        $repo = (string) config('confluence.repo_root');
        Process::path($repo)
            ->timeout(90)
            ->run([
                $python, '-m', 'engine.cli',
                '--data-root', $tmpRoot,
                'engine-b-run',
                '--poll-interval', '0.05',
                '--max-ticks', '10',
            ])
            ->throw();

        // Now GET /api/v21/research/sessions/{sessionId} returns the complete persisted report!
        $finalReport = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->getJson("/api/v21/research/sessions/{$sessionId}");
        $finalReport->assertOk()
            ->assertJsonPath('ok', true)
            ->assertJsonPath('report_ready', true)
            ->assertJsonPath('report.session_id', $sessionId)
            ->assertJsonPath('report.status', 'COMPLETED')
            ->assertJsonPath('report.provider_actual', 'local_deterministic')
            ->assertJsonPath('report.holdout_rows_accessed', 0)
            ->assertJsonPath('report.auto_promotion_permitted', false);

        $this->assertGreaterThan(0, (int) $finalReport->json('report.counts.completed_evaluations'));
        $this->assertGreaterThan(0, (int) $finalReport->json('report.counts.completed_backtests'));

        // Verify /api/v18/status reflects completed_evaluations, completed_backtests, and report_available!
        $statusRes = $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->getJson('/api/v18/status?fresh=1');
        $statusRes->assertOk()
            ->assertJsonPath('version', '2.1.3')
            ->assertJsonPath('v21_trader_workspace.controls.ai_research.state', 'COMPLETED')
            ->assertJsonPath('v21_trader_workspace.controls.ai_research.report_available', true);
    }

    public function test_v212_research_report_endpoint_rejects_traversal_and_non_loopback(): void
    {
        $this->makeIsolatedDataRoot('confluence_v212_sec');

        $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->getJson('/api/v21/research/sessions/nonexistent_session_999')
            ->assertStatus(404);

        $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1'])
            ->getJson('/api/v21/research/sessions/..%2F..%2Fetc')
            ->assertStatus(404);

        $this->withServerVariables(['REMOTE_ADDR' => '10.0.0.5'])
            ->getJson('/api/v21/research/sessions')
            ->assertStatus(403);
    }
}
