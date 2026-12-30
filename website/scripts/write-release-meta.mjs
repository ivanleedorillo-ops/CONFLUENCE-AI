import { execSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const websiteRoot = path.resolve(__dirname, '..');
const pkg = JSON.parse(fs.readFileSync(path.join(websiteRoot, 'package.json'), 'utf-8'));
const distDir = path.join(websiteRoot, 'dist');

function resolvePublicCommitSha() {
  const envSha = (process.env.GITHUB_SHA || '').trim();
  if (/^[0-9a-f]{40}$/i.test(envSha)) {
    return envSha.toLowerCase();
  }
  try {
    const sha = execSync('git rev-parse HEAD', { cwd: websiteRoot, encoding: 'utf-8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();
    if (/^[0-9a-f]{40}$/i.test(sha)) {
      return sha.toLowerCase();
    }
  } catch {
    // ignore
  }
  return 'local-uncommitted';
}

const meta = {
  version: String(pkg.version || '2.1.1'),
  commit: resolvePublicCommitSha(),
  build_time_utc: new Date().toISOString(),
};

fs.mkdirSync(distDir, { recursive: true });
fs.writeFileSync(path.join(distDir, 'release-meta.json'), JSON.stringify(meta, null, 2) + '\n', 'utf-8');
console.log('Wrote website/dist/release-meta.json:', JSON.stringify(meta));
