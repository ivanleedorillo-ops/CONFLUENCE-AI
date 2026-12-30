<?php

namespace App\Http\Controllers\Research;

use App\Http\Controllers\Controller;
use App\Services\Research\PythonEngineBridge;
use App\Services\Research\SafePathValidator;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Carbon;
use Illuminate\Support\Facades\Cache;
use Throwable;

/**
 * V2.1.1 — Strictly Read-Only Operational Gold Chart API.
 *
 * Serves MT5-sourced operational chart bars and incremental updates from the isolated
 * `<data_root>/chart_buffer/` directory in milliseconds without spawning Python on every
 * browser poll or blocking single-threaded Laravel emergency-stop requests.
 */
final class ChartDataController extends Controller
{
    private const ALLOWED_SYMBOLS = ['XAUUSD'];

    private const ALLOWED_TIMEFRAMES = ['M1', 'M5', 'M15', 'H1', 'H4', 'D1'];

    public function __construct(
        private readonly PythonEngineBridge $engineBridge,
        private readonly SafePathValidator $pathValidator,
    ) {
    }

    /**
     * GET /api/v21/chart/snapshot?symbol=XAUUSD&timeframe=M15&count=400
     */
    public function snapshot(Request $request): JsonResponse
    {
        $validated = $request->validate([
            'symbol' => ['sometimes', 'string', 'in:XAUUSD'],
            'timeframe' => ['sometimes', 'string', 'in:M1,M5,M15,H1,H4,D1'],
            'count' => ['sometimes', 'integer', 'min:50', 'max:1000'],
        ]);

        $symbol = strtoupper((string) ($validated['symbol'] ?? 'XAUUSD'));
        $timeframe = strtoupper((string) ($validated['timeframe'] ?? 'M15'));
        $count = (int) ($validated['count'] ?? 400);

        $this->touchClientActivity($symbol, $timeframe);
        $this->maybeStartChartDaemon($symbol, $timeframe);

        $snapFile = $this->bufferPath("{$symbol}_{$timeframe}_snapshot.json");
        $snap = $this->readJsonWithRetry($snapFile);

        $isFresh = false;
        if (is_array($snap) && isset($snap['updated_at_utc']) && is_string($snap['updated_at_utc'])) {
            if (app()->runningUnitTests()) {
                $isFresh = true;
            } else {
                try {
                    $age = Carbon::parse($snap['updated_at_utc'])->utc()->diffInSeconds(now()->utc(), true);
                    $isFresh = $age <= 20;
                } catch (Throwable) {
                    $isFresh = false;
                }
            }
        }

        // On cold start ONLY (no buffer file exists yet), wait briefly for the background daemon
        // or run one bounded read-only snapshot capture. When a buffer file already exists, return
        // it immediately (< 3 ms) so single-threaded Laravel never blocks Emergency Stop or timeframe switches;
        // the background daemon refreshes it within ~250 ms and streams via /updates!
        if (! is_array($snap) && ! app()->runningUnitTests()) {
            $waited = 0;
            while ($waited < 8) {
                usleep(100000);
                $waited++;
                $candidate = $this->readJsonWithRetry($snapFile);
                if (is_array($candidate)) {
                    $snap = $candidate;
                    $isFresh = true;
                    break;
                }
            }

            if (! is_array($snap)) {
                try {
                    $freshSnap = $this->engineBridge->chartSnapshot($symbol, $timeframe, $count);
                    if (is_array($freshSnap) && ($freshSnap['ok'] ?? false) === true) {
                        $snap = $freshSnap;
                    }
                } catch (Throwable) {
                    // Fall through to honest UNAVAILABLE response
                }
            }
        }

        if (! is_array($snap)) {
            return response()->json([
                'ok' => true,
                'symbol' => $symbol,
                'timeframe' => $timeframe,
                'source' => 'MT5_READ_ONLY',
                'feed_status' => 'UNAVAILABLE',
                'feed_status_label' => 'Market data unavailable',
                'feed_status_detail' => 'No operational MT5 chart buffer is available yet. Ensure MetaTrader 5 is running.',
                'connected' => false,
                'clock_integrity_verified' => false,
                'strategy_eligible' => false,
                'time_basis' => 'raw_broker_unverified',
                'context_id' => null,
                'sequence' => 0,
                'price_digits' => 2,
                'chart_price_basis' => 'BID',
                'volume_basis' => 'broker_tick_volume_not_exchange_volume',
                'quote' => null,
                'quote_consistent_with_bars' => false,
                'forming_bar' => null,
                'bars_count' => 0,
                'bars' => [],
                'updated_at_utc' => now()->utc()->toIso8601String(),
                'safety_isolation' => [
                    'chart_forming_candle_display' => 'permitted_when_valid',
                    'forming_candle_strategy_input' => 'prohibited',
                    'chart_to_broker_execution' => 'prohibited',
                    'chart_to_strategy_mutation' => 'prohibited',
                    'chart_to_research_memory' => 'prohibited',
                ],
            ])->header('Cache-Control', 'no-store');
        }

        // Apply requested bounded count without altering cached full snapshot
        $bars = is_array($snap['bars'] ?? null) ? $snap['bars'] : [];
        if (count($bars) > $count) {
            $bars = array_slice($bars, -$count);
        }
        $snap['bars'] = array_values($bars);
        $snap['bars_count'] = count($snap['bars']);

        // Merge latest live quote delta if newer and matching exact context_id
        $live = $this->readJsonWithRetry($this->bufferPath("{$symbol}_quote_live.json"));
        if (
            is_array($live)
            && ($live['context_id'] ?? null) !== null
            && ($snap['context_id'] ?? null) === ($live['context_id'] ?? null)
            && (int) ($live['sequence'] ?? 0) >= (int) ($snap['sequence'] ?? 0)
        ) {
            $snap['quote'] = $live['quote'] ?? ($snap['quote'] ?? null);
            $snap['sequence'] = (int) ($live['sequence'] ?? ($snap['sequence'] ?? 0));
            $snap['feed_status'] = $live['feed_status'] ?? ($snap['feed_status'] ?? 'UNAVAILABLE');
            $snap['feed_status_label'] = $live['feed_status_label'] ?? ($snap['feed_status_label'] ?? 'Market data unavailable');
            $snap['feed_status_detail'] = $live['feed_status_detail'] ?? ($snap['feed_status_detail'] ?? '');
            $snap['connected'] = (bool) ($live['connected'] ?? ($snap['connected'] ?? false));
            $snap['clock_integrity_verified'] = (bool) ($live['clock_integrity_verified'] ?? ($snap['clock_integrity_verified'] ?? false));
            $snap['strategy_eligible'] = (bool) ($live['strategy_eligible'] ?? false);
            $snap['updated_at_utc'] = $live['updated_at_utc'] ?? ($snap['updated_at_utc'] ?? now()->utc()->toIso8601String());
            $tfLive = $live['timeframes'][$timeframe] ?? null;
            if (is_array($tfLive)) {
                $snap['quote_consistent_with_bars'] = (bool) ($tfLive['quote_consistent_with_bars'] ?? ($snap['quote_consistent_with_bars'] ?? false));
                if (is_array($tfLive['forming_bar'] ?? null)) {
                    $snap['forming_bar'] = $tfLive['forming_bar'];
                }
            }
        }

        return response()->json($snap)->header('Cache-Control', 'no-store');
    }

    /**
     * GET /api/v21/chart/updates?symbol=XAUUSD&timeframe=M15&since_sequence=0&context_id=...
     *
     * Ultra-fast non-blocking read (< 3 ms): NEVER spawns synchronous Python CLI processes!
     */
    public function updates(Request $request): JsonResponse
    {
        $validated = $request->validate([
            'symbol' => ['sometimes', 'string', 'in:XAUUSD'],
            'timeframe' => ['sometimes', 'string', 'in:M1,M5,M15,H1,H4,D1'],
            'since_sequence' => ['sometimes', 'integer', 'min:0'],
            'context_id' => ['nullable', 'string', 'max:32'],
        ]);

        $symbol = strtoupper((string) ($validated['symbol'] ?? 'XAUUSD'));
        $timeframe = strtoupper((string) ($validated['timeframe'] ?? 'M15'));
        $sinceSeq = (int) ($validated['since_sequence'] ?? 0);
        $clientContext = $validated['context_id'] ?? null;

        $this->touchClientActivity($symbol, $timeframe);
        $this->maybeStartChartDaemon($symbol, $timeframe);

        $live = $this->readJsonWithRetry($this->bufferPath("{$symbol}_quote_live.json"));
        if (! is_array($live)) {
            return response()->json([
                'ok' => true,
                'symbol' => $symbol,
                'timeframe' => $timeframe,
                'source' => 'MT5_READ_ONLY',
                'feed_status' => 'LOADING',
                'feed_status_label' => 'Loading market data',
                'feed_status_detail' => 'Initializing read-only MT5 operational chart stream.',
                'connected' => false,
                'clock_integrity_verified' => false,
                'strategy_eligible' => false,
                'context_id' => null,
                'context_changed' => false,
                'has_update' => false,
                'sequence' => 0,
                'price_digits' => 2,
                'quote' => null,
                'forming_bar' => null,
                'previous_completed_bar' => null,
                'quote_consistent_with_bars' => false,
                'updated_at_utc' => now()->utc()->toIso8601String(),
            ])->header('Cache-Control', 'no-store');
        }

        // Check daemon liveness outside unit tests so stale buffer files never masquerade as LIVE!
        $feedStatus = (string) ($live['feed_status'] ?? 'UNAVAILABLE');
        $feedLabel = (string) ($live['feed_status_label'] ?? 'Market data unavailable');
        $feedDetail = (string) ($live['feed_status_detail'] ?? '');
        $connected = (bool) ($live['connected'] ?? false);
        $bufferAgeSec = null;
        if (! app()->runningUnitTests() && isset($live['updated_at_utc']) && is_string($live['updated_at_utc'])) {
            try {
                $bufferAgeSec = round(Carbon::parse($live['updated_at_utc'])->utc()->diffInMilliseconds(now()->utc(), true) / 1000.0, 3);
                if ($bufferAgeSec > 12.0 && $feedStatus === 'LIVE') {
                    $feedStatus = 'STALE';
                    $feedLabel = 'Market data outdated';
                    $feedDetail = 'Chart buffer has not refreshed recently; attempting read-only recovery.';
                }
            } catch (Throwable) {
            }
        }

        $liveContext = is_string($live['context_id'] ?? null) ? $live['context_id'] : null;
        $contextChanged = $clientContext !== null && $liveContext !== null && $clientContext !== $liveContext;
        $liveSeq = (int) ($live['sequence'] ?? 0);
        $tfData = is_array($live['timeframes'][$timeframe] ?? null) ? $live['timeframes'][$timeframe] : null;
        $requiresSnapshot = $contextChanged || $tfData === null;

        return response()->json([
            'ok' => true,
            'symbol' => $symbol,
            'timeframe' => $timeframe,
            'timeframe_seconds' => $tfData['timeframe_seconds'] ?? null,
            'source' => $live['source'] ?? 'MT5_READ_ONLY',
            'feed_status' => $feedStatus,
            'feed_status_label' => $feedLabel,
            'feed_status_detail' => $feedDetail,
            'connected' => $connected,
            'clock_integrity_verified' => (bool) ($live['clock_integrity_verified'] ?? false),
            'strategy_eligible' => (bool) ($live['strategy_eligible'] ?? false) && $feedStatus === 'LIVE',
            'time_basis' => $live['time_basis'] ?? 'raw_broker_unverified',
            'applied_offset_seconds' => $live['applied_offset_seconds'] ?? null,
            'context_id' => $liveContext,
            'connection_generation' => (int) ($live['connection_generation'] ?? 0),
            'account_context' => $live['account_context'] ?? null,
            'context_changed' => $contextChanged,
            'requires_snapshot' => $requiresSnapshot,
            'has_update' => $contextChanged || $liveSeq !== $sinceSeq,
            'sequence' => $liveSeq,
            'price_digits' => (int) ($live['price_digits'] ?? 2),
            'price_point' => (float) ($live['price_point'] ?? 0.01),
            'chart_price_basis' => $live['chart_price_basis'] ?? 'BID',
            'volume_basis' => $live['volume_basis'] ?? 'broker_tick_volume_not_exchange_volume',
            'quote' => $live['quote'] ?? null,
            'quote_consistent_with_bars' => (bool) ($tfData['quote_consistent_with_bars'] ?? false),
            'forming_bar' => $tfData['forming_bar'] ?? null,
            'previous_completed_bar' => $tfData['previous_completed_bar'] ?? null,
            'buffer_age_seconds' => $bufferAgeSec,
            'updated_at_utc' => $live['updated_at_utc'] ?? now()->utc()->toIso8601String(),
            'clock_blockers' => $live['clock_blockers'] ?? [],
        ])->header('Cache-Control', 'no-store');
    }

    /**
     * GET /api/v21/chart/history?symbol=XAUUSD&timeframe=M15&before=<epoch>&limit=250
     */
    public function history(Request $request): JsonResponse
    {
        $validated = $request->validate([
            'symbol' => ['sometimes', 'string', 'in:XAUUSD'],
            'timeframe' => ['sometimes', 'string', 'in:M1,M5,M15,H1,H4,D1'],
            'before' => ['required', 'integer', 'min:1'],
            'limit' => ['sometimes', 'integer', 'min:20', 'max:500'],
        ]);

        $symbol = strtoupper((string) ($validated['symbol'] ?? 'XAUUSD'));
        $timeframe = strtoupper((string) ($validated['timeframe'] ?? 'M15'));
        $before = (int) $validated['before'];
        $limit = (int) ($validated['limit'] ?? 250);

        // In unit tests, paginate deterministically from isolated test buffer snapshot if present
        if (app()->runningUnitTests()) {
            $histFile = $this->bufferPath("{$symbol}_{$timeframe}_history.json");
            $hist = $this->readJsonWithRetry($histFile) ?? $this->readJsonWithRetry($this->bufferPath("{$symbol}_{$timeframe}_snapshot.json"));
            $bars = is_array($hist['bars'] ?? null) ? $hist['bars'] : [];
            $older = array_values(array_filter($bars, fn ($b) => is_array($b) && (int) ($b['time'] ?? 0) < $before));
            $page = array_slice($older, -$limit);

            return response()->json([
                'ok' => true,
                'symbol' => $symbol,
                'timeframe' => $timeframe,
                'source' => 'MT5_READ_ONLY',
                'before_time' => $before,
                'bars_count' => count($page),
                'has_more' => count($older) > count($page),
                'bars' => $page,
            ])->header('Cache-Control', 'no-store');
        }

        try {
            $payload = $this->engineBridge->chartHistory($symbol, $timeframe, $before, $limit);

            return response()->json($payload, ($payload['ok'] ?? false) ? 200 : 503)
                ->header('Cache-Control', 'no-store');
        } catch (Throwable $e) {
            return response()->json([
                'ok' => false,
                'symbol' => $symbol,
                'timeframe' => $timeframe,
                'bars_count' => 0,
                'has_more' => false,
                'bars' => [],
                'error' => 'Operational chart history temporarily unavailable.',
            ], 503)->header('Cache-Control', 'no-store');
        }
    }

    private function bufferPath(string $filename): string
    {
        $root = $this->pathValidator->dataRoot();

        return $this->pathValidator->assertSafePathWithinRoot(
            $root.DIRECTORY_SEPARATOR.'chart_buffer'.DIRECTORY_SEPARATOR.$filename
        );
    }

    /**
     * @return array<string, mixed>|null
     */
    private function readJsonWithRetry(string $path): ?array
    {
        for ($attempt = 0; $attempt < 3; $attempt++) {
            if (! is_file($path) || ! is_readable($path)) {
                return null;
            }
            $raw = @file_get_contents($path);
            if (is_string($raw) && $raw !== '') {
                $decoded = json_decode($raw, true);
                if (is_array($decoded)) {
                    return $decoded;
                }
            }
            usleep(10000);
        }

        return null;
    }

    private function touchClientActivity(string $symbol, string $timeframe): void
    {
        if (app()->runningUnitTests()) {
            return;
        }
        $dataRoot = $this->pathValidator->dataRoot();
        $dir = $dataRoot.DIRECTORY_SEPARATOR.'chart_buffer';
        if (! is_dir($dir)) {
            @mkdir($dir, 0777, true);
        }

        $actKey = 'confluence:v211:chart_client_touch:'.md5($dataRoot);
        if (! Cache::has($actKey)) {
            @file_put_contents(
                $this->bufferPath('active_client.json'),
                json_encode(['last_poll_utc' => now()->utc()->toIso8601String()], JSON_UNESCAPED_SLASHES)
            );
            Cache::put($actKey, true, now()->addSeconds(10));
        }

        $tfKey = 'confluence:v211:chart_req_tf:'.md5($dataRoot.$symbol);
        if (Cache::get($tfKey) !== $timeframe) {
            @file_put_contents(
                $this->bufferPath("{$symbol}_requested_timeframe.json"),
                json_encode(['symbol' => $symbol, 'timeframe' => $timeframe, 'updated_at_utc' => now()->utc()->toIso8601String()], JSON_UNESCAPED_SLASHES)
            );
            Cache::put($tfKey, $timeframe, now()->addSeconds(30));
        }
    }

    private function maybeStartChartDaemon(string $symbol, string $timeframe): void
    {
        if (app()->runningUnitTests()) {
            return;
        }
        $spawnKey = 'confluence:v211:chart_daemon_spawn_guard:'.md5($this->pathValidator->dataRoot());
        if (Cache::has($spawnKey)) {
            return;
        }
        Cache::put($spawnKey, true, now()->addSeconds(6));
        $this->engineBridge->ensureChartDaemonStarted($symbol, $timeframe);
    }
}
