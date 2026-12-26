# Contributing to CONFLUENCE AI

Thank you for your interest in contributing to **CONFLUENCE AI** (*Imagine. Plan. Build.*) — an open-source, local-first multi-agent AI market research laboratory founded and maintained by **Ivan Lee Dorillo**.

---

## Non-Negotiable Project Principles

Before proposing features or submitting pull requests, please note these permanent architectural boundaries:

1. **Strictly Research & Simulation Only:** Do **not** submit pull requests that add live trading, demo-account trading, broker order execution (`order_send`), automatic strategy deployment to brokers, or investment advisory features. Such changes will be closed immediately.
2. **Deterministic Math Remains Authoritative:** All financial calculations, metrics, fills, exposure ratios, and statistical diagnostics must execute deterministically in Python—never delegated to an LLM.
3. **Preserve Scientific Integrity & Historical Evidence:** Do not weaken look-ahead checks, protected holdout isolation, Evidence Guard rules, or append-only memory immutability.
4. **Zero Secrets & Zero Proprietary Data:** Never commit `.env` files, API keys, database credentials, broker account IDs, personal data, or proprietary broker Parquet datasets.
5. **Offline-First Reproducibility:** Every automated test must run completely offline using synthetic fixtures and mocked HTTP transports.

---

## How to Contribute

### Reporting Bugs
Use the **Bug Report** issue template (`.github/ISSUE_TEMPLATE/bug_report.yml`) and include:
- OS, Python version, PHP version, and Node version
- Exact command or dashboard step to reproduce using synthetic data
- Actual vs. expected behavior (with any secrets or personal paths redacted)

### Proposing Research Ideas or Features
Use the **Feature / Research Proposal** issue template (`.github/ISSUE_TEMPLATE/feature_request.yml`) and explain:
- The scientific or engineering problem being solved
- Why the proposal preserves research-only safety and temporal/holdout isolation
- How the change can be verified deterministically offline

### Submitting Pull Requests

1. Fork the repository and create a descriptive branch from `main`.
2. Keep changes focused, typed, and well-tested.
3. Run the complete offline verification suite locally before opening a PR:
   ```powershell
   # Python tests
   .\.venv\Scripts\python.exe -m pytest -v

   # Synthetic zero-credential end-to-end demo
   .\.venv\Scripts\python.exe -m engine.cli --data-root .\demo_data demo-run --bars 400 --seed 42

   # Laravel tests, TypeScript check, and Vite build
   cd web
   php artisan test
   npx tsc --noEmit
   npm run build
   ```
4. Complete the checklist in `.github/PULL_REQUEST_TEMPLATE.md`.

---

## Licensing of Contributions

By submitting a pull request or contribution to CONFLUENCE AI, you agree that your contribution will be licensed under the **Apache License, Version 2.0** (see [LICENSE](LICENSE), Section 5), and that you have the legal right to contribute the work without introducing incompatible third-party licenses (such as GPL-only or AGPL dependencies).
