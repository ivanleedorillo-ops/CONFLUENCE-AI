<?php

use App\Models\MarketDataset;
use App\Models\ResearchAgent;
use App\Models\Strategy;
use App\Services\Research\ExperimentService;
use App\Services\Research\MarketDatasetRegistry;
use App\Services\Research\PythonEngineBridge;
use App\Services\Research\ResearchAgentRegistry;
use App\Services\Research\SafePathValidator;
use App\Services\Research\StrategyRegistry;
use Illuminate\Foundation\Inspiring;
use Illuminate\Support\Facades\Artisan;

Artisan::command('inspire', function () {
    $this->comment(Inspiring::quote());
})->purpose('Display an inspiring quote');

Artisan::command('confluence:bootstrap-catalog', function (
    StrategyRegistry $strategyRegistry,
    ResearchAgentRegistry $agentRegistry
) {
    $baselines = [
        [
            'name' => 'buy_and_hold',
            'description' => 'Passive long-only historical benchmark entering on bar 1 open.',
            'parameters' => [],
        ],
        [
            'name' => 'ma_crossover',
            'description' => 'Causal fast/slow SMA crossover research benchmark.',
            'parameters' => ['fast_window' => 10, 'slow_window' => 30, 'allow_short' => true],
        ],
        [
            'name' => 'rsi_signal',
            'description' => 'Causal Wilder RSI mean-reversion benchmark with midpoint exit.',
            'parameters' => ['window' => 14, 'oversold' => 30, 'overbought' => 70, 'exit_mid' => 50, 'allow_short' => true],
        ],
        [
            'name' => 'breakout',
            'description' => 'Causal Donchian channel breakout benchmark using strictly prior highs/lows.',
            'parameters' => ['entry_window' => 20, 'exit_window' => 10, 'allow_short' => true],
        ],
    ];

    foreach ($baselines as $spec) {
        if (! Strategy::query()->where('name', $spec['name'])->exists()) {
            $s = $strategyRegistry->register([
                'name' => $spec['name'],
                'description' => $spec['description'],
                'status' => Strategy::STATUS_ACTIVE,
                'implementation_ref' => 'backtesting.strategies.baselines:'.$spec['name'],
                'parameters' => $spec['parameters'],
            ]);
            $this->info("Registered baseline strategy: {$s->name} v{$s->version} ({$s->uuid})");
        }
    }

    $agents = [
        ['name' => 'market-analyst-local', 'role' => 'market_analyst', 'provider' => 'local_deterministic', 'model' => 'deterministic-stats-v1'],
        ['name' => 'strategy-researcher-local', 'role' => 'strategy_researcher', 'provider' => 'local_deterministic', 'model' => 'rule-spec-v1'],
        ['name' => 'risk-analyst-local', 'role' => 'risk_analyst', 'provider' => 'local_deterministic', 'model' => 'risk-audit-v1'],
        ['name' => 'backtest-reviewer-local', 'role' => 'backtest_reviewer', 'provider' => 'local_deterministic', 'model' => 'anti-overfit-v1'],
        ['name' => 'research-coordinator-local', 'role' => 'research_coordinator', 'provider' => 'local_deterministic', 'model' => 'coordinator-v1'],
    ];

    foreach ($agents as $spec) {
        if (! ResearchAgent::query()->where('name', $spec['name'])->exists()) {
            $a = $agentRegistry->register([
                'name' => $spec['name'],
                'role' => $spec['role'],
                'provider' => $spec['provider'],
                'model' => $spec['model'],
                'status' => ResearchAgent::STATUS_ACTIVE,
                'configuration' => ['fallback_enabled' => true, 'external_calls_disabled' => true],
            ]);
            $this->info("Registered research agent: {$a->name} ({$a->role})");
        }
    }
})->purpose('Idempotently register baseline research strategies and deterministic research agents');

Artisan::command('confluence:import-local-datasets', function (
    MarketDatasetRegistry $registry,
    SafePathValidator $pathValidator
) {
    $processedDir = $pathValidator->dataRoot().DIRECTORY_SEPARATOR.'market_data'.DIRECTORY_SEPARATOR.'processed';
    if (! is_dir($processedDir)) {
        $this->error("Processed market data directory not found: {$processedDir}");

        return 1;
    }

    $metaFiles = glob($processedDir.DIRECTORY_SEPARATOR.'*.meta.json') ?: [];
    $imported = 0;
    $skipped = 0;

    foreach ($metaFiles as $metaFile) {
        $manifest = json_decode((string) file_get_contents($metaFile), true);
        if (! is_array($manifest) || empty($manifest['storage_path']) || empty($manifest['sha256'])) {
            continue;
        }

        if (MarketDataset::query()->where('sha256', $manifest['sha256'])->exists()) {
            $skipped++;
            continue;
        }

        $dataset = $registry->register([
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
        ]);
        $this->info("Registered dataset {$dataset->symbol} {$dataset->timeframe} ({$dataset->bar_count} bars, {$dataset->uuid})");
        $imported++;
    }

    $this->info("Import complete: {$imported} registered, {$skipped} already present.");

    return 0;
})->purpose('Register validated local Parquet datasets from E:\\CONFLUENCE-DATA into MariaDB');

Artisan::command('confluence:run-baseline {symbol=XAUUSD} {timeframe=H1} {strategy=ma_crossover}', function (
    string $symbol,
    string $timeframe,
    string $strategy,
    ExperimentService $experimentService,
    PythonEngineBridge $bridge
) {
    $dataset = MarketDataset::query()
        ->where('symbol', strtoupper($symbol))
        ->where('timeframe', strtoupper($timeframe))
        ->where('status', MarketDataset::STATUS_VALIDATED)
        ->orderByDesc('created_at')
        ->first();

    if (! $dataset) {
        $this->error("No validated dataset found for {$symbol} {$timeframe}.");

        return 1;
    }

    $strat = Strategy::query()
        ->where('name', strtolower($strategy))
        ->orderByDesc('version')
        ->first();

    if (! $strat) {
        $this->error("Strategy [{$strategy}] not registered. Run php artisan confluence:bootstrap-catalog first.");

        return 1;
    }

    $agent = ResearchAgent::query()->where('role', 'research_coordinator')->first();

    $experiment = $experimentService->create($strat, $dataset, [
        'name' => strtoupper($symbol).' '.strtoupper($timeframe).' '.strtoupper($strategy).' Baseline',
        'random_seed' => 42,
        'configuration' => ['initial_equity' => 10000.0, 'fixed_lots' => 0.10],
    ], $agent);

    $run = $bridge->executeExperiment($experiment);
    $this->info("Completed backtest {$run->uuid}: trades={$run->trade_count}, net_profit={$run->net_profit} USD, max_dd={$run->max_drawdown_pct}%");

    return 0;
})->purpose('Create and execute a reproducible baseline backtest experiment');
