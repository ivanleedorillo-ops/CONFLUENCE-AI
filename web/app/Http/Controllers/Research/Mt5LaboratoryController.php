<?php

namespace App\Http\Controllers\Research;

use App\Http\Controllers\Controller;
use App\Models\AuditEvent;
use App\Models\TradingSession;
use App\Services\Research\AuditEventService;
use App\Services\Research\PythonEngineBridge;
use App\Services\Research\SafePathValidator;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Cache;
use Illuminate\Support\Str;
use Throwable;

final class Mt5LaboratoryController extends Controller
{
    public function __construct(
        private readonly PythonEngineBridge $engineBridge,
        private readonly AuditEventService $audit,
        private readonly SafePathValidator $pathValidator,
    ) {
    }

    private function statusCacheKey(): string
    {
        return 'confluence:v21:status:'.md5((string) config('confluence.data_root'));
    }

    /**
     * Read-only V2.1 / V1.8 MT5 Trading Laboratory snapshot (never submits orders or exposes secrets).
     * Uses a 2-second per-data-root micro-cache outside unit tests (bypassed with ?fresh=1 or after control writes).
     */
    public function status(Request $request): JsonResponse
    {
        $useCache = ! app()->runningUnitTests() && ! $request->boolean('fresh');
        $cacheKey = $this->statusCacheKey();

        $payload = null;
        if ($useCache) {
            $cached = Cache::get($cacheKey);
            if (is_array($cached) && ($cached['ok'] ?? true) !== false) {
                $payload = $cached;
            }
        }

        if ($payload === null) {
            try {
                $payload = $this->engineBridge->v18Status(
                    probeMt5Readonly: ! app()->runningUnitTests(),
                );
                if ($useCache && ($payload['ok'] ?? true) !== false) {
                    Cache::put($cacheKey, $payload, now()->addSeconds(2));
                }
            } catch (Throwable $e) {
                $payload = [
                    'ok' => false,
                    'version' => '2.1.3',
                    'operating_mode' => 'HISTORICAL_RESEARCH',
                    'status_badge' => 'DISCONNECTED',
                    'real_money_execution_prohibited' => true,
                    'demo_execution_currently_active' => false,
                    'error' => 'Python laboratory status bridge unavailable.',
                ];
            }
        }

        $recentSessions = TradingSession::query()
            ->orderByDesc('created_at')
            ->limit(15)
            ->get()
            ->map(fn (TradingSession $s) => [
                'uuid' => $s->uuid,
                'session_key' => $s->session_key,
                'operating_mode' => $s->operating_mode,
                'symbol' => $s->symbol,
                'status' => $s->status,
                'masked_login' => $s->masked_login,
                'broker_server' => $s->broker_server,
                'equity_allocation_usd' => (float) $s->equity_allocation_usd,
                'risk_per_position_pct' => (float) $s->risk_per_position_pct,
                'max_positions' => $s->max_positions,
                'max_entries' => $s->max_entries,
                'entries_paused' => $s->entries_paused,
                'research_paused' => $s->research_paused,
                'emergency_stopped' => $s->emergency_stopped,
                'started_at' => $s->started_at?->toIso8601String(),
                'ended_at' => $s->ended_at?->toIso8601String(),
            ])
            ->values();

        $payload['db_sessions'] = $recentSessions;

        return response()->json($payload)->header('Cache-Control', 'no-store');
    }

    /**
     * Operator session & emergency controls (Phase 13.2).
     * Never activates native demo execution when clock integrity is quarantined or account is not verified demo.
     */
    public function controlSession(Request $request): JsonResponse
    {
        $validated = $request->validate([
            'action' => ['required', 'string', 'in:start_observation,start_shadow,request_demo_authorization,pause_entries,pause_research,resume,stop_session,emergency_stop'],
            'symbol' => ['sometimes', 'string', 'in:XAUUSD,EURUSD'],
            'equity_allocation_usd' => ['sometimes', 'numeric', 'min:100', 'max:1000000'],
            'risk_per_position_pct' => ['sometimes', 'numeric', 'min:0', 'max:1'],
            'max_positions' => ['sometimes', 'integer', 'min:1', 'max:5'],
            'max_entries' => ['sometimes', 'integer', 'min:1', 'max:100'],
            'reason' => ['nullable', 'string', 'max:200'],
        ]);

        $action = $validated['action'];
        $symbol = strtoupper((string) ($validated['symbol'] ?? 'XAUUSD'));
        $reason = (string) ($validated['reason'] ?? "operator_ui:{$action}");

        // Hard safety gate: requesting demo authorization checks actual clock & account gates!
        if ($action === 'request_demo_authorization') {
            $status = $this->engineBridge->v18Status();
            $clockPassed = (bool) ($status['clock_integrity']['gate_passed'] ?? false);
            $tradeMode = (string) ($status['account']['trade_mode'] ?? 'DISCONNECTED');

            if ($tradeMode === 'REAL') {
                $this->audit->record(
                    eventType: 'v18.demo_authorization_blocked_real_account',
                    context: ['symbol' => $symbol, 'trade_mode' => $tradeMode],
                    severity: AuditEvent::SEVERITY_ERROR,
                );

                return response()->json([
                    'ok' => false,
                    'status' => 'blocked_real_account',
                    'message' => 'BLOCKED: Real account detected. Real-money execution is permanently prohibited in V1.8.',
                ], 403);
            }

            if (! $clockPassed || $tradeMode !== 'DEMO') {
                $this->audit->record(
                    eventType: 'v18.demo_authorization_blocked_gate',
                    context: [
                        'symbol' => $symbol,
                        'trade_mode' => $tradeMode,
                        'clock_gate_passed' => $clockPassed,
                        'blockers' => $status['clock_integrity']['blockers'] ?? [],
                    ],
                    severity: AuditEvent::SEVERITY_WARNING,
                );

                return response()->json([
                    'ok' => false,
                    'status' => 'blocked_preconditions_unmet',
                    'message' => 'Demo session authorization blocked: authoritative DEMO account heartbeat and verified clock integrity are required before issuing a demo grant.',
                    'clock_blockers' => $status['clock_integrity']['blockers'] ?? [],
                    'account_trade_mode' => $tradeMode,
                ], 409);
            }
        }

        if ($action === 'emergency_stop') {
            $cliResult = $this->engineBridge->v18DualEngineControl('emergency_stop', $reason);
            TradingSession::query()->whereIn('status', ['active', 'observing', 'shadow', 'paused'])->update([
                'entries_paused' => true,
                'research_paused' => true,
                'emergency_stopped' => true,
                'status' => 'emergency_stopped',
                'ended_at' => now(),
            ]);

            $this->audit->record(
                eventType: 'v18.emergency_stop_triggered',
                context: ['reason' => $reason, 'grants_revoked' => $cliResult['grants_revoked'] ?? 0],
                severity: AuditEvent::SEVERITY_WARNING,
            );
            Cache::forget($this->statusCacheKey());

            return response()->json([
                'ok' => true,
                'action' => $action,
                'emergency_stop_active' => true,
                'grants_revoked' => $cliResult['grants_revoked'] ?? 0,
                'positions_auto_liquidated' => 0,
                'message' => 'Emergency stop activated: new entries halted and demo grants revoked. Existing positions were NOT auto-liquidated.',
            ]);
        }

        if (in_array($action, ['start_observation', 'start_shadow'], true)) {
            $mode = $action === 'start_observation' ? 'MT5_OBSERVATION' : 'MT5_SHADOW';
            $session = TradingSession::create([
                'session_key' => 'sess-'.Str::lower(Str::random(10)),
                'operating_mode' => $mode,
                'symbol' => $symbol,
                'status' => $action === 'start_observation' ? 'observing' : 'shadow',
                'equity_allocation_usd' => $validated['equity_allocation_usd'] ?? 10000.00,
                'risk_per_position_pct' => $validated['risk_per_position_pct'] ?? 0.500,
                'max_positions' => $validated['max_positions'] ?? 1,
                'max_entries' => $validated['max_entries'] ?? 1,
                'entries_paused' => true,
                'research_paused' => false,
                'emergency_stopped' => false,
                'configuration' => ['requested_action' => $action, 'broker_orders_enabled' => false],
                'started_at' => now(),
            ]);

            $this->audit->record(
                eventType: "v18.session.{$action}",
                context: ['session_key' => $session->session_key, 'operating_mode' => $mode, 'symbol' => $symbol],
                severity: AuditEvent::SEVERITY_INFO,
            );
            Cache::forget($this->statusCacheKey());

            return response()->json([
                'ok' => true,
                'action' => $action,
                'session_uuid' => $session->uuid,
                'session_key' => $session->session_key,
                'operating_mode' => $mode,
                'broker_orders_enabled' => false,
            ], 201);
        }

        // Pause / resume / stop latest active session safely
        $latest = TradingSession::query()->orderByDesc('id')->first();
        if ($latest) {
            if ($action === 'pause_entries') {
                $latest->update(['entries_paused' => true, 'status' => 'paused']);
            } elseif ($action === 'pause_research') {
                $latest->update(['research_paused' => true]);
                try {
                    $this->engineBridge->v20EngineBControl('pause', $reason);
                } catch (Throwable) {
                }
            } elseif ($action === 'resume') {
                if ($latest->emergency_stopped) {
                    return response()->json([
                        'ok' => false,
                        'message' => 'Cannot resume an emergency-stopped session; start a fresh reconciled session.',
                    ], 409);
                }
                $latest->update(['research_paused' => false, 'status' => 'observing']);
                try {
                    $this->engineBridge->v20EngineBControl('resume', $reason);
                } catch (Throwable) {
                }
            } elseif ($action === 'stop_session') {
                $latest->update(['entries_paused' => true, 'research_paused' => true, 'status' => 'stopped', 'ended_at' => now()]);
            }
        }

        $this->audit->record(
            eventType: "v18.session.{$action}",
            context: ['reason' => $reason, 'session_key' => $latest?->session_key],
            severity: AuditEvent::SEVERITY_INFO,
        );

        Cache::forget($this->statusCacheKey());

        return response()->json([
            'ok' => true,
            'action' => $action,
            'session_key' => $latest?->session_key,
        ]);
    }

    /**
     * V2.1 Allow-listed Trader Operational Control endpoint (Sections 9, 14, 17, 18).
     * Strictly loopback-only + CSRF-protected; NEVER submits broker orders or executes arbitrary commands.
     */
    public function controlV21(Request $request): JsonResponse
    {
        $validated = $request->validate([
            'control' => ['required', 'string', 'in:power_ai,data_gathering,ai_research,auto_trading,account,emergency_stop'],
            'action' => ['required', 'string', 'in:start,prepare_hybrid,stop,pause,resume,status,refresh,detect,verify,configure_allocation,clear'],
            'objective' => ['nullable', 'string', 'max:5000'],
            'preset' => ['sometimes', 'string', 'in:quick,standard,deep,extended,custom'],
            'custom_minutes' => ['nullable', 'integer', 'min:1', 'max:120'],
            'provider' => ['sometimes', 'string', 'in:local_deterministic,nvidia_nim'],
            'model' => ['nullable', 'string', 'max:120'],
            'confirm_token' => ['nullable', 'string', 'max:128'],
            'confirmed_operator_authorization' => ['sometimes', 'boolean'],
            'historical_period' => ['nullable', 'string', 'max:120'],
            'strategy_scope' => ['nullable', 'string', 'max:120'],
            'allocated_budget_usd' => ['nullable', 'numeric', 'min:100', 'max:1000000'],
            'risk_per_trade_pct' => ['nullable', 'numeric', 'min:0.05', 'max:1.0'],
            'reason' => ['nullable', 'string', 'max:160'],
        ]);

        $control = (string) $validated['control'];
        $action = (string) $validated['action'];

        // Hard browser-bypass barrier: Auto Trading cannot be turned on from a UI toggle!
        if ($control === 'auto_trading' && $action !== 'status') {
            $this->audit->record(
                eventType: 'v21.auto_trading_browser_bypass_blocked',
                context: ['control' => $control, 'action' => $action],
                severity: AuditEvent::SEVERITY_WARNING,
            );

            return response()->json([
                'ok' => false,
                'code' => 'auto_trading_browser_bypass_blocked',
                'message' => 'Auto Trading is unavailable and cannot be enabled from a single browser toggle. Validated XAUUSD strategy, demo account verification, clock integrity, and signed operator authorization are required.',
            ], 403);
        }

        // Spawn verified isolated Engine B worker on real dashboard actions; keep PHPUnit unit runs clean
        $options = [
            'spawn_workers' => ! app()->runningUnitTests(),
            'objective' => $validated['objective'] ?? null,
            'preset' => $validated['preset'] ?? null,
            'custom_minutes' => $validated['custom_minutes'] ?? null,
            'provider' => $validated['provider'] ?? null,
            'model' => $validated['model'] ?? null,
            'confirm_token' => $validated['confirm_token'] ?? null,
            'confirmed_operator_authorization' => (bool) ($validated['confirmed_operator_authorization'] ?? false),
            'historical_period' => $validated['historical_period'] ?? null,
            'strategy_scope' => $validated['strategy_scope'] ?? null,
            'allocated_budget_usd' => $validated['allocated_budget_usd'] ?? null,
            'risk_per_trade_pct' => $validated['risk_per_trade_pct'] ?? null,
            'reason' => $validated['reason'] ?? "v21_ui:{$control}:{$action}",
        ];

        try {
            $res = $this->engineBridge->v21Control($control, $action, $options);
        } catch (Throwable $e) {
            return response()->json([
                'ok' => false,
                'control' => $control,
                'action' => $action,
                'message' => 'Control action failed safely: '.$e->getMessage(),
            ], 500);
        }

        Cache::forget($this->statusCacheKey());

        $ok = (bool) ($res['ok'] ?? false);
        $this->audit->record(
            eventType: "v21.control.{$control}.{$action}",
            context: [
                'ok' => $ok,
                'code' => $res['code'] ?? null,
                'state' => $res['state'] ?? null,
            ],
            severity: $ok ? AuditEvent::SEVERITY_INFO : AuditEvent::SEVERITY_WARNING,
        );

        $forbiddenCodes = [
            'EXTERNAL_APPROVAL_REQUIRED',
            'OBJECTIVE_SCOPE_VIOLATION',
            'CROSS_MODEL_AUTHORIZATION_MISMATCH',
            'CONFIRMATION_REPLAY_REJECTED',
            'CONFIRMATION_EXPIRED',
            'CONFIGURATION_CHANGED_AFTER_AUTHORIZATION',
        ];
        $statusCode = $ok
            ? 200
            : (in_array((string) ($res['code'] ?? ''), $forbiddenCodes, true)
                ? 403
                : (((string) ($res['code'] ?? '')) === 'OBJECTIVE_EXCEEDS_HYBRID_BUDGET' ? 422 : 409));

        return response()->json($res, $statusCode)->header('Cache-Control', 'no-store');
    }

    /**
     * V2.1.2 Read-only list of persisted dashboard research sessions (`checkpoints/engine_b_research_sessions.json`).
     */
    public function researchSessions(): JsonResponse
    {
        $root = $this->pathValidator->dataRoot();
        $indexPath = $root.DIRECTORY_SEPARATOR.'checkpoints'.DIRECTORY_SEPARATOR.'engine_b_research_sessions.json';

        try {
            $safePath = $this->pathValidator->assertSafePathWithinRoot($indexPath);
            if (! is_file($safePath) || ! is_readable($safePath)) {
                return response()->json([
                    'ok' => true,
                    'active_session_id' => null,
                    'sessions' => [],
                ])->header('Cache-Control', 'no-store');
            }
            $decoded = json_decode((string) file_get_contents($safePath), true);
            if (! is_array($decoded)) {
                return response()->json([
                    'ok' => false,
                    'error' => 'Persisted research session index could not be decoded.',
                    'sessions' => [],
                ], 500)->header('Cache-Control', 'no-store');
            }

            $sessions = is_array($decoded['sessions'] ?? null) ? array_reverse($decoded['sessions']) : [];

            return response()->json([
                'ok' => true,
                'active_session_id' => $decoded['active_session_id'] ?? null,
                'sessions' => array_slice($sessions, 0, 50),
                'updated_at_utc' => $decoded['updated_at_utc'] ?? null,
            ])->header('Cache-Control', 'no-store');
        } catch (Throwable $e) {
            return response()->json([
                'ok' => false,
                'error' => 'Unable to read research sessions safely.',
            ], 500)->header('Cache-Control', 'no-store');
        }
    }

    /**
     * V2.1.2 Read-only detailed research session report (`experiments/research_sessions/{sessionId}/report.json`).
     * Falls back cleanly to live `session.json` while the session is still running.
     */
    public function researchSessionReport(string $sessionId): JsonResponse
    {
        $cleanId = trim($sessionId);
        if (preg_match('/^[a-zA-Z0-9_-]{4,64}$/', $cleanId) !== 1) {
            return response()->json([
                'ok' => false,
                'error' => 'Invalid research session identifier.',
            ], 422)->header('Cache-Control', 'no-store');
        }

        $root = $this->pathValidator->dataRoot();
        $sessionDir = $root
            .DIRECTORY_SEPARATOR.'experiments'
            .DIRECTORY_SEPARATOR.'research_sessions'
            .DIRECTORY_SEPARATOR.$cleanId;

        try {
            $reportPath = $this->pathValidator->assertSafePathWithinRoot($sessionDir.DIRECTORY_SEPARATOR.'report.json');
            if (is_file($reportPath) && is_readable($reportPath)) {
                $report = json_decode((string) file_get_contents($reportPath), true);
                if (is_array($report)) {
                    return response()->json([
                        'ok' => true,
                        'report_ready' => true,
                        'report' => $report,
                    ])->header('Cache-Control', 'no-store');
                }
            }

            $sessionPath = $this->pathValidator->assertSafePathWithinRoot($sessionDir.DIRECTORY_SEPARATOR.'session.json');
            if (is_file($sessionPath) && is_readable($sessionPath)) {
                $session = json_decode((string) file_get_contents($sessionPath), true);
                if (is_array($session)) {
                    return response()->json([
                        'ok' => true,
                        'report_ready' => false,
                        'session' => $session,
                    ])->header('Cache-Control', 'no-store');
                }
            }

            return response()->json([
                'ok' => false,
                'error' => "Research session [{$cleanId}] was not found.",
            ], 404)->header('Cache-Control', 'no-store');
        } catch (Throwable) {
            return response()->json([
                'ok' => false,
                'error' => 'Requested research session path was rejected by storage validation.',
            ], 403)->header('Cache-Control', 'no-store');
        }
    }
}
