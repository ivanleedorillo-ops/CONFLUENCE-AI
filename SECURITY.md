# Security Policy — CONFLUENCE AI

CONFLUENCE AI is designed as a **local-first, strictly research-and-simulation-only** quantitative market research platform. Security, credential isolation, budget containment, and research-integrity enforcement are core invariants of the system.

---

## Supported Versions

| Version | Status | Security Updates |
| --- | --- | --- |
| `V1.6` (`main`, Experimental Research Preview) | Active development | Supported |
| Pre-V1.6 internal development checkpoints | Historical | Not supported |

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

1. **No Broker Execution:** Real and demo order execution are permanently prohibited; MetaTrader 5 integration is strictly read-only.
2. **Localhost-Only Operation:** The Laravel dashboard is intended strictly for `127.0.0.1` binding on a local workstation—never expose local development servers or XAMPP web roots to public or LAN interfaces.
3. **Server-Side Credential Isolation:** Optional `NVIDIA_NIM_API_KEY` credentials are read strictly from server-side environment configuration, never serialized into React/Inertia props, database JSON columns, audit logs, or outbound error strings, and only forwarded into Python subprocesses when an explicit single-job authorization grant or explicit Lab action permits it.
4. **Safe Path & Storage Boundaries:** `SafePathValidator` (Laravel) and `ResearchStorage` (Python) enforce strict containment inside `CONFLUENCE_DATA_ROOT`, blocking path traversal, null bytes, and URI schemes.
5. **Hard Budget, Concurrency, and Emergency Stop Controls:** Cross-process file locking, single-job fingerprint grants, zero automatic external retries, and an immediate emergency-stop switch prevent runaway external API usage.

For additional technical hardening details, see [docs/SECURITY.md](docs/SECURITY.md).
