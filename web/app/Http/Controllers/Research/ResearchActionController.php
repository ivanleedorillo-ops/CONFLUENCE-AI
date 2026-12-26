<?php

namespace App\Http\Controllers\Research;

use App\Http\Controllers\Controller;
use App\Models\BacktestRun;
use App\Models\Experiment;
use App\Models\MarketDataset;
use App\Models\Strategy;
use App\Services\Research\ExperimentService;
use App\Services\Research\PythonEngineBridge;
use App\Services\Research\SafePathValidator;
use App\Services\Research\StrategyRegistry;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\RedirectResponse;
use Illuminate\Http\Request;
use Throwable;

class ResearchActionController extends Controller
{
    public function __construct(
        private readonly PythonEngineBridge $engineBridge,
        private readonly StrategyRegistry $strategyRegistry,
        private readonly ExperimentService $experimentService,
        private readonly SafePathValidator $pathValidator,
    ) {
    }

    public function syncDatasets(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'symbols' => ['sometimes', 'array', 'min:1'],
            'symbols.*' => ['string', 'in:XAUUSD,EURUSD'],
            'timeframes' => ['sometimes', 'array', 'min:1'],
            'timeframes.*' => ['string', 'in:M15,H1,H4'],
            'days' => ['sometimes', 'integer', 'min:7', 'max:365'],
        ]);

        try {
            $summary = $this->engineBridge->syncMt5Datasets(
                symbols: $validated['symbols'] ?? ['XAUUSD', 'EURUSD'],
                timeframes: $validated['timeframes'] ?? ['M15', 'H1', 'H4'],
                days: (int) ($validated['days'] ?? 90),
            );

            $count = count($summary['registered']);
            $errCount = count($summary['errors']);

            return back()->with('flash', [
                'type' => $errCount === 0 ? 'success' : 'warning',
                'message' => "Read-only MT5 sync finished: {$count} dataset(s) registered, {$errCount} error(s).",
            ]);
        } catch (Throwable $e) {
            return back()->with('flash', [
                'type' => 'error',
                'message' => 'MT5 read-only sync failed: '.$e->getMessage(),
            ]);
        }
    }

    public function discoverMt5Coverage(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'symbols' => ['sometimes', 'array', 'min:1'],
            'symbols.*' => ['string', 'in:XAUUSD,EURUSD'],
            'timeframes' => ['sometimes', 'array', 'min:1'],
            'timeframes.*' => ['string', 'in:M15,H1,H4'],
            'years' => ['sometimes', 'integer', 'min:1', 'max:5'],
        ]);

        try {
            $res = $this->engineBridge->discoverMt5Coverage(
                symbols: $validated['symbols'] ?? ['XAUUSD', 'EURUSD'],
                timeframes: $validated['timeframes'] ?? ['M15', 'H1', 'H4'],
                years: (int) ($validated['years'] ?? 5),
            );
            $server = $res['broker_account']['server'] ?? 'MT5';
            $maxbars = $res['terminal']['maxbars'] ?? 'unknown';

            return back()->with('flash', [
                'type' => ($res['ok'] ?? false) ? 'success' : 'warning',
                'message' => "Read-only MT5 coverage discovery completed on {$server} (terminal maxbars={$maxbars}).",
            ]);
        } catch (Throwable $e) {
            return back()->with('flash', [
                'type' => 'error',
                'message' => 'MT5 read-only coverage discovery failed: '.$e->getMessage(),
            ]);
        }
    }

    public function acquireHistoricalDatasets(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'symbols' => ['sometimes', 'array', 'min:1'],
            'symbols.*' => ['string', 'in:XAUUSD,EURUSD'],
            'timeframes' => ['sometimes', 'array', 'min:1'],
            'timeframes.*' => ['string', 'in:M15,H1,H4'],
            'years' => ['sometimes', 'integer', 'min:1', 'max:5'],
            'resume_job_id' => ['nullable', 'string', 'max:64'],
        ]);

        try {
            $summary = $this->engineBridge->acquireHistoricalDatasets(
                symbols: $validated['symbols'] ?? ['XAUUSD', 'EURUSD'],
                timeframes: $validated['timeframes'] ?? ['M15', 'H1', 'H4'],
                years: (int) ($validated['years'] ?? 5),
                resumeJobId: $validated['resume_job_id'] ?? null,
            );
            $regCount = count($summary['registered']);
            $qCount = count($summary['quarantined']);
            $errCount = count($summary['errors']);

            return back()->with('flash', [
                'type' => $errCount === 0 && $qCount === 0 ? 'success' : 'warning',
                'message' => "Read-only MT5 acquisition [{$summary['job_id']}] ({$summary['status']}): {$regCount} registered, {$qCount} quarantined, {$errCount} error(s). No research experiments were launched.",
            ]);
        } catch (Throwable $e) {
            return back()->with('flash', [
                'type' => 'error',
                'message' => 'Historical acquisition failed: '.$e->getMessage(),
            ]);
        }
    }

    public function controlAcquisition(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'job_id' => ['required', 'string', 'max:64'],
            'action' => ['required', 'string', 'in:pause,cancel,resume'],
        ]);

        try {
            $res = $this->engineBridge->acquisitionControl($validated['job_id'], $validated['action']);

            return back()->with('flash', [
                'type' => ($res['ok'] ?? false) ? 'success' : 'warning',
                'message' => "Acquisition [{$validated['job_id']}] action [{$validated['action']}] applied (status: ".($res['checkpoint']['status'] ?? 'updated').').',
            ]);
        } catch (Throwable $e) {
            return back()->with('flash', [
                'type' => 'error',
                'message' => 'Acquisition control failed: '.$e->getMessage(),
            ]);
        }
    }

    public function verifyDataset(MarketDataset $marketDataset): RedirectResponse
    {
        try {
            $res = $this->engineBridge->verifyDatasetIntegrity($marketDataset);
            $ok = (bool) ($res['ok'] ?? false);

            return back()->with('flash', [
                'type' => $ok ? 'success' : 'error',
                'message' => $ok
                    ? "Dataset {$marketDataset->symbol} {$marketDataset->timeframe} verified: SHA-256 matches and OHLCV integrity passed ({$res['bar_count']} bars)."
                    : "Dataset {$marketDataset->symbol} {$marketDataset->timeframe} verification FAILED: ".implode('; ', (array) ($res['fatal_errors'] ?? [$res['error'] ?? 'checksum or integrity mismatch'])),
            ]);
        } catch (Throwable $e) {
            return back()->with('flash', [
                'type' => 'error',
                'message' => 'Dataset verification error: '.$e->getMessage(),
            ]);
        }
    }

    public function showDatasetQualityReport(MarketDataset $marketDataset): JsonResponse
    {
        $meta = is_array($marketDataset->metadata) ? $marketDataset->metadata : [];
        $reportPath = isset($meta['quality_report_path']) ? (string) $meta['quality_report_path'] : null;
        $quality = null;

        if ($reportPath !== null && $reportPath !== '') {
            try {
                $safe = $this->pathValidator->assertExistingFileWithinRoot($reportPath);
                $decoded = json_decode((string) file_get_contents($safe), true);
                if (is_array($decoded)) {
                    // STRICT SECTION 16/18 REDACTION: NEVER expose protected-period distribution stats or charts via UI API!
                    if (isset($decoded['spread_integrity']) && is_array($decoded['spread_integrity'])) {
                        unset($decoded['spread_integrity']['recorded_distribution_admin_only']);
                        $decoded['spread_integrity']['protected_distribution_redacted'] = true;
                    }
                    if (isset($decoded['yearly_summaries']) && is_array($decoded['yearly_summaries'])) {
                        $decoded['yearly_summaries'] = array_map(function ($yr) {
                            if (is_array($yr) && ! empty($yr['overlaps_protected_partition'])) {
                                unset($yr['median_spread_points'], $yr['max_spread_points']);
                                $yr['distribution_stats_redacted'] = true;
                            }

                            return $yr;
                        }, $decoded['yearly_summaries']);
                    }
                    $quality = $decoded;
                }
            } catch (Throwable) {
                $quality = null;
            }
        }

        return response()->json([
            'uuid' => $marketDataset->uuid,
            'symbol' => $marketDataset->symbol,
            'timeframe' => $marketDataset->timeframe,
            'status' => $marketDataset->status,
            'bar_count' => $marketDataset->bar_count,
            'period_start' => $marketDataset->period_start?->toIso8601String(),
            'period_end' => $marketDataset->period_end?->toIso8601String(),
            'sha256' => $marketDataset->sha256,
            'dataset_version' => $meta['dataset_version'] ?? 1,
            'dataset_role' => $meta['dataset_role'] ?? 'existing_regression_baseline',
            'exposure_status' => $meta['exposure_status'] ?? null,
            'research_eligibility' => $meta['research_eligibility'] ?? null,
            'validation' => $meta['validation'] ?? null,
            'quality_report' => $quality,
            'protected_period_stats_redacted' => true,
            'protected_charts_available' => false,
        ]);
    }

    public function storeStrategy(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'name' => ['required', 'string', 'in:buy_and_hold,ma_crossover,rsi_signal,breakout'],
            'description' => ['nullable', 'string', 'max:500'],
            'parameters' => ['nullable', 'array'],
        ]);

        try {
            $strategy = $this->strategyRegistry->register([
                'name' => $validated['name'],
                'description' => $validated['description'] ?? 'Registered baseline research strategy',
                'status' => Strategy::STATUS_ACTIVE,
                'implementation_ref' => 'backtesting.strategies.baselines:'.$validated['name'],
                'parameters' => $validated['parameters'] ?? [],
            ]);

            return back()->with('flash', [
                'type' => 'success',
                'message' => "Registered strategy {$strategy->name} v{$strategy->version}.",
            ]);
        } catch (Throwable $e) {
            return back()->with('flash', [
                'type' => 'error',
                'message' => 'Strategy registration failed: '.$e->getMessage(),
            ]);
        }
    }

    public function storeAndRunExperiment(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'name' => ['required', 'string', 'max:150'],
            'strategy_uuid' => ['required', 'uuid'],
            'dataset_uuid' => ['required', 'uuid'],
            'initial_equity' => ['sometimes', 'numeric', 'min:100', 'max:10000000'],
            'fixed_lots' => ['sometimes', 'numeric', 'min:0.01', 'max:10'],
            'random_seed' => ['sometimes', 'integer', 'min:0', 'max:2147483647'],
            'run_immediately' => ['sometimes', 'boolean'],
        ]);

        $strategy = Strategy::query()->where('uuid', $validated['strategy_uuid'])->firstOrFail();
        $dataset = MarketDataset::query()->where('uuid', $validated['dataset_uuid'])->firstOrFail();

        try {
            $experiment = $this->experimentService->create($strategy, $dataset, [
                'name' => $validated['name'],
                'random_seed' => (int) ($validated['random_seed'] ?? 42),
                'configuration' => [
                    'initial_equity' => (float) ($validated['initial_equity'] ?? 10000.0),
                    'fixed_lots' => (float) ($validated['fixed_lots'] ?? 0.10),
                ],
            ]);

            if ($validated['run_immediately'] ?? true) {
                $run = $this->engineBridge->executeExperiment($experiment);

                return back()->with('flash', [
                    'type' => 'success',
                    'message' => "Backtest completed ({$run->trade_count} trades, net profit {$run->net_profit} USD).",
                ]);
            }

            return back()->with('flash', [
                'type' => 'success',
                'message' => "Experiment [{$experiment->name}] queued as pending.",
            ]);
        } catch (Throwable $e) {
            return back()->with('flash', [
                'type' => 'error',
                'message' => 'Experiment execution failed: '.$e->getMessage(),
            ]);
        }
    }

    public function runExperiment(Experiment $experiment): RedirectResponse
    {
        try {
            $run = $this->engineBridge->executeExperiment($experiment);

            return back()->with('flash', [
                'type' => 'success',
                'message' => "Experiment [{$experiment->name}] completed: {$run->trade_count} trades, net profit {$run->net_profit} USD.",
            ]);
        } catch (Throwable $e) {
            return back()->with('flash', [
                'type' => 'error',
                'message' => 'Backtest run failed: '.$e->getMessage(),
            ]);
        }
    }

    public function cancelExperiment(Experiment $experiment): RedirectResponse
    {
        try {
            $this->experimentService->cancel($experiment, 'Cancelled from research control center');

            return back()->with('flash', [
                'type' => 'warning',
                'message' => "Experiment [{$experiment->name}] cancelled.",
            ]);
        } catch (Throwable $e) {
            return back()->with('flash', [
                'type' => 'error',
                'message' => 'Unable to cancel experiment: '.$e->getMessage(),
            ]);
        }
    }

    public function showBacktestRun(BacktestRun $backtestRun): JsonResponse
    {
        $backtestRun->load(['experiment.strategy', 'experiment.marketDataset']);

        $trades = [];
        if ($backtestRun->trades_path) {
            try {
                $safe = $this->pathValidator->assertExistingFileWithinRoot($backtestRun->trades_path);
                $decoded = json_decode((string) file_get_contents($safe), true);
                if (is_array($decoded)) {
                    $trades = array_slice($decoded, 0, 500);
                }
            } catch (Throwable) {
                $trades = [];
            }
        }

        $equityCurve = [];
        $equityPathCandidate = null;
        if ($backtestRun->report_path) {
            try {
                $safeReport = $this->pathValidator->assertExistingFileWithinRoot($backtestRun->report_path);
                $reportDecoded = json_decode((string) file_get_contents($safeReport), true);
                if (is_array($reportDecoded) && ! empty($reportDecoded['artifacts']['equity_curve_path'])) {
                    $equityPathCandidate = (string) $reportDecoded['artifacts']['equity_curve_path'];
                } else {
                    $equityPathCandidate = dirname($safeReport).DIRECTORY_SEPARATOR.'equity_curve.json';
                }
            } catch (Throwable) {
                $equityPathCandidate = null;
            }
        }

        if ($equityPathCandidate !== null) {
            try {
                $safeEq = $this->pathValidator->assertExistingFileWithinRoot($equityPathCandidate);
                $decodedEq = json_decode((string) file_get_contents($safeEq), true);
                if (is_array($decodedEq)) {
                    $equityCurve = $this->downsampleEquityCurve($decodedEq, 400);
                }
            } catch (Throwable) {
                $equityCurve = [];
            }
        }

        return response()->json([
            'uuid' => $backtestRun->uuid,
            'status' => $backtestRun->status,
            'engine_version' => $backtestRun->engine_version,
            'experiment_name' => $backtestRun->experiment?->name,
            'strategy_name' => $backtestRun->experiment?->strategy?->name,
            'strategy_version' => $backtestRun->experiment?->strategy?->version,
            'symbol' => $backtestRun->experiment?->marketDataset?->symbol,
            'timeframe' => $backtestRun->experiment?->marketDataset?->timeframe,
            'initial_equity' => $backtestRun->initial_equity,
            'final_equity' => $backtestRun->final_equity,
            'net_profit' => $backtestRun->net_profit,
            'max_drawdown_pct' => $backtestRun->max_drawdown_pct,
            'win_rate_pct' => $backtestRun->win_rate_pct,
            'profit_factor' => $backtestRun->profit_factor,
            'trade_count' => $backtestRun->trade_count,
            'cost_assumptions' => $backtestRun->cost_assumptions,
            'metrics' => $backtestRun->metrics,
            'error_message' => $backtestRun->error_message,
            'trades_preview' => array_slice($trades, 0, 50),
            'trades' => $trades,
            'equity_curve' => $equityCurve,
        ]);
    }

    /**
     * Downsample long equity curves while preserving first, last, peak equity, and deepest drawdown points.
     *
     * @param  list<array<string, mixed>>  $points
     * @return list<array<string, mixed>>
     */
    private function downsampleEquityCurve(array $points, int $maxPoints): array
    {
        $total = count($points);
        if ($total <= $maxPoints) {
            return $points;
        }

        $keepIndices = [0 => true, $total - 1 => true];
        $peakIdx = 0;
        $maxEq = -INF;
        $ddIdx = 0;
        $maxDd = -INF;

        foreach ($points as $idx => $pt) {
            $eq = (float) ($pt['equity'] ?? 0);
            $dd = (float) ($pt['drawdown_pct'] ?? 0);
            if ($eq > $maxEq) {
                $maxEq = $eq;
                $peakIdx = $idx;
            }
            if ($dd > $maxDd) {
                $maxDd = $dd;
                $ddIdx = $idx;
            }
        }
        $keepIndices[$peakIdx] = true;
        $keepIndices[$ddIdx] = true;

        $step = ($total - 1) / ($maxPoints - 1);
        for ($i = 0; $i < $maxPoints; $i++) {
            $keepIndices[(int) round($i * $step)] = true;
        }

        ksort($keepIndices);
        $sampled = [];
        foreach (array_keys($keepIndices) as $idx) {
            $sampled[] = $points[$idx];
        }

        return $sampled;
    }
}
