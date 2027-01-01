<?php

namespace App\Services\Research;

use App\Models\AuditEvent;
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
        private readonly SafePathValidator $pathValidator,
        private readonly AuditEventService $audit,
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
        $bin = trim($this->pythonBinary());
        if ($bin === '') {
            return false;
        }

        if (is_file($bin)) {
            return true;
        }

        // Allow bare executable name (e.g. 'python3') if resolvable on PATH
        if (! str_contains($bin, '/') && ! str_contains($bin, '\\')) {
            $pathEnv = getenv('PATH') ?: '';
            foreach (explode(PATH_SEPARATOR, $pathEnv) as $dir) {
                if ($dir !== '' && is_file(rtrim($dir, '/\\').DIRECTORY_SEPARATOR.$bin)) {
                    return true;
                }
            }
        }

        return false;
    }

    /**
     * V1.6 Adaptive Research overview (strictly read-only; never forwards NVIDIA API key).
     *
     * @return array<string, mixed>
     */
    public function adaptiveOverview(): array
    {
        return $this->invokeCli(['adaptive-overview'], timeoutSeconds: 45, forwardNimEnv: false);
    }

    /**
     * V1.8 MT5 Trading Laboratory status snapshot (strictly read-only; never forwards NVIDIA API key).
     *
     * @return array<string, mixed>
     */
    public function v18Status(?string $bridgeRoot = null, bool $probeMt5Readonly = false): array
    {
        $args = ['v18-status'];
        if ($bridgeRoot !== null && trim($bridgeRoot) !== '') {
            $args[] = '--bridge-root';
            $args[] = trim($bridgeRoot);
        }
        if ($probeMt5Readonly) {
            $args[] = '--probe-mt5-readonly';
        }

        return $this->invokeCli($args, timeoutSeconds: 45, forwardNimEnv: false);
    }

    /**
     * V1.8 Dual-Engine lifecycle control (startup_reconcile|shutdown|emergency_stop; never submits broker orders).
     *
     * @return array<string, mixed>
     */
    public function v18DualEngineControl(string $action, string $reason = 'operator_command'): array
    {
        return $this->invokeCli(
            ['v18-dual-engine-control', '--action', $action, '--reason', $reason],
            timeoutSeconds: 30,
            forwardNimEnv: false,
        );
    }

    /**
     * Validate whether a pending Step-1 hybrid confirmation token is valid, unexpired, unconsumed,
     * and bound to the exact requested model BEFORE forwarding NVIDIA_NIM_API_KEY to the control CLI.
     * Fails CLOSED on any missing/expired/mismatched token or emergency stop.
     */
    public function hasValidPendingHybridToken(?string $confirmToken, ?string $model): bool
    {
        $tok = is_string($confirmToken) ? trim($confirmToken) : '';
        $mod = is_string($model) ? trim($model) : '';
        if ($tok === '' || $mod === '') {
            return false;
        }

        $root = $this->pathValidator->dataRoot();
        $ledgerFile = $root.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'shared_budget_ledger.json';
        if (is_file($ledgerFile)) {
            $ledgerDoc = json_decode((string) @file_get_contents($ledgerFile), true);
            if (! is_array($ledgerDoc) || (bool) ($ledgerDoc['emergency_stop'] ?? false)) {
                return false;
            }
        }

        $authFile = $root.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'hybrid_auth_confirmations.json';
        if (! is_file($authFile) || ! is_readable($authFile)) {
            return false;
        }
        $decoded = json_decode((string) file_get_contents($authFile), true);
        if (! is_array($decoded)) {
            return false;
        }
        $records = is_array($decoded['records'] ?? null) ? $decoded['records'] : $decoded;

        $nowUtc = now()->utc();
        foreach ($records as $rec) {
            if (! is_array($rec) || ($rec['confirm_token'] ?? null) !== $tok) {
                continue;
            }
            if (($rec['status'] ?? '') !== 'pending') {
                return false;
            }
            if (($rec['provider'] ?? '') !== 'nvidia_nim' || ($rec['model'] ?? '') !== $mod) {
                return false;
            }
            $expRaw = (string) ($rec['expires_at_utc'] ?? '');
            if ($expRaw === '') {
                return false;
            }
            try {
                if ($nowUtc->greaterThanOrEqualTo(\Illuminate\Support\Carbon::parse($expRaw)->utc())) {
                    return false;
                }
            } catch (Throwable) {
                return false;
            }

            return true;
        }

        return false;
    }

    /**
     * V2.1/V2.2 Allow-listed local operational control (Power AI, Data Gathering, AI Research, Auto Trading status, Account).
     * Strictly non-executing; forwards NVIDIA credentials ONLY when starting a Step-2 confirmed hybrid session
     * backed by a valid, unexpired, unconsumed Step-1 confirmation token.
     *
     * @param  array<string, mixed>  $options
     * @return array<string, mixed>
     */
    public function v21Control(string $control, string $action, array $options = []): array
    {
        $args = ['v21-control', '--control', $control, '--action', $action];

        if (! empty($options['spawn_workers'])) {
            $args[] = '--spawn-workers';
        }
        if (isset($options['objective']) && trim((string) $options['objective']) !== '') {
            $normalizedObjective = str_replace(["\r\n", "\r"], "\n", trim((string) $options['objective']));
            $args[] = '--objective-b64';
            $args[] = base64_encode($normalizedObjective);
        }
        if (isset($options['preset']) && trim((string) $options['preset']) !== '') {
            $args[] = '--preset';
            $args[] = trim((string) $options['preset']);
        }
        if (isset($options['custom_minutes']) && is_numeric($options['custom_minutes'])) {
            $args[] = '--custom-minutes';
            $args[] = (string) ((int) $options['custom_minutes']);
        }
        if (isset($options['provider']) && trim((string) $options['provider']) !== '') {
            $args[] = '--provider';
            $args[] = trim((string) $options['provider']);
        }
        if (isset($options['model']) && trim((string) $options['model']) !== '') {
            $args[] = '--model';
            $args[] = trim((string) $options['model']);
        }
        if (isset($options['confirm_token']) && trim((string) $options['confirm_token']) !== '') {
            $args[] = '--confirm-token';
            $args[] = trim((string) $options['confirm_token']);
        }
        if (! empty($options['confirmed_operator_authorization'])) {
            $args[] = '--confirmed-operator-authorization';
        }
        if (isset($options['historical_period']) && trim((string) $options['historical_period']) !== '') {
            $args[] = '--historical-period';
            $args[] = substr(trim((string) $options['historical_period']), 0, 120);
        }
        if (isset($options['strategy_scope']) && trim((string) $options['strategy_scope']) !== '') {
            $args[] = '--strategy-scope';
            $args[] = substr(trim((string) $options['strategy_scope']), 0, 120);
        }
        if (isset($options['allocated_budget_usd']) && is_numeric($options['allocated_budget_usd'])) {
            $args[] = '--allocated-budget-usd';
            $args[] = (string) ((float) $options['allocated_budget_usd']);
        }
        if (isset($options['risk_per_trade_pct']) && is_numeric($options['risk_per_trade_pct'])) {
            $args[] = '--risk-per-trade-pct';
            $args[] = (string) ((float) $options['risk_per_trade_pct']);
        }
        if (isset($options['reason']) && trim((string) $options['reason']) !== '') {
            $args[] = '--reason';
            $args[] = substr(trim((string) $options['reason']), 0, 160);
        }

        $forwardNimEnv = (
            $control === 'ai_research'
            && $action === 'start'
            && (($options['provider'] ?? '') === 'nvidia_nim')
            && ! empty($options['confirmed_operator_authorization'])
            && $this->hasValidPendingHybridToken(
                isset($options['confirm_token']) ? (string) $options['confirm_token'] : null,
                isset($options['model']) ? (string) $options['model'] : null
            )
        );

        return $this->invokeCli($args, timeoutSeconds: 45, forwardNimEnv: $forwardNimEnv);
    }

    /**
     * V2.1.1 Bounded read-only operational chart snapshot via MT5ReadOnlyAdapter (never submits orders).
     *
     * @return array<string, mixed>
     */
    public function chartSnapshot(string $symbol = 'XAUUSD', string $timeframe = 'M15', int $count = 400): array
    {
        return $this->invokeCli(
            [
                'chart-snapshot',
                '--symbol', strtoupper(trim($symbol)),
                '--timeframe', strtoupper(trim($timeframe)),
                '--count', (string) max(50, min($count, 1000)),
            ],
            timeoutSeconds: 20,
            forwardNimEnv: false,
        );
    }

    /**
     * V2.1.1 Bounded read-only operational chart history pagination (never accesses sealed holdout archives).
     *
     * @return array<string, mixed>
     */
    public function chartHistory(
        string $symbol = 'XAUUSD',
        string $timeframe = 'M15',
        int $before = 0,
        int $limit = 250,
    ): array {
        return $this->invokeCli(
            [
                'chart-history',
                '--symbol', strtoupper(trim($symbol)),
                '--timeframe', strtoupper(trim($timeframe)),
                '--before', (string) max(1, $before),
                '--limit', (string) max(20, min($limit, 500)),
            ],
            timeoutSeconds: 25,
            forwardNimEnv: false,
        );
    }

    /**
     * Launch the detached singleton read-only chart observer daemon (non-blocking; NEVER runs in unit tests).
     * Uses one persistent read-only MT5 session instead of spawning Python per browser refresh.
     */
    public function ensureChartDaemonStarted(string $symbol = 'XAUUSD', string $timeframe = 'M15'): bool
    {
        if (app()->runningUnitTests() || ! $this->isPythonAvailable()) {
            return false;
        }

        $dataRoot = (string) config('confluence.data_root');
        $lockFile = $dataRoot.DIRECTORY_SEPARATOR.'chart_buffer'.DIRECTORY_SEPARATOR.'chart_daemon.lock';
        if (is_file($lockFile)) {
            $mtime = @filemtime($lockFile);
            if ($mtime !== false && (time() - $mtime) <= 12) {
                return true;
            }
        }

        $python = $this->pythonBinary();
        $repo = $this->repoRoot();
        $sym = strtoupper(trim($symbol));
        $tf = strtoupper(trim($timeframe));

        try {
            if (PHP_OS_FAMILY === 'Windows') {
                $cmd = sprintf(
                    'start "" /B %s -m engine.cli --data-root %s chart-daemon-run --symbol %s --timeframe %s --poll-seconds 0.25 --reconcile-seconds 1.25 --idle-timeout 180 > NUL 2>&1',
                    escapeshellarg($python),
                    escapeshellarg($dataRoot),
                    escapeshellarg($sym),
                    escapeshellarg($tf),
                );
                $prevCwd = getcwd();
                @chdir($repo);
                $handle = @popen($cmd, 'r');
                if ($handle !== false) {
                    @pclose($handle);
                }
                if ($prevCwd !== false) {
                    @chdir($prevCwd);
                }

                return true;
            }

            $cmd = sprintf(
                'cd %s && %s -m engine.cli --data-root %s chart-daemon-run --symbol %s --timeframe %s --poll-seconds 0.25 --reconcile-seconds 1.25 --idle-timeout 180 >/dev/null 2>&1 &',
                escapeshellarg($repo),
                escapeshellarg($python),
                escapeshellarg($dataRoot),
                escapeshellarg($sym),
                escapeshellarg($tf),
            );
            @exec($cmd);

            return true;
        } catch (Throwable) {
            return false;
        }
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
     * Validate local NVIDIA NIM settings and optionally send one minimal harmless connection ping.
     *
     * @return array<string, mixed>
     */
    public function testNvidiaConnection(?string $model = null, bool $approveExternal = false): array
    {
        $args = ['test-nvidia'];
        if ($model !== null && trim($model) !== '') {
            $args[] = '--model';
            $args[] = trim($model);
        }
        if ($approveExternal) {
            $args[] = '--approve-external';
        }

        $payload = $this->invokeCli($args, timeoutSeconds: 45, forwardNimEnv: $approveExternal);

        $this->audit->record(
            eventType: 'nvidia.connection_test',
            context: [
                'ok' => (bool) ($payload['ok'] ?? false),
                'status' => $payload['status'] ?? 'unknown',
                'model' => $payload['model'] ?? $model,
                'http_status' => $payload['http_status'] ?? null,
                'latency_ms' => $payload['latency_ms'] ?? null,
                'error_category' => $payload['diagnostics']['error_category'] ?? null,
                'approved_external' => $approveExternal,
            ],
            severity: ($payload['ok'] ?? false) ? AuditEvent::SEVERITY_INFO : AuditEvent::SEVERITY_WARNING,
        );

        return $payload;
    }

    /**
     * Execute one read-only GET /v1/models discovery request using secure server-side env.
     *
     * @return array<string, mixed>
     */
    public function listNvidiaModels(bool $approveExternal = false): array
    {
        $args = ['list-nvidia-models'];
        if ($approveExternal) {
            $args[] = '--approve-external';
        }

        return $this->invokeCli($args, timeoutSeconds: 45, forwardNimEnv: $approveExternal);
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
     * V1.5 Read-only MT5 historical coverage discovery (separate from AI research grants; never forwards NVIDIA env).
     *
     * @param  list<string>  $symbols
     * @param  list<string>  $timeframes
     * @return array<string, mixed>
     */
    public function discoverMt5Coverage(
        array $symbols = ['XAUUSD', 'EURUSD'],
        array $timeframes = ['M15', 'H1', 'H4'],
        int $years = 5
    ): array {
        $args = array_merge(
            ['mt5-discover-coverage', '--years', (string) max(1, min($years, 10)), '--symbols'],
            array_values($symbols),
            ['--timeframes'],
            array_values($timeframes)
        );

        $payload = $this->invokeCli($args, timeoutSeconds: 180, forwardNimEnv: false);

        $this->audit->record(
            eventType: 'market_library.mt5_discovery',
            context: [
                'ok' => (bool) ($payload['ok'] ?? false),
                'symbols' => array_values($symbols),
                'timeframes' => array_values($timeframes),
                'requested_max_years' => $years,
                'server' => $payload['broker_account']['server'] ?? null,
                'terminal_maxbars' => $payload['terminal']['maxbars'] ?? null,
            ],
            severity: ($payload['ok'] ?? false) ? AuditEvent::SEVERITY_INFO : AuditEvent::SEVERITY_WARNING,
        );

        return $payload;
    }

    /**
     * Idempotently register a validated V1.5 historical manifest in MariaDB by SHA-256 without overwriting prior versions.
     *
     * @param  array<string, mixed>  $manifest
     */
    public function registerManifestDataset(array $manifest, ?string $correlationId = null): ?MarketDataset
    {
        if (($manifest['quality_status'] ?? '') === 'quarantined') {
            return null;
        }
        $sha = strtolower(trim((string) ($manifest['sha256'] ?? '')));
        if ($sha === '' || MarketDataset::query()->where('sha256', $sha)->exists()) {
            return null;
        }

        return $this->datasetRegistry->register([
            'symbol' => $manifest['symbol'],
            'timeframe' => $manifest['timeframe'],
            'source' => $manifest['source'] ?? 'mt5',
            'source_server' => (string) ($manifest['broker_server'] ?? 'MT5-ReadOnly'),
            'status' => MarketDataset::STATUS_VALIDATED,
            'period_start' => $manifest['period_start_utc'] ?? $manifest['period_start'],
            'period_end' => $manifest['period_end_utc'] ?? $manifest['period_end'],
            'bar_count' => (int) ($manifest['bar_count'] ?? 0),
            'storage_path' => $manifest['storage_path'],
            'sha256' => $sha,
            'metadata' => [
                'schema_version' => $manifest['schema_version'] ?? 'v1.5',
                'dataset_uuid' => $manifest['dataset_uuid'] ?? null,
                'dataset_version' => $manifest['dataset_version'] ?? 1,
                'dataset_role' => $manifest['dataset_role'] ?? 'expanded_historical_archive',
                'coverage_tier' => $manifest['coverage_tier'] ?? null,
                'span_days' => $manifest['span_days'] ?? null,
                'span_years' => $manifest['span_years'] ?? null,
                'maxbars_cap_reached' => (bool) ($manifest['maxbars_cap_reached'] ?? false),
                'raw_path' => $manifest['raw_path'] ?? null,
                'raw_sha256' => $manifest['raw_sha256'] ?? null,
                'file_size_bytes' => $manifest['file_size_bytes'] ?? null,
                'compression' => $manifest['compression'] ?? 'zstd',
                'quality_status' => $manifest['quality_status'] ?? 'validated',
                'quality_report_path' => $manifest['quality_report_path'] ?? null,
                'spread_quality_grade' => $manifest['spread_quality_grade'] ?? null,
                'gap_summary' => $manifest['gap_summary'] ?? null,
                'validation' => $manifest['validation'] ?? null,
                'symbol_spec' => $manifest['instrument_metadata'] ?? null,
                'parent_dataset_sha256s' => $manifest['parent_dataset_sha256s'] ?? [],
                'exposure_status' => $manifest['exposure_status'] ?? null,
                'research_eligibility' => $manifest['research_eligibility'] ?? null,
            ],
        ], $correlationId);
    }

    /**
     * V1.5 Chunked, resumable read-only MT5 multi-year acquisition (NEVER forwards NVIDIA env or triggers AI research).
     *
     * @param  list<string>  $symbols
     * @param  list<string>  $timeframes
     * @return array{ok: bool, job_id: ?string, status: string, registered: list<MarketDataset>, skipped_duplicates: list<mixed>, quarantined: list<mixed>, errors: list<mixed>, payload: array<string, mixed>}
     */
    public function acquireHistoricalDatasets(
        array $symbols = ['XAUUSD', 'EURUSD'],
        array $timeframes = ['M15', 'H1', 'H4'],
        int $years = 5,
        ?string $resumeJobId = null,
        ?string $correlationId = null
    ): array {
        $args = array_merge(
            ['acquire-historical', '--years', (string) max(1, min($years, 10)), '--symbols'],
            array_values($symbols),
            ['--timeframes'],
            array_values($timeframes)
        );
        if ($resumeJobId !== null && trim($resumeJobId) !== '') {
            $args[] = '--resume-job-id';
            $args[] = trim($resumeJobId);
        }

        // Strictly read-only MT5 historical download — NEVER forwards NVIDIA credentials!
        $payload = $this->invokeCli($args, timeoutSeconds: 600, forwardNimEnv: false);

        $registered = [];
        foreach (($payload['published_datasets'] ?? []) as $manifest) {
            if (! is_array($manifest)) {
                continue;
            }
            $ds = $this->registerManifestDataset($manifest, $correlationId);
            if ($ds !== null) {
                $registered[] = $ds;
            }
        }

        $this->audit->record(
            eventType: 'market_library.acquisition_finished',
            context: [
                'ok' => (bool) ($payload['ok'] ?? false),
                'job_id' => $payload['job_id'] ?? null,
                'status' => $payload['status'] ?? 'unknown',
                'registered_count' => count($registered),
                'quarantined_count' => count($payload['quarantined_datasets'] ?? []),
                'duplicate_skipped_count' => count($payload['duplicate_datasets_skipped'] ?? []),
                'error_count' => count($payload['errors'] ?? []),
                'auto_research_triggered' => false,
            ],
            severity: ($payload['ok'] ?? false) ? AuditEvent::SEVERITY_INFO : AuditEvent::SEVERITY_WARNING,
            correlationId: $correlationId,
        );

        return [
            'ok' => (bool) ($payload['ok'] ?? false),
            'job_id' => $payload['job_id'] ?? null,
            'status' => (string) ($payload['status'] ?? 'unknown'),
            'registered' => $registered,
            'skipped_duplicates' => $payload['duplicate_datasets_skipped'] ?? [],
            'quarantined' => $payload['quarantined_datasets'] ?? [],
            'errors' => $payload['errors'] ?? [],
            'payload' => $payload,
        ];
    }

    /**
     * Control an acquisition job (pause, cancel, resume) without touching AI worker state.
     *
     * @return array<string, mixed>
     */
    public function acquisitionControl(string $jobId, string $action): array
    {
        $res = $this->invokeCli(
            ['acquisition-control', '--job-id', trim($jobId), '--action', trim($action)],
            timeoutSeconds: 30,
            forwardNimEnv: false,
        );
        $this->audit->record(
            eventType: 'market_library.acquisition_control',
            context: ['job_id' => $jobId, 'action' => $action, 'ok' => (bool) ($res['ok'] ?? false)],
        );

        return $res;
    }

    /**
     * Re-verify SHA-256 checksum and OHLCV integrity of a registered MarketDataset (read-only).
     *
     * @return array<string, mixed>
     */
    public function verifyDatasetIntegrity(MarketDataset $dataset): array
    {
        $args = [
            'verify-dataset',
            '--path', $dataset->storage_path,
            '--symbol', $dataset->symbol,
            '--timeframe', $dataset->timeframe,
        ];
        if (! empty($dataset->sha256)) {
            $args[] = '--expected-sha256';
            $args[] = (string) $dataset->sha256;
        }

        $res = $this->invokeCli($args, timeoutSeconds: 120, forwardNimEnv: false);
        $this->audit->record(
            eventType: 'market_library.dataset_verified',
            context: [
                'dataset_uuid' => $dataset->uuid,
                'symbol' => $dataset->symbol,
                'timeframe' => $dataset->timeframe,
                'ok' => (bool) ($res['ok'] ?? false),
                'checksum_verified' => (bool) ($res['checksum_verified'] ?? false),
                'quality_status' => $res['quality_status'] ?? null,
            ],
            severity: ($res['ok'] ?? false) ? AuditEvent::SEVERITY_INFO : AuditEvent::SEVERITY_WARNING,
            subjectType: MarketDataset::class,
            subjectIdentifier: $dataset->uuid,
        );

        return $res;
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
     * Resolve per-request Python timeout, bounded overall experiment deadline, and Laravel subprocess timeout.
     * Guarantees: subprocess_timeout > experiment_deadline >= request_timeout.
     *
     * @param  array<string, mixed>  $options
     * @return array{request_timeout_seconds: int, experiment_deadline_seconds: int, subprocess_timeout_seconds: int}
     */
    public function resolveLabTimeouts(
        string $requestedProvider,
        ?string $model,
        int $maxRounds,
        int $maxApiRequests,
        array $options = []
    ): array {
        if ($requestedProvider !== 'nvidia_nim') {
            return [
                'request_timeout_seconds' => 30,
                'experiment_deadline_seconds' => 180,
                'subprocess_timeout_seconds' => 240,
            ];
        }

        $configuredReq = (int) ($options['timeout_seconds'] ?? config('confluence.nvidia_nim.research_timeout_seconds', 120));
        $isQwen = is_string($model) && str_starts_with(strtolower(trim($model)), 'qwen/');
        $requestTimeout = max($isQwen ? 120 : 30, min($configuredReq, 180));

        $configuredDeadline = (int) ($options['experiment_deadline_seconds'] ?? config('confluence.nvidia_nim.experiment_deadline_seconds', 660));
        $boundedMaxCalls = max(1, min($maxApiRequests, 5 * max(1, $maxRounds)));
        $estimatedDeadline = ($boundedMaxCalls * $requestTimeout) + 60;
        $experimentDeadline = max(
            $requestTimeout + 60,
            min($estimatedDeadline, max($requestTimeout + 60, min($configuredDeadline, 900)))
        );

        // Laravel subprocess timeout always strictly exceeds both Python per-request timeout and experiment deadline.
        $subprocessTimeout = $experimentDeadline + 60;

        return [
            'request_timeout_seconds' => $requestTimeout,
            'experiment_deadline_seconds' => $experimentDeadline,
            'subprocess_timeout_seconds' => $subprocessTimeout,
        ];
    }

    /**
     * Execute a V1.2 multi-agent collaborative Experimentation Lab cycle (local deterministic or approved NVIDIA NIM).
     *
     * @param  array<string, mixed>  $options
     * @return array{run: BacktestRun, lab_report_path: string, payload: array<string, mixed>}
     */
    public function executeLabExperiment(
        Experiment $experiment,
        array $options = [],
        ?string $correlationId = null
    ): array {
        $experiment->loadMissing(['strategy', 'marketDataset', 'researchAgent']);

        $strategy = $experiment->strategy;
        $dataset = $experiment->marketDataset;
        $cfg = $experiment->configuration ?? [];

        $requestedProvider = (string) ($options['provider'] ?? $cfg['ai_provider'] ?? 'local_deterministic');
        $model = isset($options['model']) ? (string) $options['model'] : (isset($cfg['ai_model']) ? (string) $cfg['ai_model'] : null);
        $approveExternal = (bool) ($options['approve_external'] ?? $cfg['approve_external'] ?? false);
        $maxRounds = max(1, min((int) ($options['max_rounds'] ?? $cfg['max_rounds'] ?? 1), 3));
        $maxApiRequests = max(1, min((int) ($options['max_api_requests'] ?? $cfg['max_api_requests'] ?? 8), 20));
        $tokenBudget = max(500, min((int) ($options['token_budget'] ?? $cfg['token_budget'] ?? 16000), 100000));
        $initialEquity = (float) ($options['initial_equity'] ?? $cfg['initial_equity'] ?? 10000.0);
        $fixedLots = (float) ($options['fixed_lots'] ?? $cfg['fixed_lots'] ?? 0.10);
        $seed = (int) ($experiment->random_seed ?? 42);
        $useStrategyOverride = (bool) ($options['pin_strategy'] ?? $cfg['pin_strategy'] ?? true);
        $pinParamsOption = $options['pin_params'] ?? $cfg['pin_params'] ?? false;
        $maxCompletionTokens = isset($options['max_completion_tokens'])
            ? max(256, min((int) $options['max_completion_tokens'], 4096))
            : (isset($cfg['max_completion_tokens']) ? max(256, min((int) $cfg['max_completion_tokens'], 4096)) : null);
        $reasoningMode = isset($options['reasoning_mode'])
            ? trim((string) $options['reasoning_mode'])
            : (isset($cfg['reasoning_mode']) ? trim((string) $cfg['reasoning_mode']) : null);
        $noRetries = (bool) ($options['no_retries'] ?? $cfg['no_retries'] ?? false);
        $timeouts = $this->resolveLabTimeouts($requestedProvider, $model, $maxRounds, $maxApiRequests, $options);

        $runningExp = $this->experimentService->start($experiment, $correlationId);
        $run = $this->backtestService->startRun(
            $runningExp,
            engineVersion: '0.1.0',
            costAssumptions: [
                'spread_mode' => 'bar_spread',
                'initial_equity' => $initialEquity,
                'fixed_lots' => $fixedLots,
                'requested_provider' => $requestedProvider,
            ],
            correlationId: $correlationId
        );

        try {
            $args = [
                'run-research-cycle',
                '--dataset-path', $dataset->storage_path,
                '--dataset-id', $dataset->uuid,
                '--symbol', $dataset->symbol,
                '--timeframe', $dataset->timeframe,
                '--experiment-id', $runningExp->uuid,
                '--seed', (string) $seed,
                '--provider', $requestedProvider,
                '--initial-equity', (string) $initialEquity,
                '--fixed-lots', (string) $fixedLots,
                '--max-rounds', (string) $maxRounds,
                '--max-api-requests', (string) $maxApiRequests,
                '--token-budget', (string) $tokenBudget,
                '--timeout-seconds', (string) $timeouts['request_timeout_seconds'],
                '--experiment-deadline-seconds', (string) $timeouts['experiment_deadline_seconds'],
                '--save-artifacts',
            ];

            if (! empty($dataset->sha256)) {
                $args[] = '--dataset-sha256';
                $args[] = (string) $dataset->sha256;
            }

            if ($useStrategyOverride && $strategy?->name) {
                $args[] = '--strategy-override';
                $args[] = $strategy->name;

                if ($pinParamsOption === true || is_array($pinParamsOption)) {
                    $paramsToPin = is_array($pinParamsOption) ? $pinParamsOption : ($strategy->parameters ?? []);
                    $pinnedJson = $paramsToPin === [] ? '{}' : json_encode($paramsToPin, JSON_THROW_ON_ERROR);
                    $args[] = '--pin-params-b64';
                    $args[] = base64_encode($pinnedJson);
                }
            }
            if ($maxCompletionTokens !== null) {
                $args[] = '--max-completion-tokens';
                $args[] = (string) $maxCompletionTokens;
            }
            if ($reasoningMode !== null && $reasoningMode !== '') {
                $args[] = '--reasoning-mode';
                $args[] = $reasoningMode;
            }
            if ($model !== null && trim($model) !== '') {
                $args[] = '--model';
                $args[] = trim($model);
            }
            if ($requestedProvider === 'nvidia_nim' && $approveExternal) {
                $args[] = '--approve-external';
            }
            if ($noRetries) {
                $args[] = '--no-retries';
            }
            $evalMode = (string) ($options['evaluation_mode'] ?? $cfg['evaluation_mode'] ?? '');
            if (in_array($evalMode, ['research_60_20_20', 'regression_70_30', 'chronological_pre_exposure_60_20_20'], true)) {
                $args[] = '--evaluation-mode';
                $args[] = $evalMode;
            }
            $endUtc = isset($options['end_utc']) ? trim((string) $options['end_utc']) : (isset($cfg['end_utc']) ? trim((string) $cfg['end_utc']) : '');
            if ($endUtc !== '') {
                $args[] = '--end-utc';
                $args[] = $endUtc;
            }
            if ((bool) ($options['unlock_final_holdout'] ?? $cfg['unlock_final_holdout'] ?? false)) {
                $args[] = '--unlock-holdout';
            }

            $payload = $this->invokeCli(
                $args,
                timeoutSeconds: $timeouts['subprocess_timeout_seconds'],
                forwardNimEnv: ($requestedProvider === 'nvidia_nim' && $approveExternal)
            );

            if (! ($payload['ok'] ?? false)) {
                throw new RuntimeException((string) ($payload['error'] ?? 'Multi-agent research cycle failed.'));
            }

            // Persist complete 5-agent lab report atomically inside E:\CONFLUENCE-DATA\experiments
            $labReportPath = $this->pathValidator->assertSafePathWithinRoot(
                $this->pathValidator->dataRoot().DIRECTORY_SEPARATOR.'experiments'.DIRECTORY_SEPARATOR.$runningExp->uuid.'_lab_report.json'
            );
            $dir = dirname($labReportPath);
            if (! is_dir($dir)) {
                mkdir($dir, 0777, true);
            }
            file_put_contents($labReportPath, json_encode($payload, JSON_PRETTY_PRINT | JSON_THROW_ON_ERROR));

            $summary = $payload['backtest_summary'] ?? [];
            $metrics = $summary['metrics'] ?? [];
            $artifacts = $payload['artifacts'] ?? [];
            $degraded = (bool) ($payload['degraded'] ?? false);
            $budgetViolation = (bool) ($payload['api_usage']['budget_violation_detected'] ?? false);
            $hardBudgetMaintained = (bool) ($payload['api_usage']['hard_budget_maintained'] ?? (! $budgetViolation));
            $evidenceValidationSummary = $payload['evidence_validation_summary'] ?? null;
            $evidenceContradictions = (int) ($evidenceValidationSummary['total_contradictions'] ?? 0);
            $holdoutExposure = $payload['holdout_exposure'] ?? null;
            $memoryRetrievalAudit = $payload['memory_retrieval_audit'] ?? null;
            $evaluationSeparation = $payload['evaluation_separation'] ?? null;
            $integrityWarnings = $payload['research_integrity_warnings'] ?? [];
            $isDegraded = $degraded || $budgetViolation || $evidenceContradictions > 0;
            $cycleStatus = (string) ($payload['cycle_status'] ?? ($isDegraded ? 'completed_degraded' : 'completed'));
            $degradedReason = $payload['degraded_reason'] ?? null;
            $agentExecSummary = $payload['agent_execution_summary'] ?? null;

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
                    'validation' => [
                        'out_of_sample_evaluation' => $payload['out_of_sample_evaluation'] ?? null,
                        'cost_sensitivity' => $payload['cost_sensitivity'] ?? [],
                        'walk_forward' => $payload['walk_forward'] ?? null,
                    ],
                    'ai_lab' => [
                        'requested_provider' => $payload['requested_provider'] ?? $requestedProvider,
                        'evidence_digest_version' => $payload['evidence_digest_version'] ?? null,
                        'cycle_budget_plan' => $payload['cycle_budget_plan'] ?? null,
                        'research_completeness' => $payload['research_completeness'] ?? null,
                        'memory_completeness' => $payload['memory_completeness'] ?? null,
                        'cycle_status' => $cycleStatus,
                        'degraded' => $isDegraded,
                        'degraded_reason' => $degradedReason,
                        'budget_violation_detected' => $budgetViolation,
                        'hard_budget_maintained' => $hardBudgetMaintained,
                        'parameters_pinned' => ($pinParamsOption === true || is_array($pinParamsOption)),
                        'agent_execution_summary' => $agentExecSummary,
                        'evidence_validation_summary' => $evidenceValidationSummary,
                        'evidence_contradiction_count' => $evidenceContradictions,
                        'holdout_exposure' => $holdoutExposure,
                        'memory_retrieval_audit' => $memoryRetrievalAudit,
                        'evaluation_separation' => $evaluationSeparation,
                        'research_integrity_warnings' => $integrityWarnings,
                        'rounds_completed' => $payload['rounds_completed'] ?? 1,
                        'api_usage' => $payload['api_usage'] ?? null,
                        'agent_count' => count($payload['messages'] ?? []),
                        'lab_report_path' => $labReportPath,
                        'timeouts' => $timeouts,
                    ],
                    'disclaimer' => $summary['disclaimer'] ?? null,
                ],
                'trades_path' => $artifacts['trades_path'] ?? null,
                'report_path' => $artifacts['report_path'] ?? null,
            ], $correlationId);

            $this->experimentService->complete(
                $runningExp,
                resultsPath: $labReportPath,
                correlationId: $correlationId
            );

            $this->audit->record(
                eventType: AuditEventService::EVENT_AI_REVIEW_COMPLETED,
                context: [
                    'experiment_uuid' => $runningExp->uuid,
                    'requested_provider' => $requestedProvider,
                    'cycle_status' => $cycleStatus,
                    'degraded' => $isDegraded,
                    'degraded_reason' => $degradedReason,
                    'budget_violation_detected' => $budgetViolation,
                    'hard_budget_maintained' => $hardBudgetMaintained,
                    'evidence_validation_status' => $evidenceValidationSummary['status'] ?? null,
                    'evidence_contradiction_count' => $evidenceContradictions,
                    'holdout_previously_inspected' => $holdoutExposure['holdout_previously_inspected'] ?? null,
                    'memory_retrieved_count' => $memoryRetrievalAudit['retrieved_count'] ?? null,
                    'memory_excluded_count' => $memoryRetrievalAudit['excluded_total_count'] ?? null,
                    'rounds_completed' => $payload['rounds_completed'] ?? 1,
                    'requests_used' => $payload['api_usage']['requests_used'] ?? 0,
                    'tokens_used' => $payload['api_usage']['tokens_used'] ?? 0,
                    'fallback_count' => $payload['api_usage']['fallback_count'] ?? 0,
                    'truncated_output_count' => $payload['api_usage']['truncated_output_count'] ?? 0,
                ],
                severity: $isDegraded ? AuditEvent::SEVERITY_WARNING : AuditEvent::SEVERITY_INFO,
                subjectType: Experiment::class,
                subjectIdentifier: $runningExp->uuid,
                correlationId: $correlationId,
            );

            return [
                'run' => $completedRun,
                'lab_report_path' => $labReportPath,
                'payload' => $payload,
            ];
        } catch (Throwable $e) {
            $this->backtestService->recordFailure($run, $e->getMessage(), [], $correlationId);
            $this->experimentService->fail($runningExp, $e->getMessage(), $correlationId);
            throw $e;
        }
    }

    /**
     * @return array<string, mixed>
     */
    public function workerStatus(): array
    {
        return $this->invokeCli(['worker-status'], timeoutSeconds: 20);
    }

    /**
     * @param  array<string, int|string|null>  $limits
     * @return array<string, mixed>
     */
    public function workerControl(string $action, array $limits = []): array
    {
        $args = ['worker-control', '--action', $action];
        $flagMap = [
            'max_experiments' => '--max-experiments',
            'max_requests' => '--max-requests',
            'daily_budget' => '--daily-budget',
            'daily_job_limit' => '--daily-job-limit',
            'daily_token_limit' => '--daily-token-limit',
            'token_budget' => '--token-budget',
            'schedule_seconds' => '--schedule-seconds',
            'storage_quota_mb' => '--storage-quota-mb',
            'max_consecutive_failures' => '--max-consecutive-failures',
            'reason' => '--reason',
        ];
        foreach ($flagMap as $key => $flag) {
            if (isset($limits[$key]) && $limits[$key] !== null && $limits[$key] !== '') {
                $args[] = $flag;
                $args[] = (string) $limits[$key];
            }
        }

        $res = $this->invokeCli($args, timeoutSeconds: 20);
        if (! ($res['ok'] ?? true)) {
            throw new RuntimeException((string) ($res['error'] ?? "Worker control action [{$action}] failed."));
        }
        $this->audit->record(
            eventType: 'worker.control',
            context: ['action' => $action, 'limits' => $limits],
            severity: $action === 'emergency_stop' ? AuditEvent::SEVERITY_WARNING : AuditEvent::SEVERITY_INFO,
        );

        return $res;
    }

    /**
     * @return array<string, mixed>
     */
    public function workerCancel(string $jobId): array
    {
        $res = $this->invokeCli(['worker-cancel', '--job-id', $jobId], timeoutSeconds: 20);
        if (! ($res['ok'] ?? true)) {
            throw new RuntimeException((string) ($res['error'] ?? "Unable to cancel job [{$jobId}]."));
        }
        $this->audit->record(
            eventType: 'worker.cancelled',
            context: ['job_id' => $jobId],
        );

        return $res;
    }

    /**
     * @return array<string, mixed>
     */
    public function workerRecover(): array
    {
        $res = $this->invokeCli(['worker-recover'], timeoutSeconds: 20);
        $this->audit->record(
            eventType: 'worker.recover',
            context: ['recovery' => $res['recovery'] ?? null],
        );

        return $res;
    }

    /**
     * V2.0 durable Engine B workload control (pause | resume | status). Never triggers external inference.
     *
     * @return array<string, mixed>
     */
    public function v20EngineBControl(string $action, string $reason = 'operator_ui'): array
    {
        return $this->invokeCli(
            ['engine-b-control', '--action', $action, '--reason', $reason],
            timeoutSeconds: 20,
            forwardNimEnv: false,
        );
    }

    /**
     * Validate whether an explicit single-job external grant is active, unexpired, unstarted, and within budget
     * BEFORE forwarding NVIDIA_NIM_API_KEY to a background worker tick subprocess (Checkpoint 2).
     * Fails CLOSED on missing grant, revoked/expired grant, emergency stop, or corrupted ledger/grant store.
     */
    public function hasValidSingleJobGrant(?string $authorizedGrantId): bool
    {
        $grantId = is_string($authorizedGrantId) ? trim($authorizedGrantId) : '';
        if ($grantId === '') {
            return false;
        }

        $root = $this->pathValidator->dataRoot();

        // Fail closed if shared budget ledger is corrupted or emergency stop is active.
        $ledgerFile = $root.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'shared_budget_ledger.json';
        if (is_file($ledgerFile)) {
            $ledgerRaw = @file_get_contents($ledgerFile);
            $ledgerDoc = is_string($ledgerRaw) ? json_decode($ledgerRaw, true) : null;
            if (! is_array($ledgerDoc)) {
                return false;
            }
            if ((bool) ($ledgerDoc['emergency_stop'] ?? false)) {
                return false;
            }
        }

        $grantsFile = $root.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'external_grants.json';
        if (! is_file($grantsFile) || ! is_readable($grantsFile)) {
            return false;
        }

        $decoded = json_decode((string) file_get_contents($grantsFile), true);
        if (! is_array($decoded)) {
            return false;
        }

        $nowUtc = now()->utc();
        foreach ($decoded as $grant) {
            if (! is_array($grant) || ($grant['grant_id'] ?? null) !== $grantId) {
                continue;
            }
            if (($grant['status'] ?? '') !== 'active') {
                return false;
            }
            if (($grant['authorized_provider'] ?? '') !== 'nvidia_nim') {
                return false;
            }
            if ((bool) ($grant['ever_started'] ?? false)) {
                return false;
            }
            $expiresRaw = (string) ($grant['expires_at_utc'] ?? '');
            if ($expiresRaw === '') {
                return false;
            }
            try {
                if ($nowUtc->greaterThanOrEqualTo(\Illuminate\Support\Carbon::parse($expiresRaw)->utc())) {
                    return false;
                }
            } catch (Throwable) {
                return false;
            }
            $consumedReqs = (int) ($grant['consumed_requests'] ?? 0);
            $maxReqs = (int) ($grant['max_requests'] ?? 0);
            $consumedToks = (int) ($grant['consumed_tokens'] ?? 0);
            $maxToks = (int) ($grant['max_tokens'] ?? 0);

            return $consumedReqs < $maxReqs && $consumedToks < $maxToks;
        }

        return false;
    }

    /**
     * @param  array<string, mixed>  $extraOptions
     * @return array<string, mixed>
     */
    public function workerEnqueue(
        MarketDataset $dataset,
        ?string $strategyOverride,
        string $provider,
        ?string $model,
        int $seed,
        int $maxRounds,
        string $evaluationMode = 'research_60_20_20',
        ?string $reconsiderationReason = null,
        array $extraOptions = []
    ): array {
        $args = [
            'worker-enqueue',
            '--dataset-path', $dataset->storage_path,
            '--dataset-id', $dataset->uuid,
            '--symbol', $dataset->symbol,
            '--timeframe', $dataset->timeframe,
            '--provider', $provider,
            '--seed', (string) $seed,
            '--max-rounds', (string) max(1, min($maxRounds, 3)),
            '--evaluation-mode', $evaluationMode,
        ];
        if (! empty($dataset->sha256)) {
            $args[] = '--dataset-sha256';
            $args[] = (string) $dataset->sha256;
        }
        if (! empty($extraOptions['experiment_name'])) {
            $args[] = '--experiment-name';
            $args[] = trim((string) $extraOptions['experiment_name']);
        }
        if ($strategyOverride !== null && $strategyOverride !== '') {
            $args[] = '--strategy-override';
            $args[] = $strategyOverride;
        }
        if (isset($extraOptions['pinned_params']) && is_array($extraOptions['pinned_params'])) {
            $args[] = '--pin-params-b64';
            $args[] = base64_encode(json_encode($extraOptions['pinned_params'], JSON_THROW_ON_ERROR));
        }
        if ($model !== null && trim($model) !== '') {
            $args[] = '--model';
            $args[] = trim($model);
        }
        foreach ([
            'initial_equity' => '--initial-equity',
            'fixed_lots' => '--fixed-lots',
            'max_completion_tokens' => '--max-completion-tokens',
            'reasoning_mode' => '--reasoning-mode',
            'timeout_seconds' => '--timeout-seconds',
            'deadline_seconds' => '--deadline-seconds',
            'max_requests' => '--max-requests',
            'token_budget' => '--token-budget',
            'end_utc' => '--end-utc',
        ] as $optKey => $cliFlag) {
            if (isset($extraOptions[$optKey]) && $extraOptions[$optKey] !== null && $extraOptions[$optKey] !== '') {
                $args[] = $cliFlag;
                $args[] = (string) $extraOptions[$optKey];
            }
        }
        if ($reconsiderationReason !== null && trim($reconsiderationReason) !== '') {
            $args[] = '--reconsideration-reason';
            $args[] = trim($reconsiderationReason);
        }

        // Enqueue NEVER forwards NVIDIA credentials!
        $res = $this->invokeCli($args, timeoutSeconds: 20, forwardNimEnv: false);
        if (! ($res['ok'] ?? true)) {
            throw new RuntimeException((string) ($res['error'] ?? 'Unable to enqueue background job.'));
        }
        $this->audit->record(
            eventType: 'worker.enqueued',
            context: [
                'symbol' => $dataset->symbol,
                'timeframe' => $dataset->timeframe,
                'provider' => $provider,
                'evaluation_mode' => $evaluationMode,
                'job_id' => $res['job']['job_id'] ?? null,
            ],
        );

        return $res;
    }

    /**
     * Execute at most one background worker tick.
     *
     * Timeout hierarchy: 120s NVIDIA req < 660s job deadline < 720s subprocess < 780s Laravel job < 900s retry_after.
     * Credential isolation: NVIDIA_NIM_API_KEY is ONLY forwarded when `$authorizedGrantId` passes strict
     * single-job grant verification (`hasValidSingleJobGrant`). Local ticks, unauthorized ticks, status, recovery,
     * and queue operations NEVER receive NVIDIA_NIM_API_KEY.
     *
     * @return array<string, mixed>
     */
    public function workerTick(?string $authorizedGrantId = null): array
    {
        $args = ['worker-tick'];
        $trimmedGrant = is_string($authorizedGrantId) ? trim($authorizedGrantId) : '';
        if ($trimmedGrant !== '') {
            $args[] = '--grant-id';
            $args[] = $trimmedGrant;
        }

        $forwardNimEnv = $this->hasValidSingleJobGrant($trimmedGrant !== '' ? $trimmedGrant : null);
        $res = $this->invokeCli($args, timeoutSeconds: 720, forwardNimEnv: $forwardNimEnv);
        $this->audit->record(
            eventType: 'worker.tick',
            context: [
                'processed' => (bool) ($res['processed'] ?? false),
                'job_id' => $res['job_id'] ?? null,
                'status' => $res['status'] ?? null,
                'single_job_grant_authorized' => $forwardNimEnv,
            ],
        );

        return $res;
    }

    /**
     * Invoke the Python research CLI using an explicit argument array (no shell interpolation).
     *
     * @param  list<string>  $subcommandArgs
     * @return array<string, mixed>
     */
    private function invokeCli(
        array $subcommandArgs,
        int $timeoutSeconds = 120,
        bool $forwardNimEnv = false
    ): array {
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

        $env = $this->buildSubprocessEnvironment($forwardNimEnv);

        $result = Process::path($this->repoRoot())
            ->env($env)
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

    /**
     * Build a safe child-process environment that preserves required OS/Windows networking
     * variables (notably SystemRoot / WINDIR / PATH / TEMP / TLS & proxy vars) even under
     * non-CLI PHP SAPIs (such as `php artisan serve` cli-server with variables_order=GPCS,
     * where Symfony Process::getDefaultEnv() intersects getenv() with $_SERVER and drops SystemRoot).
     *
     * @param  array<string, string>|null  $hostEnvOverride  Optional override for deterministic testing.
     * @return array<string, string|false>
     */
    public function buildSubprocessEnvironment(bool $forwardNimEnv = false, ?array $hostEnvOverride = null): array
    {
        $rawHostEnv = $hostEnvOverride ?? (is_array(getenv()) ? getenv() : []);

        // Index host env case-insensitively so Windows variables (e.g. SystemRoot vs SYSTEMROOT) never duplicate.
        $hostByUpper = [];
        foreach ($rawHostEnv as $k => $v) {
            if (is_string($k) && is_string($v)) {
                $hostByUpper[strtoupper($k)] = [$k, $v];
            }
        }

        $preserveKeys = [
            'SYSTEMROOT',
            'WINDIR',
            'COMSPEC',
            'PATH',
            'PATHEXT',
            'HOME',
            'PYTHONPATH',
            'PYTHONHOME',
            'VIRTUAL_ENV',
            'LD_LIBRARY_PATH',
            'DYLD_LIBRARY_PATH',
            'LANG',
            'LC_ALL',
            'LC_CTYPE',
            'XDG_CACHE_HOME',
            'TEMP',
            'TMP',
            'USERPROFILE',
            'HOMEDRIVE',
            'HOMEPATH',
            'LOCALAPPDATA',
            'APPDATA',
            'PROGRAMDATA',
            'OS',
            'NUMBER_OF_PROCESSORS',
            'PROCESSOR_ARCHITECTURE',
            'SSL_CERT_FILE',
            'SSL_CERT_DIR',
            'REQUESTS_CA_BUNDLE',
            'CURL_CA_BUNDLE',
            'HTTP_PROXY',
            'HTTPS_PROXY',
            'ALL_PROXY',
            'NO_PROXY',
            'CONFLUENCE_HYBRID_ACCEPTANCE_RESULTS_DIR',
            'CONFLUENCE_HYBRID_ACCEPTANCE_ALLOW_MEMORY',
        ];

        $env = [];
        foreach ($preserveKeys as $upperKey) {
            if (isset($hostByUpper[$upperKey])) {
                [$origName, $val] = $hostByUpper[$upperKey];
                $env[$origName] = $val;
            }
        }

        // On Windows, Winsock getaddrinfo() requires SystemRoot to resolve DNS (prevents Errno 11003).
        if (PHP_OS_FAMILY === 'Windows' && ! isset($hostByUpper['SYSTEMROOT'])) {
            $fallbackRoot = is_dir('C:\\WINDOWS') ? 'C:\\WINDOWS' : (is_dir('C:\\Windows') ? 'C:\\Windows' : null);
            if ($fallbackRoot !== null) {
                $env['SystemRoot'] = $fallbackRoot;
            }
        }

        // Explicit CONFLUENCE AI & NVIDIA NIM settings (never passed on CLI args).
        $env['CONFLUENCE_DATA_ROOT'] = (string) config('confluence.data_root');
        $env['CONFLUENCE_AI_PROVIDER'] = (string) config('confluence.ai_provider', 'local');
        $env['NVIDIA_NIM_BASE_URL'] = trim((string) config('confluence.nvidia_nim.base_url', 'https://integrate.api.nvidia.com/v1'));
        $env['NVIDIA_NIM_MODEL'] = trim((string) config('confluence.nvidia_nim.model', 'qwen/qwen4-35b-a3b'));
        $env['NVIDIA_NIM_ENABLED'] = ($forwardNimEnv && config('confluence.nvidia_nim.enabled')) ? 'true' : 'false';
        $env['NVIDIA_NIM_TIMEOUT_SECONDS'] = (string) config('confluence.nvidia_nim.timeout_seconds', 30);
        $env['NVIDIA_NIM_RESEARCH_TIMEOUT_SECONDS'] = (string) config('confluence.nvidia_nim.research_timeout_seconds', 120);
        $env['NVIDIA_NIM_MAX_COMPLETION_TOKENS'] = (string) config('confluence.nvidia_nim.max_completion_tokens', 2048);
        $env['NVIDIA_NIM_REASONING_MODE'] = (string) config('confluence.nvidia_nim.reasoning_mode', 'auto');
        $env['NVIDIA_NIM_MAX_RETRIES'] = (string) config('confluence.nvidia_nim.max_retries', 3);
        $env['NVIDIA_NIM_DAILY_REQUEST_BUDGET'] = (string) config('confluence.nvidia_nim.daily_request_budget', 200);
        $env['NVIDIA_NIM_DAILY_TOKEN_BUDGET'] = (string) config('confluence.nvidia_nim.daily_token_budget', 250000);

        $apiKey = trim((string) (config('confluence.nvidia_nim.api_key') ?? ''));
        $env['NVIDIA_NIM_API_KEY_CONFIGURED'] = $apiKey !== '' ? 'true' : 'false';
        if ($forwardNimEnv && $apiKey !== '') {
            $env['NVIDIA_NIM_API_KEY'] = $apiKey;
        } else {
            // Do not expose API key to subprocesses that are not explicitly approved for NVIDIA NIM.
            $env['NVIDIA_NIM_API_KEY'] = false;
        }

        // Prevent leaking unrelated Laravel secrets into Python subprocesses.
        foreach (['APP_KEY', 'DB_PASSWORD', 'AWS_SECRET_ACCESS_KEY', 'MAIL_PASSWORD', 'REDIS_PASSWORD'] as $secretKey) {
            $env[$secretKey] = false;
        }

        return $env;
    }
}
