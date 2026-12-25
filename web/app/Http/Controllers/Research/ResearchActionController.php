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

        $tradesPreview = [];
        if ($backtestRun->trades_path) {
            try {
                $safe = $this->pathValidator->assertExistingFileWithinRoot($backtestRun->trades_path);
                $decoded = json_decode((string) file_get_contents($safe), true);
                if (is_array($decoded)) {
                    $tradesPreview = array_slice($decoded, 0, 50);
                }
            } catch (Throwable) {
                $tradesPreview = [];
            }
        }

        return response()->json([
            'uuid' => $backtestRun->uuid,
            'status' => $backtestRun->status,
            'engine_version' => $backtestRun->engine_version,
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
            'trades_preview' => $tradesPreview,
        ]);
    }
}
