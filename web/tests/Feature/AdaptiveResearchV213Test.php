<?php

namespace Tests\Feature;

use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

class AdaptiveResearchV213Test extends TestCase
{
    use RefreshDatabase;

    private string $tempDataRoot;

    protected function setUp(): void
    {
        parent::setUp();
        $this->tempDataRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.'confluence_v213_'.bin2hex(random_bytes(5));
        @mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.'checkpoints', 0777, true);
        @mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.'experiments'.DIRECTORY_SEPARATOR.'research_sessions', 0777, true);
        @mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.'research_memory', 0777, true);
        config(['confluence.data_root' => $this->tempDataRoot]);
    }

    protected function tearDown(): void
    {
        $this->removeDirectory($this->tempDataRoot);
        parent::tearDown();
    }

    private function removeDirectory(string $dir): void
    {
        if (! is_dir($dir)) {
            return;
        }
        $items = new \RecursiveIteratorIterator(
            new \RecursiveDirectoryIterator($dir, \FilesystemIterator::SKIP_DOTS),
            \RecursiveIteratorIterator::CHILD_FIRST
        );
        foreach ($items as $item) {
            $item->isDir() ? @rmdir($item->getPathname()) : @unlink($item->getPathname());
        }
        @rmdir($dir);
    }

    public function test_v213_research_session_report_exposes_adaptive_findings_hypotheses_duplicates_and_trial_breakdown(): void
    {
        $sid = 'res-v213adapt01';
        $sessDir = $this->tempDataRoot.DIRECTORY_SEPARATOR.'experiments'.DIRECTORY_SEPARATOR.'research_sessions'.DIRECTORY_SEPARATOR.$sid;
        @mkdir($sessDir, 0777, true);

        $report = [
            'schema_version' => 'v2.1.3-research-session-v1',
            'session_id' => $sid,
            'objective' => 'Adaptive XAUUSD validation follow-up',
            'status' => 'COMPLETED',
            'outcome_summary' => 'COMPLETED: 2/2 XAUUSD evaluations (8 backtests, 4 duplicates prevented) — 0 qualified, 2 rejected, 0 inconclusive.',
            'provider_requested' => 'local_deterministic',
            'provider_actual' => 'local_deterministic',
            'provider_disclosure' => 'Executed 100% locally (0 external LLM calls).',
            'preset' => 'quick',
            'target_duration_minutes' => 5,
            'started_at_utc' => '2027-01-01T14:00:00+00:00',
            'ended_at_utc' => '2027-01-01T14:00:18+00:00',
            'datasets_used' => ['H1' => ['filename' => 'XAUUSD_H1_test.parquet', 'pre_exposure_bars' => 27986]],
            'exclusive_holdout_cutoff_utc' => '2026-09-28T00:00:00Z',
            'holdout_rows_accessed' => 0,
            'qualification_thresholds' => ['min_closed_trades_validation' => 30],
            'multiple_testing' => [
                'cumulative_n_trials' => 148,
                'xauusd_n_trials' => 136,
                'cross_trial_sharpe_std' => 0.041,
                'session_tested_candidates' => 2,
                'duplicate_evaluation_rows_collapsed' => 8,
                'campaign_breakdown' => [
                    ['campaign' => 'Operation 05', 'raw_evaluation_rows' => 21, 'unique_configurations' => 21, 'duplicate_rows_collapsed' => 0, 'symbols' => ['XAUUSD']],
                    ['campaign' => 'res-v213adapt01', 'raw_evaluation_rows' => 2, 'unique_configurations' => 2, 'duplicate_rows_collapsed' => 0, 'symbols' => ['XAUUSD']],
                ],
            ],
            'counts' => [
                'planned_evaluations' => 2,
                'completed_evaluations' => 2,
                'completed_backtests' => 8,
                'qualified_candidates' => 0,
                'rejected_candidates' => 2,
                'inconclusive_candidates' => 0,
                'memory_admitted' => 2,
                'memory_rejected' => 0,
                'duplicates_prevented' => 4,
                'memory_guided_hypotheses' => 2,
            ],
            'previous_findings_utilized' => [
                'eligible_memory_records_analyzed' => 14,
                'promising_patterns_count' => 4,
                'memory_ids_referenced' => ['mem-e22dbf4fe5'],
                'avoided_patterns' => [
                    ['strategy_name' => 'mean_reversion_zscore', 'timeframe' => 'H1', 'reason' => 'Negative prior validation (-$998.69, 11.47% DD).', 'memory_entry_ids' => ['mem-00b6682538']],
                ],
                'findings' => [],
            ],
            'newly_generated_hypotheses' => [
                [
                    'candidate_id' => 'cand-01-adapt_breakout_h1_slow',
                    'blueprint_id' => 'adapt_breakout_h1_slow',
                    'strategy_name' => 'breakout',
                    'timeframe' => 'H1',
                    'hypothesis_origin' => 'memory_guided_refinement',
                    'target_weakness' => 'G6_statistical_reliability',
                    'rationale' => 'Guided by mem-e22dbf4fe5 to test slower Donchian channel.',
                    'parent_memory_ids' => ['mem-e22dbf4fe5'],
                    'params' => ['entry_window' => 32, 'exit_window' => 16],
                    'risk_config' => ['max_risk_per_trade_pct' => 0.45],
                ],
            ],
            'duplicates_prevented' => [
                'count' => 4,
                'prevented' => [
                    ['blueprint_id' => 'xau_h1_breakout_long_v1', 'strategy_name' => 'breakout', 'timeframe' => 'H1', 'canonical_fingerprint' => 'abc123', 'reason' => 'previously_evaluated_identical_configuration'],
                ],
            ],
            'production_strategy_gate' => 'NO_VALIDATED_STRATEGY_AVAILABLE',
            'auto_promotion_permitted' => false,
            'candidates' => [],
            'lessons_learned' => ['Statistical power bottleneck (G6) remained primary hurdle under cumulative N_trials=148.'],
            'evidence_supported_findings' => ['Evaluated 2 adaptive XAUUSD configurations with 0 holdout rows accessed.'],
            'proposed_next_research_direction' => 'Refine volatility-filtered trend exit geometry.',
            'memory_governance_outcomes' => [],
            'generated_at_utc' => '2027-01-01T14:00:18+00:00',
        ];
        file_put_contents($sessDir.DIRECTORY_SEPARATOR.'report.json', json_encode($report, JSON_PRETTY_PRINT));

        $this->getJson("/api/v21/research/sessions/{$sid}")
            ->assertOk()
            ->assertJsonPath('ok', true)
            ->assertJsonPath('report_ready', true)
            ->assertJsonPath('report.schema_version', 'v2.1.3-research-session-v1')
            ->assertJsonPath('report.duplicates_prevented.count', 4)
            ->assertJsonPath('report.previous_findings_utilized.eligible_memory_records_analyzed', 14)
            ->assertJsonPath('report.newly_generated_hypotheses.0.parent_memory_ids.0', 'mem-e22dbf4fe5')
            ->assertJsonPath('report.multiple_testing.cumulative_n_trials', 148)
            ->assertJsonPath('report.lessons_learned.0', 'Statistical power bottleneck (G6) remained primary hurdle under cumulative N_trials=148.');
    }

    public function test_v213_status_snapshot_exposes_version_213_and_live_reconciled_trial_metrics(): void
    {
        $this->getJson('/api/v18/status')
            ->assertOk()
            ->assertJsonPath('version', '2.1.3')
            ->assertJsonPath('real_money_execution_prohibited', true)
            ->assertJsonPath('v21_trader_workspace.genesis_iii_reconciliation.live_reconciled_n_trials', 0);
    }

    public function test_v213_research_control_accepts_5000_char_multiline_objective_without_truncation_and_rejects_5001(): void
    {
        // Seed a minimal valid pre-exposure XAUUSD Parquet dataset inside isolated tempDataRoot
        $procDir = $this->tempDataRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'processed';
        @mkdir($procDir, 0777, true);
        $parquetPath = $procDir.DIRECTORY_SEPARATOR.'XAUUSD_H1_20250101_20260920_v213obj.parquet';
        $pyBin = (string) config('confluence.python_bin');
        $genCmd = sprintf(
            '%s -c "import pandas as pd, numpy as np; ts=pd.date_range(\'2026-08-01\', periods=220, freq=\'1h\', tz=\'UTC\'); c=2800+np.cumsum(np.random.default_rng(7).normal(0.2,3.0,len(ts))); pd.DataFrame({\'timestamp_utc\':ts,\'open\':c,\'high\':c+2,\'low\':c-2,\'close\':c,\'tick_volume\':100,\'spread\':20.0}).to_parquet(r\'%s\', index=False)"',
            escapeshellarg($pyBin),
            $parquetPath
        );
        exec($genCmd, $out, $rc);
        $this->assertSame(0, $rc, 'Failed to create synthetic pre-exposure Parquet fixture.');

        // 1) 5,001 chars MUST fail Laravel validation with HTTP 422 (never silently truncated!)
        $this->postJson('/research/v21/control', [
            'control' => 'ai_research',
            'action' => 'start',
            'preset' => 'quick',
            'provider' => 'local_deterministic',
            'objective' => str_repeat('B', 5001),
        ])->assertStatus(422)->assertJsonValidationErrors(['objective']);

        // 2) Long multiline objective (~4,600 chars with blank lines, quotes, and Unicode) preserved verbatim
        $para = "Paragraph A — XAUUSD H1/H4 adaptive validation.\n- Verify 1.5x/2.0x stress & \"quoted\" notes under \$10,000 capital.\n\n";
        $longObj = trim(str_repeat($para, 38));
        $this->assertGreaterThan(4000, mb_strlen($longObj));
        $this->assertLessThanOrEqual(5000, mb_strlen($longObj));

        $startRes = $this->postJson('/research/v21/control', [
            'control' => 'ai_research',
            'action' => 'start',
            'preset' => 'quick',
            'provider' => 'local_deterministic',
            'objective' => $longObj,
        ])->assertOk()->assertJsonPath('ok', true);

        $sid = (string) $startRes->json('session_id');
        $this->assertSame($longObj, (string) $startRes->json('objective'));

        // Verify persisted session & API endpoint return the exact complete multiline objective
        $this->getJson("/api/v21/research/sessions/{$sid}")
            ->assertOk()
            ->assertJsonPath('session.objective', $longObj);

        // Cleanly cancel so next boundary check can run
        $this->postJson('/research/v21/control', [
            'control' => 'ai_research',
            'action' => 'stop',
        ])->assertOk();

        // 3) Exact 5,000-character boundary succeeds without truncation
        $exact5000 = str_repeat('C', 5000);
        $this->postJson('/research/v21/control', [
            'control' => 'ai_research',
            'action' => 'start',
            'preset' => 'quick',
            'provider' => 'local_deterministic',
            'objective' => $exact5000,
        ])->assertOk()->assertJsonPath('objective', $exact5000);
    }
}
