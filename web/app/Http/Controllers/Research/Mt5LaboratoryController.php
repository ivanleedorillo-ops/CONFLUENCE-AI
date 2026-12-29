<?php

namespace App\Http\Controllers\Research;

use App\Http\Controllers\Controller;
use App\Models\AuditEvent;
use App\Models\TradingSession;
use App\Services\Research\AuditEventService;
use App\Services\Research\PythonEngineBridge;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Str;
use Throwable;

final class Mt5LaboratoryController extends Controller
{
    public function __construct(
        private readonly PythonEngineBridge $engineBridge,
        private readonly AuditEventService $audit,
    ) {
    }

    /**
     * Read-only V1.8 MT5 Trading Laboratory snapshot (never submits orders or exposes secrets).
     */
    public function status(): JsonResponse
    {
        try {
            $payload = $this->engineBridge->v18Status(
                probeMt5Readonly: ! app()->runningUnitTests(),
            );
        } catch (Throwable $e) {
            $payload = [
                'ok' => false,
                'version' => '1.8.0',
                'operating_mode' => 'HISTORICAL_RESEARCH',
                'status_badge' => 'DISCONNECTED',
                'real_money_execution_prohibited' => true,
                'demo_execution_currently_active' => false,
                'error' => 'Python V1.8 laboratory status bridge unavailable.',
            ];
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

        return response()->json([
            'ok' => true,
            'action' => $action,
            'session_key' => $latest?->session_key,
        ]);
    }
}
