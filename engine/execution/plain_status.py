"""Centralized Plain-English Status Translation Layer (V2.1 Section 16).

Translates internal engineering/machine status codes into clear, honest trader-facing
descriptions without EVER altering the underlying machine-readable status code.

Every entry explains:
1. What happened (`what_happened`).
2. What functionality is affected (`affected_functionality`).
3. What the operator can do (`operator_action`).
4. Expandable technical context (`technical_detail`).

Unknown status codes are ALWAYS safely classified fail-closed without crashing or fabricating
an optimistic status.
"""

from __future__ import annotations

from typing import Any


PLAIN_LANGUAGE_STATUS_MAP: dict[str, dict[str, str]] = {
    "MT5_OBSERVATION": {
        "label": "Observing market",
        "tone": "info",
        "what_happened": "CONFLUENCE AI is watching live gold prices from MetaTrader 5 without placing trades.",
        "affected_functionality": "Live charting and market monitoring are active; automatic order placement stays off.",
        "operator_action": "No action needed. You can review charts, run historical research, or inspect readiness requirements.",
        "technical_detail": "Engine A operating mode MT5_OBSERVATION (read-only bridge monitoring; broker mutations disabled).",
    },
    "MT5_SHADOW": {
        "label": "Shadow monitoring",
        "tone": "info",
        "what_happened": "The system is evaluating live gold market conditions in shadow mode without submitting broker orders.",
        "affected_functionality": "Signal tracking runs locally; zero demo or real broker orders can be sent.",
        "operator_action": "Review shadow observations under Trading -> AI Decisions.",
        "technical_detail": "Engine A operating mode MT5_SHADOW (non-executing live comparison).",
    },
    "HISTORICAL_RESEARCH": {
        "label": "Research standby",
        "tone": "neutral",
        "what_happened": "CONFLUENCE AI is operating in historical research mode.",
        "affected_functionality": "Historical research, backtesting, and performance review are available; live broker trading is off.",
        "operator_action": "Start an AI Research session or connect MetaTrader 5 to observe live gold prices.",
        "technical_detail": "OperatingMode.HISTORICAL_RESEARCH (non-executing local simulation workspace).",
    },
    "NO_VALIDATED_STRATEGY_AVAILABLE": {
        "label": "No strategy ready",
        "tone": "warning",
        "what_happened": "No XAUUSD trading strategy has passed all statistical, drawdown, and cost-stress qualification rules yet.",
        "affected_functionality": "Automatic demo trading remains unavailable until a strategy earns independent validation.",
        "operator_action": "Run bounded AI Research sessions or inspect previous experiment results in AI Laboratory -> Experiments.",
        "technical_detail": "StrategyLifecycleRegistry eligibility_status=NO_VALIDATED_STRATEGY_AVAILABLE (frozen thresholds: >=30 train/val trades, Holm p<0.05, DSR>=0.95, 5% DD cap, 1.5x cost stress).",
    },
    "MANUAL_TAKEOVER": {
        "label": "You took control",
        "tone": "warning",
        "what_happened": "A manual change or close was detected inside MetaTrader 5 on an AI-tracked position.",
        "affected_functionality": "AI management of that position is suspended so your manual stops or targets are never overwritten.",
        "operator_action": "Continue managing the position directly in MetaTrader 5. Manually modified trades are kept separate from autonomous statistics.",
        "technical_detail": "PositionOwnershipRegistry flagged MANUAL_TAKEOVER; can_ai_modify_position=false.",
    },
    "MANUAL_OVERRIDE_SUSPENDED": {
        "label": "AI management paused",
        "tone": "warning",
        "what_happened": "Automated entries were paused automatically after a manual broker intervention.",
        "affected_functionality": "New automated demo entries are blocked until the position is closed and reconciled.",
        "operator_action": "Finish managing the open position in MetaTrader 5 and verify reconciliation in Trading -> Positions.",
        "technical_detail": "Ownership registry entered MANUAL_OVERRIDE_SUSPENDED to enforce human precedence.",
    },
    "UNKNOWN_OUTCOME_QUARANTINED": {
        "label": "Trade needs verification",
        "tone": "error",
        "what_happened": "An earlier execution request did not return a confirmed broker acknowledgement before timeout.",
        "affected_functionality": "All further automated execution is quarantined fail-closed until broker history is verified.",
        "operator_action": "Open Settings -> Advanced Diagnostics and check your MetaTrader 5 Trade and History tabs before reconciling.",
        "technical_detail": "ExecutionGateway durable quarantine active (UNKNOWN_OUTCOME_QUARANTINED); automatic retries are disabled.",
    },
    "CLOCK_INTEGRITY_FAILED": {
        "label": "Clock synchronization problem",
        "tone": "warning",
        "what_happened": "Windows system time or broker timestamp verification is outside the permitted accuracy tolerance.",
        "affected_functionality": "Automatic demo execution is blocked to protect candle boundaries and timestamp integrity; reading charts remains safe.",
        "operator_action": "Synchronize Windows Time in Windows Settings, then refresh diagnostics in Settings -> System Health.",
        "technical_detail": "10-point ClockIntegrityGate failed (W32Time sync / NTP <= 1.0s / winter UTC+2 bounded policy validation).",
    },
    "FEED_QUARANTINED": {
        "label": "Market data temporarily unavailable",
        "tone": "warning",
        "what_happened": "Incoming broker price timestamps could not be verified against UTC or arrived stale.",
        "affected_functionality": "New verified candle bars and demo execution are paused; historical quarantined samples remain locked separately.",
        "operator_action": "Confirm MetaTrader 5 is connected to an active XAUUSD market and Windows Time is synchronized.",
        "technical_detail": "StatusBadge.FEED_QUARANTINED — read-only observation continues while forward verification remains fail-closed.",
    },
    "SESSION_CAP_PAUSE": {
        "label": "Research limit reached",
        "tone": "info",
        "what_happened": "The AI Researcher reached the maximum experiment limit configured for the current session.",
        "affected_functionality": "New scheduled research runs are paused; completed findings and checkpoints are preserved.",
        "operator_action": "Review completed findings in AI Laboratory -> Research, or click Resume when ready to start a new session.",
        "technical_detail": "Engine B pause_category=SESSION_CAP_PAUSE (bounded session experiment ceiling enforced).",
    },
    "INSUFFICIENT_SAMPLE": {
        "label": "More evidence needed",
        "tone": "warning",
        "what_happened": "A tested strategy produced too few trades to judge whether its performance is reliable.",
        "affected_functionality": "The strategy cannot be promoted to demo trading without meeting the minimum sample requirement.",
        "operator_action": "Review the trial breakdown under AI Laboratory -> Experiments.",
        "technical_detail": "Statistical qualification failed minimum sample gate (requires >=30 training and >=30 validation trades).",
    },
    "DEMO_EXECUTION_AUTHORIZED": {
        "label": "Demo trading authorized",
        "tone": "success",
        "what_happened": "An explicit, time-limited demo trading authorization is currently active on the verified MT5 demo account.",
        "affected_functionality": "Bounded demo execution is enabled within your configured capital, risk, and entry limits.",
        "operator_action": "Monitor open positions on Overview or Trading, or click Emergency Stop at any time to halt new entries.",
        "technical_detail": "Active signed DemoSessionGrant bound to current account_fingerprint and ea_boot_id (real accounts remain prohibited).",
    },
    "EXTERNAL_APPROVAL_REQUIRED": {
        "label": "AI provider permission required",
        "tone": "info",
        "what_happened": "External NVIDIA AI reasoning requires an explicit operator grant and token budget before any request is sent.",
        "affected_functionality": "Local deterministic research works immediately; external NVIDIA API requests remain blocked until authorized.",
        "operator_action": "Use Local Deterministic research mode (default) or configure an explicit NVIDIA grant in Settings -> AI and Research.",
        "technical_detail": "ExternalGrantStore V2 fail-closed default (external_inference_enabled_by_default=false, 0 automatic retries).",
    },
    "REAL_ACCOUNT_READ_ONLY": {
        "label": "Real account blocked (read-only)",
        "tone": "error",
        "what_happened": "MetaTrader 5 reported a live real-money account.",
        "affected_functionality": "All broker order execution is permanently blocked. Only read-only observation is permitted.",
        "operator_action": "Log into a MetaTrader 5 DEMO account inside MetaTrader 5, then click Detect Current Account in Settings -> Trading Account.",
        "technical_detail": "Official ENUM_ACCOUNT_TRADE_MODE_REAL detected; real-money execution is permanently prohibited in CONFLUENCE AI.",
    },
    "EMERGENCY_STOP": {
        "label": "Emergency Stop active",
        "tone": "error",
        "what_happened": "Emergency Stop has blocked all new automated entries and revoked active execution grants.",
        "affected_functionality": "Automated trading and scheduled research are halted. Existing broker positions are NOT automatically closed.",
        "operator_action": "Check MetaTrader 5 for any open positions you need to manage manually, then reset Emergency Stop only when safe.",
        "technical_detail": "Durable checkpoints/gateway_emergency_stop.json active (restart-safe, non-liquidating).",
    },
    "DISCONNECTED": {
        "label": "MetaTrader 5 not connected",
        "tone": "neutral",
        "what_happened": "CONFLUENCE AI is not currently receiving a fresh heartbeat from the MetaTrader 5 execution bridge.",
        "affected_functionality": "Live gold prices and broker account metrics are paused; offline historical research remains available.",
        "operator_action": "Open MetaTrader 5, attach ConfluenceAI_ExecutionBridge to an XAUUSD M1 chart, and click Refresh Connection in Settings -> Trading Account.",
        "technical_detail": "No fresh heartbeat.json within max_heartbeat_age_seconds (15s) or bridge_root unconfigured.",
    },
    "OFF": {
        "label": "Off",
        "tone": "neutral",
        "what_happened": "This subsystem is currently turned off.",
        "affected_functionality": "No background collection or processing is running for this control.",
        "operator_action": "Use the primary control on Overview whenever you want to start it.",
        "technical_detail": "Managed local control state is OFF.",
    },
    "STARTING": {
        "label": "Starting",
        "tone": "info",
        "what_happened": "The local subsystem is starting and checking health prerequisites.",
        "affected_functionality": "Live updates will appear once startup verification completes.",
        "operator_action": "Wait a few seconds for the state to settle.",
        "technical_detail": "Startup reconciliation and health verification in progress.",
    },
    "COLLECTING": {
        "label": "Collecting",
        "tone": "success",
        "what_happened": "Authorized read-only market observation is recording incoming gold market telemetry.",
        "affected_functionality": "Charts and market statistics stay updated; sealed holdout archives remain untouched.",
        "operator_action": "Pause or stop data gathering at any time from Overview.",
        "technical_detail": "Read-only observation collection active with partition boundaries enforced.",
    },
    "WAITING_FOR_MARKET": {
        "label": "Waiting for market",
        "tone": "info",
        "what_happened": "MetaTrader 5 is connected, but the gold market appears closed or quotes are unchanged.",
        "affected_functionality": "Data gathering stays on standby and resumes automatically when fresh ticks arrive.",
        "operator_action": "No action needed while the market is closed or in broker maintenance.",
        "technical_detail": "Connected heartbeat present while quote timestamps indicate market closure or pause.",
    },
    "PAUSED": {
        "label": "Paused",
        "tone": "warning",
        "what_happened": "This operation was paused by the operator or a safety ceiling.",
        "affected_functionality": "Progress and checkpoints are preserved; active work is suspended.",
        "operator_action": "Click Resume to continue or Stop to end the session cleanly.",
        "technical_detail": "Durable pause state recorded in local checkpoint storage.",
    },
    "DATA_QUALITY_ISSUE": {
        "label": "Data quality issue",
        "tone": "warning",
        "what_happened": "Incoming or stored market data failed timestamp, gap, or spread quality checks.",
        "affected_functionality": "Affected bars are quarantined and excluded from live decisions and clean research runs.",
        "operator_action": "Inspect Data Library -> Data Quality or Settings -> System Health for details.",
        "technical_detail": "Validation guard detected unexpected gaps, clock lead, or OHLC anomalies; quarantined samples remain locked.",
    },
    "ACCOUNT_SWITCHED_REVIEW_REQUIRED": {
        "label": "Account changed — review needed",
        "tone": "warning",
        "what_happened": "A different MetaTrader 5 account, server, or terminal identity was detected.",
        "affected_functionality": "Previous execution grants were revoked and autonomous trading was suspended while preserving previous account records and research memory.",
        "operator_action": "Open Settings -> Trading Account to verify the new demo account and review your allocated capital.",
        "technical_detail": "AccountRegistryStore detected authoritative fingerprint/server/terminal change; fresh verification required.",
    },
    "NO_TRADE_MINIMUM_VOLUME": {
        "label": "Trade unavailable",
        "tone": "warning",
        "what_happened": "The minimum trade size exceeds your selected risk limit.",
        "affected_functionality": "Automatic entry sizing refuses to round volume upward above your configured risk cap.",
        "operator_action": "Increase your allocated demo capital or review your risk limit in Settings -> Trading Account / Risk Management.",
        "technical_detail": "Deterministic lot-flooring check: broker volume_min (0.01 lot) * contract_size * stop_distance > planned_cash_risk.",
    },
    "QUEUED": {
        "label": "Queued for research",
        "tone": "info",
        "what_happened": "Your research manifest has been frozen and bounded historical jobs are queued for the local Engine B worker.",
        "affected_functionality": "Engine B is preparing to execute deterministic XAUUSD backtests strictly before the sealed holdout cutoff.",
        "operator_action": "No action needed. Progress will update automatically even if you close this tab.",
        "technical_detail": "ResearchSessionStore state=QUEUED; bounded jobs registered in checkpoints/worker_queue.json.",
    },
    "RUNNING": {
        "label": "Researching",
        "tone": "info",
        "what_happened": "Engine B is actively executing historical XAUUSD backtests, cost-stress checks, and statistical validation.",
        "affected_functionality": "Research runs in the background with zero broker execution authority and zero sealed holdout access.",
        "operator_action": "Monitor progress here, pause, or stop cleanly at any time.",
        "technical_detail": "ResearchSessionStore state=RUNNING with verified local Engine B worker process.",
    },
    "REVIEWING": {
        "label": "Reviewing findings",
        "tone": "info",
        "what_happened": "Completed strategy evaluations are undergoing session-wide multiple-testing review, report generation, and memory governance.",
        "affected_functionality": "Final qualification counts, detailed reports, and eligible research-memory entries are being persisted.",
        "operator_action": "Wait a moment for the final session report to appear in Research History.",
        "technical_detail": "ResearchSessionStore state=REVIEWING (joint Holm-Bonferroni, cumulative DSR, memory admission checks).",
    },
    "COMPLETED": {
        "label": "Completed",
        "tone": "success",
        "what_happened": "All planned historical strategy evaluations finished and a detailed session report was saved.",
        "affected_functionality": "Review the detailed report under Research History; automatic demo trading remains off unless a strategy passes independent validation.",
        "operator_action": "Click the session in Research History to inspect every tested strategy and finding.",
        "technical_detail": "ResearchSessionStore state=COMPLETED with persisted report.json and report.md.",
    },
    "PARTIAL": {
        "label": "Completed (time limit reached)",
        "tone": "info",
        "what_happened": "The maximum session duration was reached after completing one or more historical evaluations.",
        "affected_functionality": "All finished evaluations were reviewed, summarized in a session report, and safely checkpointed.",
        "operator_action": "Open the session report in Research History or start a longer session to evaluate additional candidates.",
        "technical_detail": "ResearchSessionStore state=PARTIAL (bounded deadline enforced without weakening qualification thresholds).",
    },
    "CANCELLED": {
        "label": "Cancelled",
        "tone": "neutral",
        "what_happened": "The research session was stopped cleanly by the operator.",
        "affected_functionality": "Remaining queued jobs were cancelled; any evaluations finished before stopping were preserved.",
        "operator_action": "Review any partial report in Research History or start a fresh session whenever ready.",
        "technical_detail": "ResearchSessionStore state=CANCELLED; remaining worker_queue.json jobs transitioned to cancelled.",
    },
    "FAILED": {
        "label": "Failed",
        "tone": "error",
        "what_happened": "The research session could not complete because of a worker, dataset, or runtime error.",
        "affected_functionality": "No fake completion was recorded. Inspect the reported error before retrying.",
        "operator_action": "Review the failure message shown on the research card or open Settings -> System Health.",
        "technical_detail": "ResearchSessionStore state=FAILED (fail-closed anti-fake-completion guard enforced).",
    },
}


def translate_status(internal_code: str | None, *, extra_technical: str | None = None) -> dict[str, Any]:
    """Translate any internal machine code to plain English while preserving `internal_code` verbatim."""
    raw = str(internal_code or "").strip()
    key = raw.upper()
    entry = PLAIN_LANGUAGE_STATUS_MAP.get(key)
    if entry is not None:
        return {
            "internal_code": raw or "UNKNOWN",
            "known": True,
            "label": entry["label"],
            "tone": entry["tone"],
            "what_happened": entry["what_happened"],
            "affected_functionality": entry["affected_functionality"],
            "operator_action": entry["operator_action"],
            "technical_detail": (
                f"{entry['technical_detail']} ({extra_technical})"
                if extra_technical
                else entry["technical_detail"]
            ),
        }

    # Safe fail-closed classification for any unrecognized status code
    return {
        "internal_code": raw or "UNKNOWN",
        "known": False,
        "label": "Status needs review",
        "tone": "warning",
        "what_happened": f"CONFLUENCE AI encountered an unrecognized system status ({raw or 'empty'}).",
        "affected_functionality": "Automated actions remain safely paused until the condition is verified.",
        "operator_action": "Open Settings -> Advanced Diagnostics to inspect the underlying event.",
        "technical_detail": extra_technical or f"Unmapped machine status code: {raw!r} (classified fail-closed).",
    }


def export_plain_language_mapping() -> dict[str, Any]:
    """Return the complete plain-language mapping dictionary for audit artifacts & UI parity."""
    return {
        "schema_version": "v2.1-plain-status-v1",
        "preserves_underlying_machine_status": True,
        "unknown_status_policy": "fail_closed_safe_fallback",
        "total_mapped_codes": len(PLAIN_LANGUAGE_STATUS_MAP),
        "mappings": dict(PLAIN_LANGUAGE_STATUS_MAP),
    }
