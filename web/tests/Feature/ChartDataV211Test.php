<?php

namespace Tests\Feature;

use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\File;
use Tests\TestCase;

class ChartDataV211Test extends TestCase
{
    use RefreshDatabase;

    private string $tempDataRoot;

    protected function setUp(): void
    {
        parent::setUp();
        $this->tempDataRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.'confluence_v211_chart_test_'.uniqid();
        File::ensureDirectoryExists($this->tempDataRoot.DIRECTORY_SEPARATOR.'chart_buffer');
        config()->set('confluence.data_root', $this->tempDataRoot);
    }

    protected function tearDown(): void
    {
        File::deleteDirectory($this->tempDataRoot);
        parent::tearDown();
    }

    private function writeBufferFile(string $filename, array $payload): void
    {
        File::put(
            $this->tempDataRoot.DIRECTORY_SEPARATOR.'chart_buffer'.DIRECTORY_SEPARATOR.$filename,
            json_encode($payload, JSON_PRETTY_PRINT | JSON_THROW_ON_ERROR),
        );
    }

    public function test_chart_snapshot_returns_unavailable_honestly_when_buffer_empty(): void
    {
        $res = $this->getJson('/api/v21/chart/snapshot?symbol=XAUUSD&timeframe=M15&count=300');

        $res->assertOk()
            ->assertJsonPath('ok', true)
            ->assertJsonPath('symbol', 'XAUUSD')
            ->assertJsonPath('timeframe', 'M15')
            ->assertJsonPath('feed_status', 'UNAVAILABLE')
            ->assertJsonPath('connected', false)
            ->assertJsonPath('bars_count', 0)
            ->assertJsonPath('safety_isolation.chart_to_broker_execution', 'prohibited')
            ->assertJsonPath('safety_isolation.forming_candle_strategy_input', 'prohibited');
    }

    public function test_chart_snapshot_and_incremental_updates_merge_and_detect_context_switch(): void
    {
        $bars = [];
        for ($i = 0; $i < 60; $i++) {
            $t = 1798600000 + ($i * 900);
            $bars[] = [
                'time' => $t,
                'raw_broker_time' => $t + 7200,
                'normalized_utc_time' => $t,
                'open' => 3520.0 + ($i * 0.1),
                'high' => 3521.0 + ($i * 0.1),
                'low' => 3519.5 + ($i * 0.1),
                'close' => 3520.5 + ($i * 0.1),
                'tick_volume' => 200 + $i,
                'completed' => $i < 59,
                'forming' => $i === 59,
                'validation_state' => 'verified',
            ];
        }

        $this->writeBufferFile('XAUUSD_M15_snapshot.json', [
            'ok' => true,
            'symbol' => 'XAUUSD',
            'timeframe' => 'M15',
            'source' => 'MT5_READ_ONLY',
            'feed_status' => 'LIVE',
            'feed_status_label' => 'Live market',
            'connected' => true,
            'clock_integrity_verified' => true,
            'strategy_eligible' => true,
            'context_id' => 'ctx_gen_001',
            'sequence' => 10,
            'price_digits' => 2,
            'quote' => ['symbol' => 'XAUUSD', 'bid' => 3526.40, 'ask' => 3526.63, 'spread_points' => 23],
            'quote_consistent_with_bars' => true,
            'forming_bar' => $bars[59],
            'bars_count' => count($bars),
            'bars' => $bars,
            'updated_at_utc' => now()->utc()->toIso8601String(),
        ]);

        $updatedForming = $bars[59];
        $updatedForming['close'] = 3527.15;
        $updatedForming['high'] = 3527.20;

        $this->writeBufferFile('XAUUSD_quote_live.json', [
            'ok' => true,
            'symbol' => 'XAUUSD',
            'source' => 'MT5_READ_ONLY',
            'feed_status' => 'LIVE',
            'feed_status_label' => 'Live market',
            'connected' => true,
            'clock_integrity_verified' => true,
            'strategy_eligible' => true,
            'context_id' => 'ctx_gen_001',
            'sequence' => 12,
            'price_digits' => 2,
            'quote' => ['symbol' => 'XAUUSD', 'bid' => 3527.15, 'ask' => 3527.38, 'spread_points' => 23],
            'timeframes' => [
                'M15' => [
                    'timeframe' => 'M15',
                    'timeframe_seconds' => 900,
                    'forming_bar' => $updatedForming,
                    'previous_completed_bar' => $bars[58],
                    'quote_consistent_with_bars' => true,
                ],
            ],
            'updated_at_utc' => now()->utc()->toIso8601String(),
        ]);

        // Snapshot merges fresher quote/forming bar matching exact context_id
        $snapRes = $this->getJson('/api/v21/chart/snapshot?symbol=XAUUSD&timeframe=M15&count=50');
        $snapRes->assertOk()
            ->assertJsonPath('bars_count', 50)
            ->assertJsonPath('sequence', 12)
            ->assertJsonPath('quote.bid', 3527.15)
            ->assertJsonPath('forming_bar.close', 3527.15)
            ->assertJsonPath('feed_status', 'LIVE');

        // Incremental updates report has_update=true when since_sequence < 12, false when equal
        $updRes = $this->getJson('/api/v21/chart/updates?symbol=XAUUSD&timeframe=M15&since_sequence=10&context_id=ctx_gen_001');
        $updRes->assertOk()
            ->assertJsonPath('has_update', true)
            ->assertJsonPath('context_changed', false)
            ->assertJsonPath('sequence', 12)
            ->assertJsonPath('forming_bar.high', 3527.2);

        $sameRes = $this->getJson('/api/v21/chart/updates?symbol=XAUUSD&timeframe=M15&since_sequence=12&context_id=ctx_gen_001');
        $sameRes->assertOk()->assertJsonPath('has_update', false);

        // Account/server switch detection via context_id mismatch triggers clean reload
        $switchRes = $this->getJson('/api/v21/chart/updates?symbol=XAUUSD&timeframe=M15&since_sequence=12&context_id=old_ctx_000');
        $switchRes->assertOk()
            ->assertJsonPath('context_changed', true)
            ->assertJsonPath('requires_snapshot', true);

        // Bounded history pagination strictly returns bars older than `before`
        $beforeEpoch = $bars[40]['time'];
        $histRes = $this->getJson("/api/v21/chart/history?symbol=XAUUSD&timeframe=M15&before={$beforeEpoch}&limit=25");
        $histRes->assertOk()
            ->assertJsonPath('bars_count', 25)
            ->assertJsonPath('has_more', true);
        foreach ($histRes->json('bars') as $b) {
            $this->assertLessThan($beforeEpoch, $b['time']);
        }
    }

    public function test_chart_endpoints_reject_invalid_symbols_timeframes_and_bounds(): void
    {
        $this->getJson('/api/v21/chart/snapshot?symbol=../../etc/passwd&timeframe=M15')->assertStatus(422);
        $this->getJson('/api/v21/chart/snapshot?symbol=EURUSD&timeframe=M15')->assertStatus(422);
        $this->getJson('/api/v21/chart/snapshot?symbol=XAUUSD&timeframe=M2')->assertStatus(422);
        $this->getJson('/api/v21/chart/snapshot?symbol=XAUUSD&timeframe=M15&count=5000')->assertStatus(422);
        $this->getJson('/api/v21/chart/history?symbol=XAUUSD&timeframe=M15&before=0&limit=250')->assertStatus(422);
        $this->getJson('/api/v21/chart/history?symbol=XAUUSD&timeframe=M15&before=1798600000&limit=9999')->assertStatus(422);
    }
}
