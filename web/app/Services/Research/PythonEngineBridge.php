<?php

namespace App\Services\Research;

use App\Models\BacktestRun;
use App\Models\Experiment;
use App\Models\MarketDataset;
use Illuminate\Support\Facades\Process;
use RuntimeException;
use Throwable;

class PythonEngineBridge
{
    public function __construct(
        private readonly MarketDatasetRegistry $datasetRegistry,
        private readonly ExperimentService $experimentService,
        private readonly BacktestResultService $backtestService,
    ) {
    }

    public function pythonBinary(): string
    {
        return (string) config('confluence.python_bin');
    }

    public function repoRoot(): string
    {
        return (string) config('confluence.repo_root');
    }

    public function isPythonAvailable(): bool
    {
        $bin = $this->pythonBinary();

        return $bin !== '' && is_file($bin);
    }

    /**
     * Execute read-only diagnostics on the Python engine, E: drive, and MT5 terminal.
     *
     * @return array<string, mixed>
     */
    public function diagnostics(): array
    {
        return $this->invokeCli(['diagnostics'], timeoutSeconds: 30);
    }

    /**
     * Trigger read-only MT5 historical sync and register every synced dataset in MariaDB.
     *
     * @param  list<string>  $symbols
     * @param  list<string>  $timeframes
     * @return array{registered: list<MarketDataset>, skipped: list<string>, errors: list<array<string, mixed>>}
     */
    public function syncMt5Datasets(
        array $symbols = ['XAUUSD', 'EURUSD'],
        array $timeframes = ['M15', 'H1', 'H4'],
        int $days = 90,
        ?string $correlationId = null
    ): array {
        $args = array_merge(
            ['sync-mt5', '--days', (string) max(1, min($days, 3650)), '--symbols'],
            array_values($symbols),
            ['--timeframes'],
            array_values($timeframes)
        );

        $payload = $this->invokeCli($args, timeoutSeconds: 180);

        $registered = [];
        $skipped = [];
        foreach (($payload['synced'] ?? []) as $manifest) {
            $sha = (string) ($manifest['sha256'] ?? '');
            if ($sha !== '' && MarketDataset::query()->where('sha256', $sha)->exists()) {
                $skipped[] = $sha;
                continue;
            }

            $dataset = $this->datasetRegistry->register([
                'symbol' => $manifest['symbol'],
                'timeframe' => $manifest['timeframe'],
                'source' => $manifest['source'] ?? 'mt5',
                'source_server' => 'MT5-ReadOnly',
                'status' => ($manifest['validation']['is_valid'] ?? false)
                    ? MarketDataset::STATUS_VALIDATED
                    : MarketDataset::STATUS_REGISTERED,
                'period_start' => $manifest['period_start'],
                'period_end' => $manifest['period_end'],
                'bar_count' => $manifest['bar_count'],
                'storage_path' => $manifest['storage_path'],
                'sha256' => $manifest['sha256'],
                'metadata' => [
                    'raw_path' => $manifest['raw_path'] ?? null,
                    'raw_sha256' => $manifest['raw_sha256'] ?? null,
                    'validation' => $manifest['validation'] ?? null,
                    'symbol_spec' => $manifest['provenance']['symbol_spec'] ?? null,
                ],
            ], $correlationId);

            $registered[] = $dataset;
        }

        return [
            'registered' => $registered,
            'skipped' => $skipped,
            'errors' => $payload['errors'] ?? [],
        ];
    }

    /**
     * Execute a pending Experiment using the deterministic Python backtesting engine.
     *
     * @param  array<string, mixed>  $options
     */
    public function executeExperiment(
        Experiment $experiment,
        array $options = [],
        ?string $correlationId = null
    ): BacktestRun {
        $experiment->loadMissing(['strategy', 'marketDataset', 'researchAgent']);

        $strategy = $experiment->strategy;
        $dataset = $experiment->marketDataset;

        $strategyKey = (string) ($options['strategy_key'] ?? $strategy->name);
        $params = $strategy->parameters ?? [];
        $paramsJson = $params === [] ? '{}' : json_encode($params, JSON_THROW_ON_ERROR);
        $paramsB64 = base64_encode($paramsJson);

        $initialEquity = (float) ($options['initial_equity'] ?? $experiment->configuration['initial_equity'] ?? 10000.0);
        $fixedLots = (float) ($options['fixed_lots'] ?? $experiment->configuration['fixed_lots'] ?? 0.10);
        $seed = (int) ($experiment->random_seed ?? 42);

        $runningExp = $this->experimentService->start($experiment, $correlationId);
        $run = $this->backtestService->startRun(
            $runningExp,
            engineVersion: '0.1.0',
            costAssumptions: [
                'spread_mode' => 'bar_spread',
                'initial_equity' => $initialEquity,
                'fixed_lots' => $fixedLots,
            ],
            correlationId: $correlationId
        );

        try {
            $args = [
                'run-backtest',
                '--dataset-path', $dataset->storage_path,
                '--symbol', $dataset->symbol,
                '--timeframe', $dataset->timeframe,
                '--strategy', $strategyKey,
                '--params-b64', $paramsB64,
                '--initial-equity', (string) $initialEquity,
                '--fixed-lots', (string) $fixedLots,
                '--seed', (string) $seed,
                '--run-id', $run->uuid,
                '--with-validation',
                '--save-artifacts',
            ];

            $payload = $this->invokeCli($args, timeoutSeconds: 180);

            if (! ($payload['ok'] ?? false)) {
                throw new RuntimeException((string) ($payload['error'] ?? 'Python backtest engine returned failure.'));
            }

            $summary = $payload['summary'] ?? [];
            $metrics = $summary['metrics'] ?? [];
            $artifacts = $payload['artifacts'] ?? [];

            $completedRun = $this->backtestService->recordCompletion($run, [
                'initial_equity' => $metrics['initial_equity'] ?? $initialEquity,
                'final_equity' => $metrics['final_equity'] ?? $initialEquity,
                'net_profit' => $metrics['net_profit'] ?? 0.0,
                'trade_count' => $metrics['trade_count'] ?? 0,
                'max_drawdown_pct' => $metrics['max_drawdown_pct'] ?? null,
                'win_rate_pct' => $metrics['win_rate_pct'] ?? null,
                'profit_factor' => $metrics['profit_factor'] ?? null,
                'cost_assumptions' => $summary['cost_assumptions'] ?? $run->cost_assumptions,
                'metrics' => [
                    'summary' => $metrics,
                    'risk_halted' => $summary['risk_halted'] ?? false,
                    'execution_model' => $summary['execution_model'] ?? 'next_bar_open',
                    'validation' => $payload['validation'] ?? null,
                    'disclaimer' => $summary['disclaimer'] ?? null,
                ],
                'trades_path' => $artifacts['trades_path'] ?? null,
                'report_path' => $artifacts['report_path'] ?? null,
            ], $correlationId);

            $this->experimentService->complete(
                $runningExp,
                resultsPath: $artifacts['report_path'] ?? null,
                correlationId: $correlationId
            );

            return $completedRun;
        } catch (Throwable $e) {
            $this->backtestService->recordFailure($run, $e->getMessage(), [], $correlationId);
            $this->experimentService->fail($runningExp, $e->getMessage(), $correlationId);
            throw $e;
        }
    }

    /**
     * Invoke the Python research CLI using an explicit argument array (no shell interpolation).
     *
     * @param  list<string>  $subcommandArgs
     * @return array<string, mixed>
     */
    private function invokeCli(array $subcommandArgs, int $timeoutSeconds = 120): array
    {
        $command = array_merge(
            [
                $this->pythonBinary(),
                '-m',
                'engine.cli',
                '--data-root',
                (string) config('confluence.data_root'),
            ],
            $subcommandArgs
        );

        $result = Process::path($this->repoRoot())
            ->timeout($timeoutSeconds)
            ->run($command);

        $stdout = trim($result->output());
        $stderr = trim($result->errorOutput());

        if ($stdout === '') {
            throw new RuntimeException(
                "Python research engine produced no output (exit={$result->exitCode()}): {$stderr}"
            );
        }

        $decoded = json_decode($stdout, true);
        if (! is_array($decoded)) {
            throw new RuntimeException(
                "Python research engine returned invalid JSON (exit={$result->exitCode()}): ".substr($stdout, 0, 300)
            );
        }

        if ($result->failed() && ! array_key_exists('ok', $decoded)) {
            throw new RuntimeException(
                "Python research engine failed (exit={$result->exitCode()}): {$stderr}"
            );
        }

        return $decoded;
    }
}
