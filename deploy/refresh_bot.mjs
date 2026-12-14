// Refresh automation glue. Vendor parsing stays in the existing snapshot scripts.
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const SOURCE = 'greenblacked/ops-toolbox';
const VERSION = /^[0-9]{1,3}\.[0-9]{1,3}(?:\.[0-9]{1,4})?$/;
const SHA = /^[a-f0-9]{40}$/;
const DIGEST = /^[a-f0-9]{64}$/;
const UTC = /^(?!0000)\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/;
const VOLATILE = new Set(['fetchedAt', 'generatedAt', 'checkedAt']);
const read = (path) => JSON.parse(readFileSync(path, 'utf8'));
// Generated data is JSON only, never downloaded executable bytes. Exclusive creation
// also refuses to overwrite an existing file or follow a final-component symlink.
function writeJson(path, value) {
  if (!path.endsWith('.json')) throw new Error('refusing non-JSON output');
  writeFileSync(path, JSON.stringify(value, null, 2) + '\n', { encoding: 'utf8', flag: 'wx' });
}

export function canonical(value) {
  if (Array.isArray(value)) return value.map(canonical);
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.keys(value).sort().filter((k) => !VOLATILE.has(k))
      .map((k) => [k, canonical(value[k])]));
  }
  return value;
}
export const same = (a, b) => JSON.stringify(canonical(a)) === JSON.stringify(canonical(b));
const integer = (n) => Number.isSafeInteger(n) && n >= 0;
const exact = (value, pattern) => typeof value === 'string' && pattern.test(value) &&
  !/[\r\n]/.test(value);
const FIELDS = ['archiveSha256', 'channel', 'passed', 'platform', 'runAttempt', 'runId',
  'schema', 'skipped', 'testedAt', 'testedCommit', 'unexpectedFailures', 'version',
  'warnings', 'xfailed'];
const positive = (n) => integer(n) && n > 0;
const boundedCount = (n) => integer(n) && n <= 1000000;

function hasEvidenceSchema(e, version) {
  return exact(version, VERSION) && e !== null && typeof e === 'object' &&
    !Array.isArray(e) && FIELDS.every((field) => Object.hasOwn(e, field)) &&
    Object.keys(e).length === FIELDS.length + Number(Object.hasOwn(e, 'subtestsPassed')) &&
    (!Object.hasOwn(e, 'subtestsPassed') || boundedCount(e.subtestsPassed)) &&
    e.schema === 1 && e.version === version &&
    e.channel === 'stable' && e.platform === 'chr-x86_64' &&
    exact(e.archiveSha256, DIGEST) && exact(e.testedCommit, SHA) &&
    positive(e.runId) && positive(e.runAttempt) &&
    exact(e.testedAt, UTC) && Number.isFinite(Date.parse(e.testedAt)) &&
    new Date(e.testedAt).toISOString().replace('.000Z', 'Z') === e.testedAt &&
    positive(e.passed) && [e.passed, e.xfailed, e.warnings, e.skipped]
      .every(boundedCount) &&
    e.unexpectedFailures === 0;
}

export function validateEvidence(e, version, run, jobs) {
  return hasEvidenceSchema(e, version) && matchesRun(e, run, jobs);
}

function matchesRun(e, run, jobs) {
  if (!run || run.id !== e.runId || run.run_attempt !== e.runAttempt ||
      run.repository?.full_name !== SOURCE || run.head_repository?.full_name !== SOURCE ||
      run.path !== '.github/workflows/routeros-version.yml' ||
      !['master', 'dev'].includes(run.head_branch) ||
      !['schedule', 'workflow_dispatch'].includes(run.event) ||
      run.status !== 'completed') return false;
  const tested = Date.parse(e.testedAt);
  if (!(tested >= Date.parse(run.created_at) && tested <= Date.parse(run.updated_at))) return false;
  const job = Array.isArray(jobs) && jobs.find((entry) =>
    entry.name === 'Check, test, and propose RouterOS bump');
  if (!Array.isArray(job?.steps)) return false;
  const passed = (name) => job.steps.some((step) =>
    step.name === name && step.conclusion === 'success');
  if (!passed('Test candidate on RouterOS CHR')) return false;
  if (run.conclusion === 'success' && job.conclusion === 'success') return true;

  // The producer writes and pushes the evidence before opening its PR. A manual merge
  // can land that same file on dev even when GitHub rejected the automated PR.
  const publication = job.steps.find((step) => step.name === 'Open bump pull request');
  return run.conclusion === 'failure' && job.conclusion === 'failure' &&
    passed('Bump version and documentation') && passed('Commit bump branch') &&
    publication?.conclusion === 'failure' && job.steps.every((step) =>
      step === publication || ['success', 'skipped'].includes(step.conclusion));
}

export function orbitResult(e, version = e?.version) {
  if (!hasEvidenceSchema(e, version)) throw new Error('invalid CHR evidence schema');
  // Emit only canonical representations of the validated scalar values.
  const testedAt = new Date(Date.parse(e.testedAt)).toISOString().replace('.000Z', 'Z');
  const runId = BigInt(e.runId).toString(10);
  const runAttempt = BigInt(e.runAttempt).toString(10);
  const archiveSha256 = Buffer.from(e.archiveSha256, 'hex').toString('hex');
  const testedCommit = Buffer.from(e.testedCommit, 'hex').toString('hex');
  return {
    vendor: 'mikrotik', family: 'RouterOS', build: version, version,
    stage: 'release', status: 'warn',
    checks: [
      { name: 'RouterOS CHR x86_64 candidate integration suite', status: 'pass',
        detail: e.passed + ' passed, ' + e.xfailed + ' expected failures, ' + e.warnings +
          ' warnings, ' + e.skipped + ' skipped; no unexpected failures' },
      { name: 'Candidate archive digest pinned', status: 'pass',
        detail: 'SHA-256 ' + archiveSha256 + '; tested commit ' + testedCommit },
      { name: 'Physical hardware, Wi-Fi, RouterBOOT and deployment-specific configuration',
        status: 'untested', detail: 'Virtual CHR evidence only; no physical router validation' },
    ],
    testedAt,
    runner: 'GitHub Actions ops-toolbox run ' + runId + ' attempt ' + runAttempt,
  };
}

// Only read fixed GitHub API endpoints for the public, reviewed upstream repository.
// No cross-repository credentials, arbitrary URL from evidence, or executable downloads.
async function github(path, optional = false) {
  const response = await fetch('https://api.github.com/repos/' + SOURCE + '/' + path, {
    redirect: 'error', signal: AbortSignal.timeout(15000),
    headers: { accept: 'application/vnd.github+json', 'user-agent': 'orbit-release-validation' },
  });
  if (optional && response.status === 404) return null;
  if (!response.ok) throw new Error('upstream evidence API unavailable');
  if (!/^application\/(?:vnd\.github\+)?json\b/i.test(response.headers.get('content-type') || '')) {
    throw new Error('unexpected upstream content type');
  }
  const chunks = [];
  let size = 0;
  for await (const chunk of response.body ?? []) {
    size += chunk.byteLength;
    if (size > 2 * 1024 * 1024) throw new Error('upstream evidence response too large');
    chunks.push(chunk);
  }
  return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks)));
}

async function findEvidence(version) {
  if (!exact(version, VERSION)) return null;
  const ref = await github('branches/dev');
  const sha = ref?.commit?.sha;
  if (!exact(sha, SHA)) return null;
  const file = await github('contents/mikrotik/tests/evidence/' + version + '.json?ref=' + sha, true);
  if (!file || file.type !== 'file' || file.encoding !== 'base64' ||
      !positive(file.size) || file.size > 16384 || typeof file.content !== 'string' ||
      file.content.length > 24000) return null;
  const bytes = Buffer.from(file.content, 'base64');
  if (bytes.length !== file.size) return null;
  const evidence = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
  if (!hasEvidenceSchema(evidence, version)) return null;
  const run = await github('actions/runs/' + evidence.runId);
  const jobs = await github('actions/runs/' + evidence.runId + '/attempts/' +
    evidence.runAttempt + '/jobs?per_page=100');
  if (!matchesRun(evidence, run, jobs?.jobs)) return null;
  // The evidence's tested source must be in the reviewed branch history.
  // The scheduled workflow is defined on master but checks out dev for testing.
  const ancestry = await github('compare/' + evidence.testedCommit + '...' + sha);
  if (!['ahead', 'identical'].includes(ancestry.status)) return null;
  return evidence;
}

async function main() {
  const [before, output] = process.argv.slice(2);
  const releases = read('src/data/releases.json');
  const security = read('src/data/security.json');
  const stable = releases.releases.find((row) => row.vendor === 'mikrotik' &&
    row.family === 'RouterOS' && row.stage === 'release' && row.line === 'stable');
  let result = null;
  let version = '';
  if (stable && exact(stable.version, VERSION) && stable.build === stable.version) {
    const directory = 'results/mikrotik/RouterOS';
    const path = join(directory, stable.version + '.json');
    if (!existsSync(path) && !existsSync(join(directory, stable.version))) {
      try {
        const evidence = await findEvidence(stable.version);
        if (evidence) {
          const validated = orbitResult(evidence, stable.version);
          mkdirSync(directory, { recursive: true });
          writeJson(path, validated);
          result = validated;
          version = stable.version;
        }
      } catch {
        // A transient evidence-source failure must not invent PASS or block vendor data.
        console.error('CHR evidence unavailable; hardware remains untested');
      }
    }
  }
  const changed = !same(releases, read(join(before, 'releases.json'))) ||
    !same(security, read(join(before, 'security.json'))) || result !== null;
  console.log('changed=' + changed);
  if (!changed) return;
  const key = createHash('sha256').update(JSON.stringify(canonical({ releases, security, result })))
    .digest('hex').slice(0, 24);
  mkdirSync(output, { recursive: true });
  writeJson(join(output, 'releases.json'), releases);
  writeJson(join(output, 'security.json'), security);
  if (result) writeJson(join(output, 'result.json'), result);
  console.log('candidate=' + key);
  console.log('result_version=' + version);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await main();
