// Drives entry(), the action's whole flow behind the script shim: env and event
// in, the verdict line out. GitHub is the fake.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { entry } from './main.mjs';
import { fakeGitHub, reply, gateRun, gateRuns, prRoutes, review, labelEvent } from './fake-github.mjs';

const CONFIG = JSON.stringify({ merge_approvers: ['anton'], humans: ['chuka'], ask_paths: ['**/migrations/**'] });
const HEAD = 'H2aaaaaaa';

const env = (o = {}) => ({ GATE_CHECK: 'merge-gate', GITHUB_EVENT_NAME: 'pull_request_target', GITHUB_TOKEN: 't', GITHUB_REPOSITORY: 'o/r', GATE_CONFIG_PATH: 'c.json', GATE_WORKFLOW: 'merge-gate.yml', ...o });
const prEvent = (head = HEAD, base = 'B2', branch = 'main') => ({ repository: { default_branch: branch }, pull_request: { number: 7, user: { login: 'author-bot' }, base: { sha: base, ref: 'main' }, head: { sha: head } } });
const go = (gh, e, event) => entry({ env: e, event, fetchImpl: gh.fetchImpl, sleep: async () => {} });

// GitHub for PR #7.
function gitHub({ config = CONFIG, fail = {}, ...rest }) {
  return fakeGitHub({ routes: prRoutes({ config, ...rest }), fail });
}
const cleared = { labels: ['ssa-show', 'merge-auto'], events: [labelEvent('labeled', 'merge-auto', 'anton', 30)] };

test('an unknown check fails closed and makes no request', async () => {
  const gh = gitHub({});
  const r = await go(gh, env({ GATE_CHECK: 'nope' }), prEvent());
  assert.deepEqual(r, { ok: false, line: 'unknown check "nope"' });
  assert.deepEqual(gh.requests, []);
});

test('merge-gate reads the config from the default branch at GATE_CONFIG_PATH', async () => {
  const gh = gitHub({ ...cleared, reviews: [review('anton', 'APPROVED', HEAD, 20)] });
  const r = await go(gh, env(), prEvent(HEAD, 'B2', 'trunk'));
  assert.equal(r.ok, true, r.line);
  const reads = gh.requests.filter((q) => q.path === '/contents/c.json');
  assert.deepEqual(reads.map((q) => q.query.ref), ['trunk']);
});

test('an API failure fails closed with the gate could not run', async () => {
  const gh = gitHub({ labels: ['ssa-show'], fail: { 'GET /issues/7/labels': [502] } });
  const r = await go(gh, env(), prEvent());
  assert.equal(r.ok, false);
  assert.match(r.line, /^merge-gate: not passing\. the gate could not run: .*HTTP 502/);
});

test('an event the gate cannot read fails closed with a verdict, not a crash', async () => {
  // An error while the check is set up must reach the verdict line and the step summary too.
  const gh = gitHub({ labels: ['ssa-show'] });
  const r = await go(gh, env(), { pull_request: prEvent().pull_request });
  assert.equal(r.ok, false);
  assert.match(r.line, /^merge-gate: not passing\. the gate could not run: /);
});

test('rerun re-runs the gate workflow run for the triggering head', async () => {
  const gh = fakeGitHub({ routes: { 'GET /actions/workflows/merge-gate.yml/runs': gateRuns([gateRun(11)]), 'POST /actions/runs/:id/rerun': reply(201) } });
  const r = await go(gh, env({ GATE_CHECK: 'rerun' }), { repository: { default_branch: 'main' }, workflow_run: { head_sha: HEAD } });
  assert.equal(r.ok, true, r.line);
  assert.match(r.line, /^rerun: pass\. re-ran merge-gate\.yml run 11 for H2aaaaa/);
  const list = gh.requests.find((q) => q.path.endsWith('/runs'));
  assert.equal(list.query.head_sha, HEAD);
  assert.deepEqual(gh.writes().map((w) => `${w.method} ${w.path}`), ['POST /actions/runs/11/rerun']);
});

test('merge-gate passes an approval at an older commit: a push does not shut the gate', async () => {
  const gh = gitHub({ ...cleared, reviews: [review('anton', 'APPROVED', 'H1', 20)] });
  const r = await go(gh, env(), prEvent());
  assert.equal(r.ok, true, r.line);
  assert.match(r.line, /^merge-gate: pass\. /);
});

test('label-check reports a pass in the verdict line', async () => {
  const gh = gitHub({ labels: ['ssa-show'] });
  const r = await go(gh, env({ GATE_CHECK: 'label-check' }), prEvent());
  assert.equal(r.ok, true, r.line);
  assert.match(r.line, /^label-check: pass\. /);
});

test('a merge group passes without reading the pull request', async () => {
  const gh = gitHub({});
  const r = await go(gh, env({ GITHUB_EVENT_NAME: 'merge_group' }), { repository: { default_branch: 'main' } });
  assert.equal(r.ok, true, r.line);
  assert.match(r.line, /^merge-gate: pass\. merge group/);
  assert.deepEqual(gh.requests, []);
});
