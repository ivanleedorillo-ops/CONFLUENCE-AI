# Third-Party Notices & Dependency License Inventory

CONFLUENCE AI original source code is licensed under the **Apache License 2.0** (`Copyright 2026 Ivan Lee Dorillo`). CONFLUENCE AI does not claim ownership of any third-party software, libraries, broker terminals, market data, or hosted AI models.

This inventory was verified against installed Python package metadata, `web/composer.lock`, and `web/package-lock.json` prior to V1.6 open-source publication. Zero GPL-only, AGPL, SSPL, or proprietary license conflicts were identified.

---

## 1. Python Dependencies (`requirements.txt` / `pyproject.toml`)

| Package | Pinned Version | License | Notes |
| --- | --- | --- | --- |
| `numpy` | `2.5.5` | BSD-3-Clause (and 0BSD / MIT / Zlib / CC0-1.0 components) | Core numerical computing |
| `pandas` | `3.1.2` | BSD-3-Clause | Time-series data structures |
| `pyarrow` | `27.0.0` | Apache-2.0 | Parquet archival & serialization |
| `pydantic` | `2.14.4` | MIT | Strict structured agent output schemas |
| `pydantic_core` | `2.50.5` | MIT | Pydantic validation core |
| `httpx` | `0.29.0` | BSD-3-Clause | Optional opt-in HTTPS client for NVIDIA NIM |
| `httpcore` | `1.0.9` | BSD-3-Clause | HTTP transport core |
| `anyio` | `4.16.0` | MIT | Async compatibility layer |
| `h11` | `0.16.0` | MIT | HTTP/1.1 protocol library |
| `certifi` | `2026.11.20` | MPL-2.0 | Mozilla CA certificate bundle (unmodified file-level MPL-2.0 dependency) |
| `idna` | `3.22` | BSD-3-Clause | Internationalized domain names |
| `colorama` | `0.4.6` | BSD-3-Clause | Terminal formatting on Windows |
| `python-dateutil` | `4.0.0` | BSD-3-Clause | Date/time utilities |
| `tzdata` | `2026.6` | Apache-2.0 | IANA time-zone database |
| `annotated-types` | `0.8.0` | MIT | Typing constraints |
| `typing-inspection` | `0.4.5` | MIT | Typing inspection helpers |
| `typing_extensions` | `4.16.0` | PSF-2.0 | Python typing backports |
| `pytest` (dev) | `9.2.0` | MIT | Automated test runner |
| `pluggy` (dev) | `1.7.0` | MIT | pytest plugin framework |
| `iniconfig` (dev) | `2.3.1` | MIT | Configuration parser |
| `packaging` (dev) | `26.4` | Apache-2.0 OR BSD-2-Clause | Packaging utilities |
| `Pygments` (dev) | `2.21.1` | BSD-2-Clause | Syntax highlighting in tracebacks |
| `MetaTrader5` (Windows optional) | `5.0.6231` | MIT | Python API wrapper only; Windows-only (`sys_platform == "win32"`) |

---

## 2. PHP / Composer Dependencies (`web/composer.lock`)

Summary across 109 resolved Composer packages (`packages` and `packages-dev`):

- **77 packages:** `MIT` (including `laravel/framework`, `inertiajs/inertia-laravel`, `laravel/tinker`, `symfony/*`, `nesbot/carbon`, etc.)
- **29 packages:** `BSD-3-Clause` (including `phpunit/phpunit`, `mockery/mockery`, `nikic/php-parser`, etc.)
- **1 package:** `Apache-2.0`
- **2 multi-licensed packages (`nette/schema` v1.4.0, `nette/utils` v4.1.6):** Multi-licensed under `BSD-3-Clause OR GPL-2.0-only OR GPL-3.0-only`. CONFLUENCE AI elects and complies with the **BSD-3-Clause** license option for both packages.

The `web/` application structure originates from the Laravel application skeleton (`MIT License`, Copyright Taylor Otwell), whose license and copyright are preserved alongside CONFLUENCE AI's original application code.

---

## 3. JavaScript / TypeScript npm Dependencies (`web/package-lock.json`)

Summary across 235 resolved npm packages (runtime and build-time `devDependencies`):

- **184 packages:** `MIT` (including `react`, `react-dom`, `@inertiajs/react`, `axios`, `tailwindcss`, `vite`, `laravel-vite-plugin`)
- **25 packages:** `Apache-2.0` (including `typescript`)
- **12 packages:** `MPL-2.0` (`lightningcss` and platform binaries — unmodified build-time CSS tooling)
- **9 packages:** `ISC`
- **2 packages:** `0BSD`
- **1 package:** `BSD-3-Clause`
- **1 package:** `BlueOak-1.0.0` (`graceful-fs` — build-time devDependency)
- **1 package:** `CC-BY-4.0` (`caniuse-lite` — build-time browser compatibility data devDependency)

---

## 4. External Software & Data Not Distributed by CONFLUENCE AI

1. **MetaTrader 5 Desktop Terminal:** Proprietary software owned by MetaQuotes Ltd. Users who wish to import historical market data on Windows must install MetaTrader 5 separately under MetaQuotes' terms and comply with their broker's data redistribution restrictions. CONFLUENCE AI uses MT5 strictly in **read-only historical data mode** and never submits live or demo orders.
2. **NVIDIA NIM & Hosted Models:** Optional external inference via NVIDIA NIM (e.g., `qwen/qwen4-35b-a3b`) requires the user's own API credentials and acceptance of NVIDIA and upstream model license terms. No model weights are distributed in this repository.
3. **Broker Market Data:** Historical OHLCV Parquet files exported from a broker are excluded from this repository via `.gitignore`. A self-contained **synthetic demonstration dataset generator** (`engine/demo.py`) is provided for zero-credential local experimentation and CI verification.
