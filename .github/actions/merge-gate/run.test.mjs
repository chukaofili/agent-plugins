// Drives run() end to end through githubApi against a fake GitHub.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { run, githubApi } from './main.mjs';
import { fakeGitHub, reply, prRoutes, review, labelEvent, file } from './fake-github.mjs';

const CONFIG = JSON.stringify({ merge_approvers: ['anton'], humans: ['chuka'], ask_paths: ['**/migrations/**'] });
const approvedAt = (commit, min = 20) => [review('anton', 'APPROVED', commit, min)];
const labelled = (min = 30, actor = 'anton') => [labelEvent('labeled', 'merge-auto', actor, min)];
const REMOVE = 'DELETE /issues/7/labels/merge-auto';
const COMMENT = 'POST /issues/7/comments';

// GitHub for PR #7.
function gitHub({ labels, files, events = [], reviews = [], config = CONFIG, fail = {} }) {
  const gh = fakeGitHub({ routes: prRoutes({ config, labels, files, events, reviews }), fail });
  return { ...gh, api: githubApi({ token: 't', repo: 'o/r', fetchImpl: gh.fetchImpl }), writeRoutes: () => gh.writes().map((w) => `${w.method} ${w.path}`) };
}
const pr = (action, head = 'H2aaaaaaa', base = 'B2', author = 'author-bot', baseRef = 'main') => ({ action, pull_request: { number: 7, user: { login: author }, base: { sha: base, ref: baseRef }, head: { sha: head } } });
const go = (check, event, gh, { eventName = 'pull_request_target' } = {}) =>
  run({ check, eventName, event, api: gh.api, configPath: 'c.json', defaultBranch: 'main' });

test('label-check reports on its own and never touches labels', async () => {
  const gh = gitHub({ labels: ['ssa-ship', 'merge-auto'], files: [file('db/migrations/1.sql')] });
  assert.equal((await go('label-check', pr('synchronize'), gh)).ok, false);
  assert.deepEqual(gh.writeRoutes(), []);
});

test('label-check passes on a correctly labelled PR that nobody has cleared to merge', async () => {
  const gh = gitHub({ labels: ['ssa-show'] });
  assert.equal((await go('label-check', pr('opened'), gh)).ok, true);
  assert.equal((await go('merge-gate', pr('opened'), gh)).ok, false);
});

test('a file renamed out of the ask list still counts as touching it', async () => {
  const gh = gitHub({ labels: ['ssa-show'], files: [file('src/new.sql', 'db/migrations/old.sql')] });
  const r = await go('label-check', pr('synchronize'), gh);
  assert.equal(r.ok, false);
  assert.match(r.reason, /db\/migrations\/old\.sql/);
});

test('a file list too long to read in full needs ssa-ask', async () => {
  // GitHub stops listing a pull request's files at 3000.
  const gh = gitHub({ labels: ['ssa-show'], files: Array.from({ length: 3000 }, (_, i) => file(`src/${i}.ts`)) });
  const r = await go('label-check', pr('synchronize'), gh);
  assert.equal(r.ok, false);
  assert.match(r.reason, /could not be listed in full/);
});

test('the gate config is read from the default branch, never the pull request', async () => {
  const gh = gitHub({ labels: ['ssa-show'] });
  await go('label-check', pr('opened'), gh);
  assert.deepEqual(gh.requests.filter((r) => r.path === '/contents/c.json').map((r) => r.query.ref), ['main']);
});

test('approved and cleared at the head: open, no diff needed', async () => {
  const gh = gitHub({ labels: ['ssa-show', 'merge-auto'], events: labelled(), reviews: approvedAt('H2aaaaaaa') });
  const r = await go('merge-gate', pr('labeled'), gh);
  assert.deepEqual([r.ok, r.removed, gh.writeRoutes()], [true, false, []]);
});

test('a merge-auto label event past the first page of the PR\'s history still counts', async () => {
  const chatter = Array.from({ length: 120 }, () => ({ event: 'commented', created_at: '2026-11-14T10:00:00Z' }));
  const gh = gitHub({ labels: ['ssa-show', 'merge-auto'], events: [...chatter, ...labelled()], reviews: approvedAt('H2aaaaaaa') });
  assert.equal((await go('merge-gate', pr('labeled'), gh)).ok, true);
});

test('a review or label event from a deleted account is skipped, not fatal', async () => {
  // GitHub reports a deleted account as user: null or actor: null.
  const ghostReview = { user: null, state: 'APPROVED', commit_id: 'H2aaaaaaa', submitted_at: '2026-11-14T10:25:00Z' };
  const ghostEvent = { event: 'labeled', label: { name: 'bug' }, actor: null, created_at: '2026-11-14T10:26:00Z' };
  const gh = gitHub({ labels: ['ssa-show', 'merge-auto'], events: [ghostEvent, ...labelled()], reviews: [ghostReview, ...approvedAt('H2aaaaaaa')] });
  assert.equal((await go('merge-gate', pr('labeled'), gh)).ok, true);
});

test('a pending review neither approves nor cancels an approval', async () => {
  // A review not yet submitted has no submitted_at.
  const pending = { user: { login: 'anton' }, state: 'PENDING', commit_id: 'H2aaaaaaa' };
  const gh = gitHub({ labels: ['ssa-show', 'merge-auto'], events: labelled(), reviews: [...approvedAt('H2aaaaaaa'), pending] });
  assert.equal((await go('merge-gate', pr('labeled'), gh)).ok, true);
});

test('merge-human removed by a bot, past the first page of history, still holds', async () => {
  const chatter = Array.from({ length: 120 }, () => ({ event: 'commented', created_at: '2026-11-14T10:00:00Z' }));
  const events = [labelEvent('labeled', 'merge-human', 'chuka', 10), ...chatter, labelEvent('unlabeled', 'merge-human', 'github-actions[bot]', 25), ...labelled()];
  const gh = gitHub({ labels: ['ssa-show', 'merge-auto'], events, reviews: approvedAt('H2aaaaaaa') });
  const r = await go('merge-gate', pr('labeled'), gh);
  assert.equal(r.ok, false);
  assert.match(r.reason, /merge-human was removed by an account that is not on the humans list/);
});

test('an approver who authored the PR cannot open its gate with merge-auto', async () => {
  const gh = gitHub({ labels: ['ssa-show', 'merge-auto'], events: labelled(30, 'anton'), reviews: [review('chuka', 'APPROVED', 'H2aaaaaaa', 20)], config: JSON.stringify({ merge_approvers: ['anton', 'chuka'], humans: ['chuka'] }) });
  const r = await go('merge-gate', pr('labeled', 'H2aaaaaaa', 'B2', 'anton'), gh);
  assert.deepEqual([r.ok, gh.writeRoutes()], [false, []]);
  assert.match(r.reason, /anton.*author/);
});

test('a push after clearance keeps the gate open and the label on', async () => {
  const gh = gitHub({ labels: ['ssa-show', 'merge-auto'], events: labelled(), reviews: approvedAt('H1') });
  const r = await go('merge-gate', pr('synchronize'), gh);
  assert.deepEqual([r.ok, r.removed, gh.writeRoutes()], [true, false, []]);
});

test('re-approved after a change: the old label does not carry over until it is added again', async () => {
  const reviews = [...approvedAt('H1', 20), ...approvedAt('H2aaaaaaa', 40)];
  const stale = gitHub({ labels: ['ssa-show', 'merge-auto'], events: labelled(30), reviews });
  assert.deepEqual([(await go('merge-gate', pr('labeled'), stale)).ok, stale.writeRoutes()[0]], [false, REMOVE]);
  const fresh = gitHub({ labels: ['ssa-show', 'merge-auto'], events: [...labelled(30), ...labelled(41)], reviews });
  assert.equal((await go('merge-gate', pr('labeled'), fresh)).ok, true);
});

test('no approval yet: shut, and the label is left alone', async () => {
  const gh = gitHub({ labels: ['ssa-show', 'merge-auto'], events: labelled() });
  const r = await go('merge-gate', pr('labeled'), gh);
  assert.deepEqual([r.ok, r.removed, gh.writeRoutes()], [false, false, []]);
});

test('a label that cannot be removed leaves the gate shut all the same', async () => {
  const gh = gitHub({ labels: ['ssa-show', 'merge-auto'], events: labelled(10), reviews: approvedAt('H2aaaaaaa'), fail: { [REMOVE]: [403] } });
  assert.deepEqual(await go('merge-gate', pr('synchronize'), gh).then((r) => [r.ok, r.removed]), [false, false]);
});

test('a missing config fails both checks closed', async () => {
  for (const check of ['label-check', 'merge-gate']) {
    const r = await go(check, pr('labeled'), gitHub({ labels: ['ssa-ask', 'merge-auto'], events: labelled(), reviews: approvedAt('H2aaaaaaa'), config: null }));
    assert.equal(r.ok, false);
    assert.match(r.reason, /cannot read c\.json/);
  }
});

test('a merge group passes: the gate held when the pull request was queued', async () => {
  const gh = gitHub({ labels: [] });
  assert.equal((await go('merge-gate', {}, gh, { eventName: 'merge_group' })).ok, true);
  assert.deepEqual(gh.requests, []);
});
