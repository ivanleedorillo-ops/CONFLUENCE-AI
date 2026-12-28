# CONFLUENCE AI — Official Public Website Guide (`website/`)

**Expected Public URL:** `https://ivanleedorillo-ops.github.io/CONFLUENCE-AI/`  
**Source Directory:** `website/`  
**Deployment Workflow:** `.github/workflows/deploy-website.yml`

---

## 1. Architecture & Public-Safety Boundaries

The official CONFLUENCE AI website is an **independently buildable, 100% static Vite + React 19 + TypeScript application** inside `website/`.

It intentionally requires **ZERO** access to Laravel, PHP, MariaDB, Python, MetaTrader 5, NVIDIA NIM credentials, or `E:\CONFLUENCE-DATA`:

- Zero connections to `127.0.0.1:8000` or any local workstation service.
- Zero order-placement controls, broker endpoints, or remote trading capabilities.
- Zero API key inputs, cookies, or third-party tracking/analytics scripts.
- Zero external font CDNs — OFL `Newsreader` and `DM Sans` fonts are self-hosted inside `website/public/fonts/`.
- All product screenshots (`website/public/screenshots/`) come from an isolated **Synthetic Demo Sandbox** containing zero real account identifiers, zero private filesystem paths, and zero confidential research ledgers.

---

## 2. Design Tokens & Visual Family

The website uses the exact same Dorillo Portfolio / CONFLUENCE AI V1.9 design tokens defined in `website/src/styles.css`:

| Token | Light Editorial Default | Deep Pine Dark (`[data-theme="dark"]`) |
|---|---|---|
| `--bg-app` | `#faf9f3` | `#141f1a` |
| `--bg-surface` | `#fffefa` | `#22322a` |
| `--bg-surface-2` | `#efefe5` | `#1c2a23` |
| `--bg-insight` | `#124936` | `#0f3829` |
| `--text-primary` | `#1e2923` | `#fcf8ed` |
| `--accent` / `--accent-strong` | `#146043` / `#124c37` | `#a9dfb9` / `#a9dfb9` |
| `--accent-gold` | `#eac27c` | `#eac27c` |

Brand marks live in `website/public/brand/` (`brand-mark.svg`, `brand-mark-dark.svg`, `favicon.svg`).

---

## 3. Local Development, Build & Subpath Preview

```powershell
Set-Location C:\xampp\htdocs\CONFLUENCE-AI\website

# 1. Reproducible dependency install
npm ci

# 2. Local development server
npm run dev

# 3. TypeScript check & production static build (base path: /CONFLUENCE-AI/)
npm run typecheck
npm run build

# 4. Preview production build under the exact GitHub Pages subpath
npm run preview
# Open http://127.0.0.1:4173/CONFLUENCE-AI/
```

The production static artifact is emitted to `website/dist/` (gitignored; built cleanly in GitHub Actions during deployment).

---

## 4. GitHub Pages Configuration & Deployment Workflow

`.github/workflows/deploy-website.yml` automatically builds, audits, and deploys `website/dist/` on pushes to `main` touching `website/**` (and supports manual `workflow_dispatch`):

1. Minimal permissions: `contents: read`, `pages: write`, `id-token: write`.
2. Runs `npm ci`, `npm run typecheck`, and `npm run build`.
3. Runs an automated Python artifact audit blocking any `.env`, `.key`, `.parquet`, `.sqlite`, `.jsonl`, `.ex5`, secret patterns, `127.0.0.1:8000` calls, or private Windows paths, and verifying `/CONFLUENCE-AI/` base-path links.
4. Uploads ONLY `website/dist/` via `actions/upload-pages-artifact@v3` and deploys via `actions/deploy-pages@v4`.

### One-Time GitHub Repository Setting Required
If GitHub Pages is currently configured as **Deploy from a branch (`main / root`)**:
1. Open **Repository → Settings → Pages**.
2. Under **Build and deployment → Source**, change from **Deploy from a branch** to **GitHub Actions**.
3. Trigger or verify the **Deploy CONFLUENCE AI Public Website** workflow under the **Actions** tab.
4. Confirm `https://ivanleedorillo-ops.github.io/CONFLUENCE-AI/` renders the built React site with all screenshots, fonts, and Open Graph metadata intact.

---

## 5. Updating Screenshots & Maintenance

1. Never capture screenshots from your production MariaDB database or real MT5 demo login.
2. Always generate screenshots from an isolated temporary SQLite + synthetic data directory (`Synthetic-Demo-Sandbox`, `****0000`, synthetic bars, mixed/honest synthetic backtests).
3. Copy updated PNGs to both `docs/assets/screenshots/` and `website/public/screenshots/`.
4. Re-run `npm run build`, verify under `http://127.0.0.1:4173/CONFLUENCE-AI/` across desktop (`1920×1080`, `1440×900`, `1366×768`), tablet (`768×1024`), and mobile (`390×844`, `360×800`), and run the secret/artifact scan before committing.
