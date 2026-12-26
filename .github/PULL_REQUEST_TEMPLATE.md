## Summary

Briefly describe what this pull request changes and why.

## Type of Change

- [ ] Bug fix (non-breaking change addressing a verified defect)
- [ ] Research methodology / deterministic backtesting / evaluation improvement
- [ ] Multi-agent reliability / Evidence Guard / adaptive memory improvement
- [ ] Dashboard / API / documentation / CI improvement

## Offline Verification Completed

- [ ] Python test suite passes offline (`pytest -v`)
- [ ] Zero-credential synthetic demo passes (`python -m engine.cli --data-root ./demo_data demo-run`)
- [ ] Laravel test suite passes (`php artisan test`)
- [ ] TypeScript check passes (`npx tsc --noEmit`) and production build succeeds (`npm run build`)

## Mandatory Safety & Integrity Checklist

- [ ] **Research-Only Invariant:** Zero live or demo broker execution code (`order_send`, trade placement, broker deployment) added.
- [ ] **Deterministic Regressions Preserved:** Legacy backtesting calculations and anti-leakage guarantees remain intact.
- [ ] **Holdout & Memory Hygiene:** Protected holdouts remain locked; append-only memory records are never silently mutated.
- [ ] **Zero Secrets / Private Data:** No `.env` files, API keys, passwords, personal paths, or broker Parquet datasets included.
- [ ] **Apache-2.0 License Compatibility:** No GPL-only, AGPL, or proprietary dependencies introduced.
