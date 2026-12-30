# CONFLUENCE AI V1.8 — Local Windows Operation Guide (Phase 14)

**Hardware Target:** Single Windows 11 PC (~16 GB RAM), XAMPP (MariaDB only — Apache stopped), Python 3.12 `.venv`, local MT5 terminal, `E:\CONFLUENCE-DATA`. Zero cloud DB, VPS, or Docker dependencies.

---

## 1. Local Supervisor PowerShell Scripts (`scripts/`)

| Script | Purpose |
|---|---|
| `scripts/verify-environment.ps1` | Read-only preflight check: Python `.venv`, PHP, Apache stopped, MariaDB running, MT5/MQL5 `.ex5`, Windows Time status, and 10-point clock gate. |
| `scripts/start-lab.ps1` | Runs mandatory startup reconciliation (revoking any prior-boot demo grants), starts localhost-only Laravel server on `http://127.0.0.1:8000`, and optionally launches bounded queue worker (`-WithQueueWorker`), headless Engine A (`-WithEngineA`), and headless Engine B (`-WithEngineB`). |
| `scripts/prepare-mt5-bridge.ps1` | Dry-run verifier & optional `-WriteFiles` initializer for the local non-executing MT5 bridge folder and 64-hex `bridge.key` (never prints secrets or enables execution). |
| `scripts/lab-status.ps1` | Read-only status of managed PIDs and full JSON output of `engine.cli v18-status`. |
| `scripts/start-observation.ps1` | Read-only MT5 market observation diagnostics (zero broker orders). |
| `scripts/stop-lab.ps1` | Graceful shutdown: flushes durable checkpoints, revokes active demo grants, stops managed local processes cleanly. |
| `scripts/emergency-stop.ps1` | Immediate emergency halt: revokes ALL demo grants, sets Engine A/B + worker emergency stop, writes bridge `state/emergency_stop.json` if `-BridgeRoot` supplied. Never auto-liquidates open broker positions. |

---

## 2. Exact Startup Procedure

```powershell
Set-Location C:\xampp\htdocs\CONFLUENCE-AI

# 1. Verify host safety (Apache MUST be stopped; MariaDB MUST be running)
.\scripts\verify-environment.ps1

# 2. Start localhost-only laboratory (non-executing default mode)
.\scripts\start-lab.ps1
```

Then open `http://127.0.0.1:8000` in your local browser (14 modular workspaces organized under Workspace, Research & Intelligence, and System & Governance). Closing the browser tab does **not** stop Engine A or Engine B once started via `-WithEngineA -WithEngineB` — verified headlessly in V1.9.1 across a continuous 30-minute live non-executing MT5 observation session.

---

## 3. Honest PC Shutdown & Restart Behavior

When the local Windows PC shuts down or restarts:

1. Local AI research, market observation, and execution monitoring **stop completely** — CONFLUENCE AI never claims to keep learning or monitoring while powered off.
2. Durable journals, research memory, and checkpoints on `E:\CONFLUENCE-DATA` remain preserved.
3. Existing broker-hosted protective orders (stop-loss / take-profit already accepted on the MT5 server) may remain active on the broker side while offline, subject to broker verification.
4. On next startup, `startup_reconcile` automatically revokes any active grants from the prior process boot (`process_boot_id` mismatch) and resets Engine A to non-executing mode. Fresh operator authorization is ALWAYS required before resuming demo execution.
5. Windows logon auto-startup (`Register-LocalRecovery.ps1`) remains **DISABLED by default** unless separately authorized.

---

## 4. Troubleshooting

- **Dashboard shows `FEED QUARANTINED` or `DISCONNECTED`:** Expected whenever MT5 EA heartbeat is absent or Windows/broker clock integrity remains unresolved. Check `docs/CLOCK_RECOVERY_RUNBOOK.md`.
- **Port 8000 already bound:** Run `.\scripts\lab-status.ps1` or `.\scripts\stop-lab.ps1` before starting again.
- **Apache (`httpd`) running:** Stop Apache in XAMPP Control Panel so the workspace is never exposed on `0.0.0.0:80` / `:443`.
- **NVIDIA NIM unavailable:** Research cycles degrade honestly with zero fabricated conclusions; deterministic local backtesting and monitoring continue normally.
- **Engine B displays `PAUSED (session_cap_pause)`:** Expected under `V2.0.0-rc3` / `V2.0.0-rc4` once `5/5` session experiments complete while additional jobs remain queued; review results before starting a new bounded session.
- **Dashboard displays `Model Check: NOT_CHECKED` & `External Inference: OFF`:** Expected by default under `V2.0.0-rc4`. Dashboard polling NEVER makes live NVIDIA requests, NEVER disguises an API key as a verified live connection, and NEVER activates external grants automatically. Operation 07 (`12` primary + `6` stress = `18` trials, reserved AI slot `OP07-T12`) and Experiment 3 remain strictly gated behind explicit separate operator authorization.
