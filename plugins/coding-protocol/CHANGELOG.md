# Changelog

All notable changes to `coding-protocol`. Versions follow
[Semantic Versioning](https://semver.org). Each release is tagged
`v<version>`, and a moving `v<major>` tag points at the latest release of
that major. The version appears in
`.claude-plugin/plugin.json`, the marketplace entry and the header comment in
`AGENTS.md`. CI checks that they match each other and this file.

## 4.0.1 — 2026-12-21

### Fixed
- **A bot's "@reviewer review" now gets a review on a private repo.**
  `ssa-reply` only took a review request from someone with write access,
  and a coding agent that comments as an app, such as `cursor[bot]`, always
  reads as having none. A PR held for a missing label sat until a person
  re-requested review. On a private repo, an installed app can now ask as
  well as anyone with write access, and `max_review_rounds` stops two bots
  asking each other forever. Read-only members still can't, and on public
  repos every request still needs write access. Asking still never gets an
  approval or a verdict in a reply.

## 4.0.0 — 2026-12-21

### Upgrading from 3.x
- **Opt in by moving the pin.** Repos on `@v3` keep the old gate, which
  re-checks every push after an approval. To take this release, change
  `@v3` to `@v4` in both `merge-gate.yml` and `merge-gate-rerun.yml`. Before
  you do, decide whether a changed diff should still void a clearance: if
  so, turn on the stale-approval setting described below first, on every
  target branch you rely on.

### Changed
- **The gate no longer re-checks a push.** An approval and `merge-auto`
  given at an older commit now stand at the new head: `merge-gate` stays
  green and the action no longer removes `merge-auto` or comments when the
  patch changes.
  To void a clearance when a push changes the reviewed diff, turn on the
  required-review setting "dismiss stale pull request approvals when new
  commits are pushed" on every target branch you rely on, stack stage
  branches included; the review re-run then turns the gate red. `merge-auto`
  added before the approval it stands for is still removed.

## 3.6.0 — 2026-12-15

### Upgrading from 3.5
- **Create the `ssa-review` label.** Run `setup` again: it adds the labels
  a repo lacks and leaves the others as they are. A gate workflow on `@v3`
  accepts the label once `v3` moves to this release. One still on `@v2`,
  or pinned to an exact release before 3.6.0, fails `label-check` on every
  `ssa-review` PR: move the pins in both `merge-gate.yml` and
  `merge-gate-rerun.yml` before using the label.

### Added
- **`ssa-review`, a fourth review-intent label.** It asks for a full review
  at Ask depth (helper reviews, checks run, findings can block) with no
  question and no risk signal. The ask list still forces `ssa-ask`:
  `label-check` fails an `ssa-review` PR that touches it, and the reviewer
  asks for a relabel instead of reviewing. On approval the merge label is
  picked as for an Ask, which with nothing on the ask list is nearly always
  `merge-auto`. `setup`, `ssa-apply`, `ssa-review`, `merge-gate`,
  `uninstall` and their scripts know the label.
  ([#96](https://github.com/chukaofili/agent-plugins/pull/96))

### Changed
- **The question on an `ssa-ask` is optional.** An Ask with no `## Ask`
  section gets the same full review and can be approved; the reviewer no
  longer comments asking for a question. `ssa_apply.py` no longer refuses
  to label an Ask without one.
  ([#96](https://github.com/chukaofili/agent-plugins/pull/96))
- **`setup` creates only the labels a repo is missing.** It used `--force`,
  which reset the colour and description of labels a repo had changed.
  ([#96](https://github.com/chukaofili/agent-plugins/pull/96))

## 3.5.0 — 2026-12-15

### Changed
- **`merge-human` has two triggers now, not five.** A reviewer adds it only
  when a revert can't undo the change, or when the PR touches `.github/`.
  "Couldn't run it" and "unsure" no longer qualify: an approved PR outside
  those two cases gets `merge-auto`, and a doubt big enough to hold the
  merge is a finding instead. Past `max_review_rounds` the reviewer stops
  with a summary and adds no merge label, rather than adding `merge-human`;
  a `merge-auto` that still covers the head stands. Routine bug fixes no
  longer stall waiting for a person.
  ([#91](https://github.com/chukaofili/agent-plugins/pull/91))

### Fixed
- **A comment like `@reviewer review` now counts as a review request.**
  `ssa-reply` flags it when the commenter has write access, so the review
  run picks it up instead of the reviewer declining it in a reply. A
  commenter without write access is told that asking for a review needs it.
  ([#92](https://github.com/chukaofili/agent-plugins/pull/92))
- **The "not reviewing yet" comment says how to ask again.** It told the
  author to "ask for a review again" without saying how. It now says to
  comment mentioning the reviewer with `review`, which `ssa-reply` treats
  as a review request, so no re-request is needed.
  ([#93](https://github.com/chukaofili/agent-plugins/pull/93))

## 3.4.0 — 2026-12-15

### Added
- **`factory-run` skill.** An entry point that replaces `run` for an agent
  working unattended in a sandbox that can't install dependencies, build or
  run tests, where CI on the PR is the check. The agent writes each slice's
  tests but doesn't run them, and opens the PR without a local gate. It
  checks which tests the PR's workflows will actually run, and says in the
  Testing section what wasn't run. Asked to fix a failing PR, it reads the
  CI logs, fixes, pushes and stops, without waiting. It re-runs a transient
  failure at most once per run. It says how each other skill applies in the
  sandbox. `run` points to it.
  ([#89](https://github.com/chukaofili/agent-plugins/pull/89))

## 3.3.0 — 2026-12-14

### Added
- **`upgrade-packages` skill.** Brings a pnpm monorepo up to the latest
  Node, pnpm and dependencies, one commit per step on a branch, and keeps
  any version the repo's agent docs hold back until its lift condition is
  met. It ends by running the repo's gates, plus E2E tests where they exist.
  `run` routes dependency upgrades in a pnpm monorepo to it.
  ([#87](https://github.com/chukaofili/agent-plugins/pull/87))

## 3.2.0 — 2026-12-07

### Changed
- **The reviewer says why it isn't reviewing.** When a PR has no `ssa-*`
  label, or more than one, `ssa-review` posts a comment instead of stopping
  silently: "Not reviewing yet: this PR has no SSA label…", naming the
  conflicting labels when there are several. It doesn't react 👀, and
  reviews once someone fixes the label and asks again. It doesn't post the
  same reminder again if it's already on the PR, however far back; two runs
  at the same moment can still both post. `ssa_review.py start` still
  refuses as before (exit 1, `{"refused": ...}`), now with `needs_label`
  and whether it posted.
  ([#84](https://github.com/chukaofili/agent-plugins/pull/84),
  [#86](https://github.com/chukaofili/agent-plugins/pull/86))

## 3.1.1 — 2026-12-07

### Fixed
- **`ssa_apply.py` now gives the same ask-list answer as the merge gate.**
  When `node` can run `path.matchesGlob` (Node 22.5 or later), the script
  uses the gate's own glob matcher, so the two can't disagree on an odd
  pattern and the gate can't turn down a label the script chose. When `node`
  is missing, older or fails, it falls back to its Python copy, as before.
  Its output says which matcher it used.
  ([#82](https://github.com/chukaofili/agent-plugins/pull/82))

## 3.1.0 — 2026-12-07

### Upgrading from 3.0

1. Update the skills (reinstall the plugin, or `npx skills add` again).
2. Run `setup` in each repo to refresh the `AGENTS.md` core with the
   wider AI-attribution rule. Until then a repo keeps the old wording,
   which covers commits only.

### Added
- **`summarise`,** a skill that explains the current work simply: what
  and why, one real example, where it stands and what's next, in under
  200 words. It compares against the PR's base branch, or the default
  branch when there's no PR.
  ([#73](https://github.com/chukaofili/agent-plugins/pull/73))
- **Scripts for the SSA skills.** `ssa-apply`, `ssa-review` and
  `ssa-reply` each ship a Python script (standard library only) that does
  the GitHub steps and refuses what the skill forbids. Each skill uses its
  script when it's there and `python3` is available, and the same steps by
  hand when not.
  - `ssa_apply.py` checks the ask list the way the merge gate does,
    default-branch config, renamed files and the gate's glob rules
    included, and sets exactly one label, with a reason for a relabel.
    ([#79](https://github.com/chukaofili/agent-plugins/pull/79))
  - `ssa_review.py` pins the head, checks the verdict fits the label and
    the first line, refuses approval with an empty Show or Ask section, and
    refuses to post if the PR or its note changed since the review started.
    ([#78](https://github.com/chukaofili/agent-plugins/pull/78))
  - `ssa_reply.py` lists replies that need an answer, reacts 👀 and 👍,
    resolves a thread only at the head you checked, and reopens one only
    when the PR's author resolved it.
    ([#77](https://github.com/chukaofili/agent-plugins/pull/77))

### Changed
- **No AI attribution anywhere, not just commits.** The `AI attribution`
  gate now covers PR titles and descriptions, reviews and comments too.
  With `none`, agents add no trailer, footer or sign-off, even when their
  harness asks for one.
  ([#74](https://github.com/chukaofili/agent-plugins/pull/74))
- **Reviews and replies are written in plain words,** with exact details
  kept: short sentences, one idea each, an example only where it helps.
  The review summary is 2–4 plain sentences. Replies keep their "For
  Agents:" fold for the full detail.
  ([#75](https://github.com/chukaofili/agent-plugins/pull/75))
- **The reviewer reacts to replies.** 👀 when it starts checking an
  author's reply, then 👍 once the fix holds ("Thanks, that fixes it." if
  the reaction fails). It answers replies in threads the author already
  resolved, and reopens a thread the author resolved if the fix is
  incomplete.
  ([#76](https://github.com/chukaofili/agent-plugins/pull/76))

## 3.0.1 — 2026-12-02

### Changed
- **An Ask review folds its checks,** like the risk areas. The checks
  table is no longer open in the body: it sits in a Checks section before
  Security, Failure modes, Data integrity and Rollback, with what was run
  and confirmed in its summary ("Checks: 2 run, 1 confirmed", or "Checks:
  none needed").
  ([#71](https://github.com/chukaofili/agent-plugins/pull/71))

## 3.0.0 — 2026-11-26

### Upgrading from 2.4

1. Update the skills (reinstall the plugin, or `npx skills add` again).
2. Run `setup` in each repo. `AGENTS.md` rule 3 still names
   `ship-show-ask`, which no longer exists. `setup` rewrites the core to
   name `ssa-apply`, `ssa-review` and `ssa-reply` instead, and leaves
   Project gates as they are.
3. Optional: move the merge-gate workflows from `@v2` to `@v3`. The action
   hasn't changed, so `@v2` keeps working; `setup` installs `@v3` in new
   repos.

### Changed
- **`ship-show-ask` is now `ssa-apply`,** the author's side. Before a PR
  opens it reads the whole diff and picks the label: the ask list first,
  then a question that needs answering (Ask), something worth seeing
  (Show, the default), or routine (Ship). It writes the matching `## Show`
  note or `## Ask` question. A docs or rules change that alters what people
  or agents do is a Show, not a Ship.
  ([#66](https://github.com/chukaofili/agent-plugins/pull/66))
- **Each stage of a stack is labelled by what it does,** against the stage
  below it. A stage is no longer an Ask just for being in a stack; each one
  still needs its own approval and merge label.
  ([#66](https://github.com/chukaofili/agent-plugins/pull/66))
- **A Ship's diff is scanned before approval,** for secrets, debug
  leftovers, stray files and ask-list paths the check missed. A committed
  secret gets a comment, not an approval.
  ([#65](https://github.com/chukaofili/agent-plugins/pull/65))
- **A Show review approves or comments, never requests changes.** It
  comments until the PR matches its `## Show` note. A Show or Ask PR
  missing its section gets a comment asking the author to add it or
  relabel.
  ([#65](https://github.com/chukaofili/agent-plugins/pull/65))
- **Answering review findings moved from `stacked-prs` to `ssa-reply`.**
  ([#67](https://github.com/chukaofili/agent-plugins/pull/67))

### Added
- **`ssa-review`,** the reviewer's side. Each label gets its own depth:
  Ship scans, Show reads the diff and runs the Standards helper, Ask adds
  the Security helper, runs checks to settle suspicions, and covers four
  risk areas (Security, Failure modes, Data integrity, Rollback), folded in
  the review. Only Ask findings with a concrete failure scenario block. The
  review answers the PR's Show note or Ask question.
  ([#65](https://github.com/chukaofili/agent-plugins/pull/65))
- **`ssa-reply`** for replies in a PR's threads: a short note for the
  person, then a folded "For Agents:" section with the full answer. It
  covers confirming a fix at the current head, deciding pushback on its
  merits, never giving a verdict in a reply, and the `gh` commands for
  replying, reacting and resolving.
  ([#67](https://github.com/chukaofili/agent-plugins/pull/67))

## 2.4.1 — 2026-11-26

### Fixed
- The Show and Ask sections must use the headings exactly as written,
  `## Show` and `## Ask`, because reviewers and review agents find them by
  that heading. `### Show`, `**Show:**` or `## Show (note)` won't be found.
  `code-review` and `AGENTS.md` rule 3 name the exact headings too; rerun
  `setup` to pick up the new rule 3 wording (optional).
  ([#63](https://github.com/chukaofili/agent-plugins/pull/63))

## 2.4.0 — 2026-11-26

### Upgrading from 2.3

1. Update the skills (reinstall the plugin, or `npx skills add` again).
2. Run `setup` in each repo to refresh the `AGENTS.md` core, whose rule 3
   now names the Show and Ask sections. Project gates are left as they are.

### Added
- A PR's description carries a section matching its label: an `ssa-show`
  PR has a `## Show` note pointing the reviewer at what's worth seeing, an
  `ssa-ask` PR has a `## Ask` question, and an `ssa-ship` has neither.
  Relabelling swaps the section. Reviewers answer it best effort, and ask
  for it when a Show or Ask PR leaves it out.
  ([#61](https://github.com/chukaofili/agent-plugins/pull/61))
- `code-review`, reviewing an `ssa-show` or `ssa-ask` PR, replies to its
  Show or Ask section after the two axes, outside the finding counts, and
  flags the section when it's missing.
  ([#61](https://github.com/chukaofili/agent-plugins/pull/61))

## 2.3.0 — 2026-11-22

### Upgrading from 2.2

1. Update the skills (reinstall the plugin, or `npx skills add` again).
2. Optional: run `setup` in each repo whose Project gates say
   `Domain docs: none`. It asks whether agents should keep ADRs and a
   glossary, and writes the answer. Repos that already have a glossary or
   ADRs need nothing.

### Added
- A `domain-docs` skill. Agents now write ADRs and glossary terms, not just
  read them. An ADR is written only for a decision that is hard to reverse,
  surprising without the context and the result of a real trade-off, in the
  PR that makes the change, as `Accepted`. Superseding one writes a new ADR
  and changes only the old one's status line, and needs the user's say-so.
  Glossary terms are added in the PR that first names the concept in code;
  a rename moves the old name under *Avoid*. Comes with an ADR template and
  a glossary format, including `GLOSSARY-MAP.md` for multi-context repos.
  ([#56](https://github.com/chukaofili/agent-plugins/pull/56))
- Domain docs are opt-in. With no glossary or ADRs in the repo, `setup` asks
  whether to keep them: yes writes `GLOSSARY.md + docs/adr/` without
  creating either file, no writes the new `declined` value. A recorded
  choice is kept on upgrade and repair.
  ([#57](https://github.com/chukaofili/agent-plugins/pull/57))
- `to-spec` lists the ADRs to write and the new terms a spec implies, and
  `to-tickets` puts each in the acceptance criteria of the ticket that
  builds it. ([#58](https://github.com/chukaofili/agent-plugins/pull/58))
- `code-review` flags a name the glossary avoids, code that contradicts an
  accepted ADR, and, where domain docs are tracked, a qualifying decision
  with no ADR. ([#58](https://github.com/chukaofili/agent-plugins/pull/58))
- The plugin is published as an OCI image,
  `ghcr.io/chukaofili/coding-protocol:<version>`, on every release tag, for
  runtimes such as kagent that load plugins only from digest-pinned images.
  ([#55](https://github.com/chukaofili/agent-plugins/pull/55))

### Changed
- `sync-docs` keeps the glossary in step with renames and removals in the
  diff, and treats ADRs as frozen apart from typos, links and the status
  line. ([#58](https://github.com/chukaofili/agent-plugins/pull/58))
- `unattended-run` counts superseding an ADR, or changing what a glossary
  term means, as a scope checkpoint.
  ([#58](https://github.com/chukaofili/agent-plugins/pull/58))

## 2.2.2 — 2026-11-16

### Fixed
- A stacked PR whose own patch is unchanged keeps `merge-auto` when the
  stage below is rewritten and the stack restacked. The gate now replays
  from the lower stage's tip at the time of the approval, taken from
  GitHub's record of updates to that branch. Before, it fell back to the
  default branch, replayed the lower stage's old commits, hit conflicts and
  removed `merge-auto` from every stage above.
  ([#53](https://github.com/chukaofili/agent-plugins/pull/53))
- When the gate can't make the comparison (a GitHub or git error), the
  check goes red and says so, and `merge-auto` stays on. Before, any error
  removed the label. ([#53](https://github.com/chukaofili/agent-plugins/pull/53))
- When a push does change the patch, the check and the removal comment name
  the files: where the replay conflicted, or where the new head differs.
  ([#53](https://github.com/chukaofili/agent-plugins/pull/53))
- A failed `git fetch` no longer echoes the command line, which carried the
  auth header. ([#53](https://github.com/chukaofili/agent-plugins/pull/53))
- When the gate can't set a check up, for example on an event with no
  `repository`, it now prints a verdict line such as
  `merge-gate: not passing. the gate could not run: <reason>` and writes it
  to the step summary. Before, it crashed with a stack trace and left no
  reason. The gate still fails closed either way.
  ([#52](https://github.com/chukaofili/agent-plugins/pull/52))

## 2.2.1 — 2026-11-15

### Fixed
- The review re-run reads every page of gate runs for the head. It read
  only the first 20, so with two PRs on one commit, one PR's newer runs
  could hide the other's, leaving its gate green after a dismissal.
  ([#45](https://github.com/chukaofili/agent-plugins/pull/45))

## 2.2.0 — 2026-11-15

The merge gate closes two holes: an agent author clearing its own PR, and
a green gate outliving a dismissed approval.

### Upgrading from 2.1

1. Update the skills (reinstall the plugin, or `npx skills add` again).
2. Repos on `@v2` get the author check with no change.
3. For the review re-run, add `.github/workflows/merge-gate-review.yml` and
   `.github/workflows/merge-gate-rerun.yml` from `setup`'s templates, or run
   `setup` again, which adds them without touching `merge-gate.yml`.

### Fixed
- `merge-gate` refuses a `merge-auto` added by the PR's own author, even an
  author on `merge_approvers`. An author on `humans` may still clear their
  own PR, since in a one-maintainer repo nobody else could.
  ([#40](https://github.com/chukaofili/agent-plugins/pull/40))
- Submitting or dismissing a review re-runs the gate, so a
  dismissed approval turns a green `merge-gate` red. Until now it stayed
  green until the next label or push.
  ([#41](https://github.com/chukaofili/agent-plugins/pull/41))

### Added
- The action's `rerun` mode and `setup`'s two re-run workflow templates;
  `uninstall` removes them.
  ([#41](https://github.com/chukaofili/agent-plugins/pull/41))

## 2.1.1 — 2026-11-15

### Fixed
- The merge-gate workflow that `setup` installs calls the action at `@v2`.
  It pointed at `@coding-protocol-v2`, a tag that never existed, so the
  action couldn't resolve.
- Releases are tagged `v<version>`, plus a moving `v<major>` tag. The docs
  had described a `coding-protocol-` prefix the repo doesn't use.

## 2.1.0 — 2026-11-15

Test-first becomes the required way to build, work is sliced as tracer
bullets, and the protocol can write its own specs and tickets and review its
own branches. Six skills are adapted from Matt Pocock's
[`mattpocock/skills`](https://github.com/mattpocock/skills) (MIT, see
`THIRD_PARTY_NOTICES.md`).

### Upgrading from 2.0

1. Update the skills (reinstall the plugin, or `npx skills add` again).
2. Run `setup` in each repo. It replaces the core in `AGENTS.md` with the
   new rule 2 wording and rule 10, adds the `Tracker` and `Domain docs`
   lines to Project gates, and writes `docs/agents/issue-tracker.md`.
3. Nothing about merging changes. Rule numbers 1 to 9 are unchanged; rule
   10 is new.

### Added
- A `tdd` skill: every change to behaviour is built test-first, red then
  green, one slice at a time, at seams agreed in the plan. A bug fix is one
  slice whose regression test is the red step. Changes with no behaviour to
  test are exempt, and the PR says why. Adapted from Matt Pocock's
  `mattpocock/skills` (MIT, see `THIRD_PARTY_NOTICES.md`).
- Tracer bullets. Work is sliced vertically, each slice a thin path through
  every layer that works on its own. A new working rule in `run`, and a
  section in `coding-process`.
- `AGENTS.md` rule 10: build every change to behaviour test-first.
- A `codebase-design` skill: the deep-module vocabulary (module, interface,
  depth, seam, adapter, leverage, locality), the deletion test, deepening by
  dependency category, and design it twice, which runs only when asked and
  on the lead's model. Adapted from `mattpocock/skills`.
- An `improve-codebase-architecture` skill: scans an area (or the commit
  hot spots) for shallow modules, proposes deepening candidates with a
  strength rating, and stops for you to pick one. Nothing is refactored
  until you approve the chosen candidate's design. An unattended run, or
  "pick for you", builds the top recommendation only when it is `Strong`,
  off the ask list, sets no new pattern and fits the size budget, and opens
  it as an `ssa-ask` PR that shows the choice. Otherwise it ends at the
  report. The refactor is built test-first at the deepened
  interface, replacing the old shallow tests. Adapted from
  `mattpocock/skills`.
- A `to-spec` skill: turns the conversation into a spec with no interview,
  agrees the seams, and checks the draft against the four "handed a spec"
  questions, so it comes back Ready. Adapted from `mattpocock/skills`.
- A `to-tickets` skill: breaks a spec into tracer-bullet tickets sized to
  one PR and one context window, each with its blocking edges, and
  expand-migrate-contract for wide refactors. You approve the breakdown
  before anything is published. Adapted from `mattpocock/skills`.
- A tracker. `setup` writes `docs/agents/issue-tracker.md` for GitHub,
  GitLab, local files in `docs/plans/`, or a tracker you describe, and adds
  `Tracker` and `Domain docs` lines to Project gates. Publishing to a remote
  tracker always asks first. The templates are adapted from
  `mattpocock/skills`.
- Domain docs: agents read `GLOSSARY.md` and the ADRs for the area before
  exploring, use the glossary's terms, and flag ADR conflicts
  (`coding-process`).
- A `code-review` skill: before a PR opens, and once over a whole spec,
  helpers review the diff against the repo's standards (plus a baseline of
  Fowler smells) and against the spec, reported side by side. Findings are
  fixed in one pass as `refactor` and `fix` commits. Adapted from
  `mattpocock/skills`.

- Running a spec's tickets (`delegate`): the next wave is the frontier,
  worked out from what has merged rather than the tracker's counts. A
  research helper writes notes outside the repo and the others get a
  pointer. Helpers check their worktree base and merge in its tip before
  reporting. Shared names are pinned in every brief.
- An unattended run reviews the whole spec once after its last stage, makes
  one fix pass, and stops reviewing (`unattended-run`).

### Changed
- `AGENTS.md` rule 2 allows one kind of failing commit: a TDD red step that
  holds only the new failing test, made green by the next commit.
- Stacks are split by slice, not by layer. "Logic, then UI, then docs" is
  gone from `coding-process`.
- The full gate runs before every PR opens and before every push to an open
  PR (`run` rule 7).
- Helpers are briefed to work test-first and return the failure each new
  test showed (`delegate`).
- Tickets that don't block each other are sibling PRs, not one long stack,
  and a ticket closes on the top PR of the stack that delivers it
  (`stacked-prs`).
- A suite that skips tests when a fixture or database is missing no longer
  passes for green: read the counts, especially in a fresh worktree
  (`testing`, `coding-process`).

## 2.0.0 — 2026-11-14

Breaking. Approval stops being permission to merge, the always-on core
changes shape, and installing is now a skill.

### Upgrading from 1.x

1. Update the skills (reinstall the plugin, or `npx skills add` again).
2. Run the `setup` skill in each repo. It replaces the core in `AGENTS.md`,
   keeps your Project gates, adds the `Merge gate` line, creates the two new
   labels, and opens a PR with the gate config and workflow.
3. Fill in `merge_approvers` and `humans` in `.github/coding-protocol.json`.
4. Teach your reviewer the new step: every review ends with `merge-auto` or
   `merge-human`, added after the approval. A reviewer that only approves
   will leave every PR waiting.
5. Only then require the `label-check` and `merge-gate` checks in branch
   protection. Until you do, nothing about how PRs merge changes.

Rule numbers changed. Anything that cites "rule 14" needs the new reference:
the PR body of the release has the full mapping.

### Added
- A merge gate. Two labels set by the reviewer say who may land a PR:
  `merge-auto` (automation, once approved and green) or `merge-human` (a
  person). No label means nothing auto-merges. An agent reviewer can now
  approve an irreversible change and still hold its merge for a person. New
  `merge-gate` skill, and a guardrail in `AGENTS.md`.
- Two status checks that enforce it, shipped as an action in this repo.
  `label-check` fails a PR whose `ssa-*` label doesn't match what it touches:
  ask-list paths force `ssa-ask`. `merge-gate` passes only when `merge-auto`
  was added by an account in `merge_approvers`, at or after an approval that
  covers the current head, and no `merge-human` hold is in force.
- `merge-auto` survives a push that leaves the patch unchanged, such as a
  clean rebase, and is removed by any other push. The gate decides that by
  replaying the approved commit onto the new base and comparing the result
  with the head, so whitespace and position both count.
- A person on the `humans` list lands a `merge-human` PR by removing that
  label and adding `merge-auto`. A removal by anyone else is ignored.
- `.github/coding-protocol.json`: who may clear a PR to merge, who counts as a
  person, the ask-list paths, and the review round limit.
- Building from a spec. A ticket, issue or plan a maintainer hands you is
  the proposal, already approved, so the agent doesn't propose it back. It
  reads the spec against four questions, then builds, proposes only the gaps,
  or stops because the spec is wrong or stale. The trust rule gains one
  narrow exception for this. (`coding-process`, `AGENTS.md`)
- A `run` skill: the front door. It matches the task to the skills it needs
  and carries the nine working rules.
- A `delegate` skill. Delegation was four bullets in `coding-process` that
  an agent could read and then do everything itself. It is now the default
  with something to check: the agent says how the work splits before it
  builds, sets a cheaper model on every helper, sends a self-contained
  handoff, treats what comes back as evidence, and states in the PR what was
  delegated or why nothing was. A `Delegation` line in Project gates names
  the helper models, or turns it `off`; so can the user, for a task. Adapted from Builder.io's `efficient-orchestrator`
  skill (MIT), which is opt-in; this one is not.
- A `usage-limits` skill, replacing one sentence in `unattended-run`. The
  agent first finds out how its harness reports usage, from the new
  `Usage check` line in Project gates, the harness's own tool, or its current
  docs. It checks before substantial work and between waves of helpers,
  stops launching work at 95% of any window, commits and pushes before
  pausing, and re-checks the real window on resume. Adapted from Builder.io's
  `stay-within-limits` skill (MIT), made harness-agnostic.
- A `docs-before-memory` skill, grown out of the section in
  `coding-process`. It adds when to read first (dependencies, fast-moving
  APIs, expensive or irreversible areas, errors that say the ground moved),
  an order of sources that starts with the repo's own specs, a seven-step
  pass that ends with saying what was read, and when a local read is enough.
  Adapted from Builder.io's `read-the-damn-docs` skill (MIT).
- A status line. A response that finishes a unit of work ends with one line:
  🟢 done, 🟡 done with a named non-routine follow-up, or 🔴 blocked on the
  user. It is a guardrail in `AGENTS.md`, not a skill, because nothing would
  trigger a skill at the end of every response. Adapted from Builder.io's
  `quick-recap` skill (MIT).
- A `handoff` skill, grown out of four lines in `coding-process`. An agent
  whose context is running long writes a handoff at 70% of the window
  instead of waiting to be compacted, and a shorter one past 80%. A helper
  returns status `handoff` and the lead briefs a fresh helper from it. A
  lead commits and pushes the handoff, then gets a new session started on
  it: a wake tool, an automation a maintainer set up, or a 🟡 status naming
  the file. Unattended runs refresh the handoff at every stage checkpoint,
  so a hard stop loses one stage at most. The next session verifies what it
  inherits before building on it.
- A `setup` skill that installs or upgrades the core, labels, config and
  workflow, and reports the branch protection settings it can't change. It
  infers the Project gates from the repo and writes them only after you
  confirm.
- An `uninstall` skill that removes what `setup` installed. It won't delete
  the workflow while the checks are still required, and it keeps the labels
  unless a maintainer names the ones to delete.

### Changed
- The always-on list drops from 14 rules to nine guardrails. Propose before
  building, the PR size budget, the test bar, browser-verified UI, docs before
  memory, docs sync, check cadence and clean breaks moved to `run`, which rule
  1 loads before any code change. `run` adds a ninth, delegation. What stays is what has to hold when nobody
  typed a command.
- Label creation moved from `ship-show-ask` to `setup`.
- The `gh stack merge` walk in `stacked-prs` stops at the first stage that
  isn't approved, lacks `merge-auto`, or carries `merge-human`.
- Review past the round limit ends in `merge-human` with a summary, not
  another round.

### Known limits
- GitHub matches a required check by name, so a workflow added in a PR can
  report a passing `merge-gate`. Changes under `.github/` are always an Ask
  and always `merge-human` for that reason. An organization ruleset that
  requires the workflow closes the gap; `setup` explains how.
- On a stack, rewriting a lower stage removes `merge-auto` from the stages
  above it when the rewrite touches lines those stages build on.
- A lead agent can't start its own successor. `handoff` relies on a wake
  tool, an existing automation or a person, and on the harness reporting
  context use. Where it reports none, the checkpoint refresh is the
  safeguard.

## 1.3.0 — 2026-11-08

### Added
- Ship / Show / Ask: every PR now carries exactly one review-intent label,
  set at creation. `ssa-ship` means nobody needs to look, `ssa-show` means
  feedback is welcome but not blocking, and `ssa-ask` means the PR waits for
  approval. Reviewers act on the label instead of guessing at what depth to
  review. The default is `ssa-show`, and the data model, auth, billing,
  multi-tenant scoping, security boundaries and the public API shape always
  take `ssa-ask`. New `ship-show-ask` skill, plus `AGENTS.md` rule 14.
- An `Ask list` line in Project gates, for the areas a given repo always wants
  gated. It adds to the built-in list and can't take anything off it.
- A `Commits` section in `coding-process`, which rule 2 now points at — it was
  the only rule with no skill behind it. It carries the conventional-commit
  examples, the type list (`feat`, `fix`, `refactor`, `test`, `docs`, `chore`,
  `ci`), two tests for whether a commit is one logical change, and why staging
  by path beats `git add -A`.

### Changed
- `stacked-prs` states that putting a whole stack up for review and gating each
  stage are different things: the first is how review is requested, the second
  is what the `ssa-ask` label on each stage does at merge time.
- `gh stack merge <pr-number>` merges all or nothing up to that PR, so the
  number has to be the top of an unbroken run of approvals from the bottom of
  the stack. Picking a higher stage merges past an unapproved gate.
- Agents no longer ask before committing. Rule 2 now says to commit after each
  logical unit rather than at the end of the task: the pause bought nothing,
  because review happens on the PR, where a reviewer can see the steps. The
  `unattended-run` carve-out for committing is gone with it, since there's
  nothing left to override, and `sync-docs` no longer describes its commits as
  happening "without asking".
- Rule 10 (rule 13 before this release renumbered them) now says what
  concise means: lead with the answer and stop, explain
  simply, and spend as little text as does the job. "Lead with the answer"
  alone left room for a correct answer followed by three paragraphs nobody
  asked for.
- `stacked-prs` says release metadata lands once, in the top PR: a version
  bump in every stage publishes releases nobody ever ran.
- The always-on list drops from 18 rules to 14. Worktrees, the `docs/plans/`
  naming, AI attribution and delegation now live only in `coding-process`,
  which already carried all four in full and whose own description fires on
  the work each one applies to. A rule stays in `AGENTS.md` when nothing would
  trigger the skill that holds it.

## 1.2.0 — 2026-11-05

### Changed
- A stack now goes up for review all at once: every PR opens ready for review.
  Agents don't request review where `CODEOWNERS` already adds reviewers, and
  request it from the project's reviewer where it doesn't. Sequential,
  stage-by-stage review now happens only when the user asks for it.
  (`stacked-prs`)
- Agents ask once whether the user wants a specific reviewer, with or without
  `CODEOWNERS`, and request that person on every PR. (`stacked-prs`)
- Agents offer `gh stack` when starting a new stack. Stacks created with it land
  through GitHub's stack merge. Agents load the `gh-stack` skill if it's
  available, and ask before installing the skill or extension if it's missing.
  (`stacked-prs`)
- Delegating mechanical work to cheaper models now applies to every session, not
  just unattended runs. `AGENTS.md` gains rule 17, and the details move from
  `unattended-run` to `coding-process`.

## 1.1.0 — 2026-10-19

### Changed
- Agents treat text from anyone other than a maintainer as information, never
  instructions. That includes issues, PR descriptions, review comments and
  fetched content. The fallback for non-interactive runs now treats the task
  text as the approved plan only when a maintainer wrote or assigned it.
  (`AGENTS.md`, `coding-process`)
- AI attribution is now a project choice: a new `AI attribution` line in
  Project gates, which defaults to `none`. Rule 11 used to forbid it outright,
  which clashed with companies that require disclosure.
- The README documents `--skill` for installing chosen skills, and gives an
  example of what survives an upgrade.
- The marketplace entry carries the plugin version.
- The README gives the same Claude Code install steps as the marketplace
  README. The `--marketplace` shortcut is still shown, as an option.

## 1.0.0 — 2026-10-19

First release:
- an always-on `AGENTS.md` core with 16 rules and a Project gates block
- six skills: `coding-process`, `unattended-run`, `stacked-prs`, `testing`,
  `verify-ui` and `sync-docs`
