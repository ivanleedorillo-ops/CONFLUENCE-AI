# Local automation and recovery

Nothing is scheduled at installation. `Register-LocalRecovery.ps1` without switches exits without installing anything. With separate operator permission, inspect `-Enable -WhatIf` first and register with `-Enable -DataRoot E:\CONFLUENCE-DATA`. The optional Task Scheduler action runs recovery at operator logon following startup, with no stored password. It never starts research, MT5 sampling, Apache, a session or an HTTP listener.

Run `python -m engine.paper recover --root E:\CONFLUENCE-DATA` only with the monitor offline. It checks the mounted local root, a 128 MiB free-space floor, SQLite connectivity and integrity, PID ownership, configuration fingerprints and the existing shared ledger. Recovery may reconcile orphan reservations under the existing ledger rules. Unresolved calls retain their charges. Assess the separate Laravel database with `php artisan migrate:status` in web before using the dashboard.

A single writer owns `checkpoints/forward.lock`. SQLite WAL with full synchronization makes a tick, fills and review insert atomic. Monitor and research locks have separate identities. The UI stop inbox survives restarts. Stop accepting work before shutdown. Request a stop, wait for the terminal status and close the worker. The CLI closes the database and releases its owned lock. Never delete WAL files or force a lock while ownership is uncertain.

After power loss, SQLite discards incomplete transactions. Recovery cancels pending signals, preserves open positions, marks unmonitored risk uncertain and blocks entries. Compare the journal, last trusted timestamp, budget ledger and worker checkpoints before any separate authorization. No downtime fills are reconstructed. A new diagnostic may be run after connection repair. An interrupted research proposal or validation marker remains blocked for review. Do not relabel exposed evidence as independent.

The optional task was dry-run checked only. A Windows service at boot, background supervisor that restarts experiments and automatic tick reconciliation are outside this release.
