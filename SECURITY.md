# Security Policy — CONFLUENCE AI

CONFLUENCE AI is designed as a **local-first, strictly research-and-simulation-only** quantitative market research platform. Security, credential isolation, budget containment, and research-integrity enforcement are core invariants of the system.

---

## Supported Versions

| Version | Status | Security Updates |
| --- | --- | --- |
| `V1.8` (`main`, MT5 Integrated Adaptive Trading Laboratory) | Active development | Supported |
| `V1.6` – `V1.7.3` checkpoints | Historical | Superseded by V1.8 |

---

## Reporting a Vulnerability Responsibly

**Please do NOT report security vulnerabilities in public GitHub issues, pull requests, or discussions.**

If you discover a security issue—such as a credential leak, path traversal, command injection, unsafe subprocess environment inheritance, external authorization bypass, or unintended broker-execution surface—please report it privately using **GitHub Private Vulnerability Reporting / Security Advisories** on the repository:

- Navigate to the repository's **Security** tab on GitHub and click **Report a vulnerability**.

When reporting, please include:

1. Affected file path(s), endpoint(s), or CLI command(s).
2. A clear description of the impact and attack surface.
3. Minimal reproduction steps using synthetic data (never include real API keys, passwords, or private datasets).
4. Any suggested mitigation, if known.

We will acknowledge receipt, investigate, and coordinate disclosure once a fix is verified.

---

## Core Security Invariants in CONFLUENCE AI

1. **Permanent Real-Money Prohibition & Isolated Demo Gateway (V1.8):** Real-money order execution is **permanently prohibited** (`REAL_ACCOUNT_READ_ONLY` only). `MT5ReadOnlyAdapter` remains strictly read-only. Controlled native **demo** execution is isolated strictly inside `engine/execution/gateway.py` + `mql5/ConfluenceAI_ExecutionBridge.mq5` (zero DLL imports, local-only HMAC-SHA256 file IPC, authoritative `ACCOUNT_TRADE_MODE == ACCOUNT_TRADE_MODE_DEMO` verification, account-bound time-limited `DemoSessionGrant`, verified clock-integrity gate, deterministic risk enforcement, and zero LLM broker access). See [docs/DECISIONS.md](docs/DECISIONS.md) (ADR-008) and [docs/MT5_INTEGRATION.md](docs/MT5_INTEGRATION.md).
2. **Localhost-Only Operation:** The Laravel dashboard enforces `LoopbackOnly` middleware and binds strictly to `127.0.0.1:8000` on the local workstation—XAMPP Apache (`httpd`) must remain stopped so local web roots and `.env`/`.git` are never exposed on LAN/public interfaces.
3. **Server-Side Credential Isolation & Account Masking:** Optional `NVIDIA_NIM_API_KEY` credentials and local `bridge.key` IPC secrets are never committed to Git, never serialized into React/Inertia props, database JSON columns (`RejectsCredentialsInJson`), audit logs, or external AI prompts. MT5 passwords are never requested or stored, and MT5 logins are masked (`****3456`).
4. **Safe Path & Storage Boundaries:** `SafePathValidator` (Laravel) and `ResearchStorage` (Python) enforce strict containment inside `CONFLUENCE_DATA_ROOT`, blocking path traversal, null bytes, and URI schemes.
5. **Hard Budget, Concurrency, Clock-Quarantine, and Emergency Stop Controls:** Cross-process file locking, single-job fingerprint grants, zero automatic external retries, preserved 2,721 quarantined clock-lead samples, and non-liquidating emergency stop controls prevent runaway API usage or unintended demo execution.

For additional technical hardening details, see [docs/SECURITY.md](docs/SECURITY.md).
