<?php

namespace Tests\Feature;

use App\Models\Experiment;
use App\Models\MarketDataset;
use App\Services\Research\MarketDatasetRegistry;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Process;
use Illuminate\Support\Str;
use Tests\TestCase;

class MarketLibraryV15Test extends TestCase
{
    use RefreshDatabase;

    private string $tempDataRoot;

    protected function setUp(): void
    {
        parent::setUp();

        $this->assertSame('sqlite', config('database.default'));
        $this->assertSame(':memory:', config('database.connections.sqlite.database'));

        $this->tempDataRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.'confluence_v15_'.Str::random(8);
        foreach ([
            'market_data/raw',
            'market_data/processed',
            'market_data/manifests',
            'market_data/quality_reports',
            'market_data/acquisition_checkpoints',
            'market_data/exposure_registry',
            'market_data/quarantined',
            'checkpoints',
        ] as $sub) {
            mkdir($this->tempDataRoot.DIRECTORY_SEPARATOR.str_replace('/', DIRECTORY_SEPARATOR, $sub), 0777, true);
        }
        config([
            'confluence.data_root' => $this->tempDataRoot,
            'confluence.nvidia_nim.api_key' => 'nvapi-secret-must-never-leak-to-mt5',
            'confluence.nvidia_nim.enabled' => true,
        ]);
    }

    protected function tearDown(): void
    {
        $this->cleanDir($this->tempDataRoot);
        parent::tearDown();
    }

    private function cleanDir(string $dir): void
    {
        if (! is_dir($dir)) {
            return;
        }
        foreach (scandir($dir) ?: [] as $item) {
            if ($item === '.' || $item === '..') {
                continue;
            }
            $p = $dir.DIRECTORY_SEPARATOR.$item;
            is_dir($p) ? $this->cleanDir($p) : @unlink($p);
        }
        @rmdir($dir);
    }

    public function test_market_library_api_and_quality_report_strictly_redact_protected_period_stats(): void
    {
        $parquetPath = $this->tempDataRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'processed'.DIRECTORY_SEPARATOR.'XAUUSD_H1_v2.parquet';
        file_put_contents($parquetPath, 'synthetic-v2-parquet-payload');
        $sha = hash_file('sha256', $parquetPath);

        $qualityPath = $this->tempDataRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'quality_reports'.DIRECTORY_SEPARATOR.'ds-v2_quality.json';
        file_put_contents($qualityPath, json_encode([
            'schema_version' => 'v1.5',
            'quality_status' => 'validated',
            'spread_integrity' => [
                'spread_quality_grade' => 'recorded_with_extreme_observations',
                'recorded_distribution_admin_only' => ['p99_points' => 140, 'max_points' => 260],
            ],
            'yearly_summaries' => [
                ['year' => 2024, 'bar_count' => 6000, 'overlaps_protected_partition' => false, 'median_spread_points' => 24.0, 'max_spread_points' => 95],
                ['year' => 2026, 'bar_count' => 5800, 'overlaps_protected_partition' => true, 'median_spread_points' => 31.0, 'max_spread_points' => 260],
            ],
        ], JSON_THROW_ON_ERROR));

        $manifestPath = $this->tempDataRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'manifests'.DIRECTORY_SEPARATOR.'ds-v2.json';
        file_put_contents($manifestPath, json_encode([
            'dataset_uuid' => 'ds-v2',
            'dataset_version' => 2,
            'dataset_role' => 'expanded_historical_archive',
            'symbol' => 'XAUUSD',
            'timeframe' => 'H1',
            'sha256' => $sha,
            'quality_status' => 'validated',
            'quality_report_path' => $qualityPath,
            'spread_quality_grade' => 'recorded_with_extreme_observations',
            'exposure_status' => 'naive_final_20pct_overlaps_prior_exposure',
            'research_eligibility' => 'research_ready_overlapping_tail_requires_protocol',
            'protected_distribution_stats' => ['secret_holdout_vol' => 0.99],
            'protected_partition' => [
                'protected_period_status' => 'naive_final_20pct_overlaps_prior_exposure',
                'naive_final_20pct_overlaps_prior_exposure' => true,
                'naive_final_20pct_independent' => false,
            ],
        ], JSON_THROW_ON_ERROR));

        // Add a quarantined manifest separately (must NOT be mixed into validated datasets)
        file_put_contents(
            $this->tempDataRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'manifests'.DIRECTORY_SEPARATOR.'ds-bad.json',
            json_encode([
                'dataset_uuid' => 'ds-bad',
                'symbol' => 'EURUSD',
                'timeframe' => 'M15',
                'dataset_version' => 2,
                'quality_status' => 'quarantined',
                'quarantine_reason' => 'Detected 3 bars violating OHLC price invariants.',
                'sha256' => str_repeat('f', 64),
                'research_eligibility' => 'quarantined',
            ], JSON_THROW_ON_ERROR)
        );

        $dataset = app(MarketDatasetRegistry::class)->register([
            'symbol' => 'XAUUSD',
            'timeframe' => 'H1',
            'source' => 'mt5',
            'status' => MarketDataset::STATUS_VALIDATED,
            'period_start' => '2021-12-27T01:00:00Z',
            'period_end' => '2026-12-25T01:00:00Z',
            'bar_count' => 29396,
            'storage_path' => $parquetPath,
            'sha256' => $sha,
            'metadata' => [
                'dataset_version' => 2,
                'dataset_role' => 'expanded_historical_archive',
                'quality_report_path' => $qualityPath,
            ],
        ]);

        // 1. Market library API returns enriched inventory, separates quarantined items, and strips protected stats
        $libResp = $this->getJson('/api/research/datasets/library')
            ->assertOk()
            ->assertJson([
                'schema_version' => 'v1.5',
                'total_datasets' => 1,
                'expanded_archive_count' => 1,
                'quarantined_count' => 1,
                'protected_period_stats_redacted' => true,
                'separate_from_ai_research_grants' => true,
                'auto_research_on_acquisition_complete' => false,
            ]);
        $this->assertStringNotContainsString('secret_holdout_vol', $libResp->getContent());

        // 2. Quality report API strictly redacts admin distribution stats and protected-year spread values
        $qResp = $this->getJson("/api/research/datasets/{$dataset->uuid}/quality")
            ->assertOk()
            ->assertJson([
                'uuid' => $dataset->uuid,
                'protected_period_stats_redacted' => true,
                'protected_charts_available' => false,
            ]);
        $payload = $qResp->json();
        $this->assertArrayNotHasKey('recorded_distribution_admin_only', $payload['quality_report']['spread_integrity']);
        $this->assertTrue($payload['quality_report']['spread_integrity']['protected_distribution_redacted']);
        $yr2024 = collect($payload['quality_report']['yearly_summaries'])->firstWhere('year', 2024);
        $yr2026 = collect($payload['quality_report']['yearly_summaries'])->firstWhere('year', 2026);
        $this->assertArrayHasKey('median_spread_points', $yr2024);
        $this->assertArrayNotHasKey('median_spread_points', $yr2026);
        $this->assertTrue($yr2026['distribution_stats_redacted']);
    }

    public function test_acquisition_routes_never_forward_nvidia_key_and_never_launch_research(): void
    {
        $newParquet = $this->tempDataRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'processed'.DIRECTORY_SEPARATOR.'EURUSD_H4_v2.parquet';
        file_put_contents($newParquet, 'fake-eurusd-h4-5y-parquet');
        $sha = hash_file('sha256', $newParquet);

        Process::fake([
            '*' => Process::result(output: json_encode([
                'ok' => true,
                'job_id' => 'acq-test-001',
                'status' => 'completed',
                'auto_research_triggered' => false,
                'published_datasets' => [[
                    'dataset_uuid' => 'man-eurusd-h4-v2',
                    'dataset_version' => 2,
                    'dataset_role' => 'expanded_historical_archive',
                    'schema_version' => 'v1.5',
                    'symbol' => 'EURUSD',
                    'timeframe' => 'H4',
                    'source' => 'mt5',
                    'broker_server' => 'MetaQuotes-Demo',
                    'period_start_utc' => '2021-12-27T00:00:00+00:00',
                    'period_end_utc' => '2026-12-25T00:00:00+00:00',
                    'span_days' => 1824.0,
                    'span_years' => 4.99,
                    'coverage_tier' => 'extended_5y',
                    'bar_count' => 7784,
                    'storage_path' => $newParquet,
                    'file_size_bytes' => filesize($newParquet),
                    'sha256' => $sha,
                    'quality_status' => 'validated',
                    'spread_quality_grade' => 'all_zero_fallback_required',
                    'exposure_status' => 'naive_final_20pct_overlaps_prior_exposure',
                    'research_eligibility' => 'research_ready_overlapping_tail_requires_protocol',
                ]],
                'quarantined_datasets' => [[
                    'dataset_uuid' => 'man-quarantined',
                    'symbol' => 'XAUUSD',
                    'timeframe' => 'M15',
                    'quality_status' => 'quarantined',
                    'sha256' => str_repeat('e', 64),
                ]],
                'duplicate_datasets_skipped' => [],
                'errors' => [],
            ], JSON_THROW_ON_ERROR)),
        ]);

        $this->post('/research/datasets/acquire', [
            'symbols' => ['EURUSD'],
            'timeframes' => ['H4'],
            'years' => 5,
        ])->assertRedirect();

        // Validated dataset registered cleanly; quarantined dataset NOT registered; ZERO research experiments created!
        $this->assertSame(1, MarketDataset::count());
        $ds = MarketDataset::firstOrFail();
        $this->assertSame('EURUSD', $ds->symbol);
        $this->assertSame('H4', $ds->timeframe);
        $this->assertSame(7784, $ds->bar_count);
        $this->assertSame(0, Experiment::count());

        // Confirm NVIDIA_NIM_API_KEY was NEVER forwarded to the MT5 acquisition subprocess!
        Process::assertRan(function ($process) {
            return ($process->environment['NVIDIA_NIM_API_KEY'] ?? false) === false
                && ($process->environment['NVIDIA_NIM_ENABLED'] ?? 'false') === 'false';
        });
    }

    public function test_v151_pre_exposure_protocol_enforces_end_utc_and_forwards_cutoff(): void
    {
        $parquetPath = $this->tempDataRoot.DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'processed'.DIRECTORY_SEPARATOR.'XAUUSD_H1_v2.parquet';
        file_put_contents($parquetPath, 'synthetic-v2-xauusd-h1');
        $sha = hash_file('sha256', $parquetPath);

        $dataset = app(MarketDatasetRegistry::class)->register([
            'symbol' => 'XAUUSD',
            'timeframe' => 'H1',
            'source' => 'mt5',
            'status' => MarketDataset::STATUS_VALIDATED,
            'period_start' => '2021-12-27T01:00:00Z',
            'period_end' => '2026-12-25T01:00:00Z',
            'bar_count' => 29396,
            'storage_path' => $parquetPath,
            'sha256' => $sha,
        ]);

        // 1. Missing end_utc for chronological_pre_exposure_60_20_20 must be rejected before calling Python!
        Process::fake();
        $this->post('/research/worker/enqueue', [
            'dataset_uuid' => $dataset->uuid,
            'strategy_name' => 'ma_crossover',
            'provider' => 'local_deterministic',
            'evaluation_mode' => 'chronological_pre_exposure_60_20_20',
        ])->assertRedirect()
            ->assertSessionHas('flash.type', 'error');
        Process::assertNothingRan();

        // 2. Valid end_utc forwards exact --evaluation-mode and --end-utc flags cleanly
        Process::fake([
            '*' => Process::result(output: json_encode([
                'ok' => true,
                'job' => ['job_id' => 'job-v151-test'],
            ], JSON_THROW_ON_ERROR)),
        ]);
        $this->post('/research/worker/enqueue', [
            'dataset_uuid' => $dataset->uuid,
            'strategy_name' => 'ma_crossover',
            'provider' => 'local_deterministic',
            'evaluation_mode' => 'chronological_pre_exposure_60_20_20',
            'end_utc' => '2026-09-28T00:00:00Z',
        ])->assertRedirect()
            ->assertSessionHas('flash.type', 'success');

        Process::assertRan(function ($process) {
            $cmd = is_array($process->command) ? implode(' ', $process->command) : (string) $process->command;

            return str_contains($cmd, '--evaluation-mode chronological_pre_exposure_60_20_20')
                && str_contains($cmd, '--end-utc 2026-09-28T00:00:00Z');
        });
    }
}
