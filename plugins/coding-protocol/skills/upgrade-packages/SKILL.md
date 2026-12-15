---
name: upgrade-packages
description: Use when asked to upgrade, update or bump dependencies, packages, Node or pnpm in a TypeScript/pnpm monorepo — "upgrade packages", "bump deps", "update everything to latest", "run the upgrade routine". Covers Node from .node-version, pnpm via corepack, recursive and catalog updates, pinned versions and version-hold tables, and the regression gates.
---

# Upgrade packages

Bring a pnpm monorepo up to the latest releases: Node, pnpm, every dependency,
then prove nothing regressed. Work on a branch (never the default branch) and
commit each step on its own with a conventional message.

## 0. Orient

- Read the repo's agent docs (`AGENTS.md`, `CLAUDE.md`, `.claude/rules/`) for a
  **version policy** or a list of held versions with reasons. Those holds win
  over "latest" until their lift condition is met.
- Note where versions live: `.node-version` / `.nvmrc`, `packageManager` in
  root `package.json`, `engines`, `catalog:` / `catalogs:` in
  `pnpm-workspace.yaml`, `overrides`, CI workflow `node-version`, Dockerfiles.
- `git status` must be clean.

## 1. Node

1. Read the current version from `.node-version` (or `.nvmrc`).
2. Find the newest release at or above it (the index lists alphas/RCs first;
   this filters them out):
   ```bash
   curl -s https://nodejs.org/dist/index.json \
     | jq -r '[.[] | select(.version | test("-") | not)][0:10][] | "\(.version) lts=\(.lts)"'
   ```
3. Same major: take the newest patch/minor. A newer major: take it if it is an
   even (LTS-track) major; for an odd major (short-lived, never LTS), ask first.
4. Install and switch with whatever manager the machine uses (`fnm`, `nvm`,
   `volta`, `mise` — check with `command -v`), then confirm `node -v`.
5. Update every place the version appears: `.node-version`, `engines`, CI
   `node-version`, Dockerfile base images. If the repo ties `@types/node` to
   the runtime major, move it to the matching major and no further.
6. Commit: `chore(deps): upgrade node to vX.Y.Z`.

## 2. pnpm

```bash
corepack use pnpm@latest   # installs it AND rewrites packageManager (with hash)
pnpm -v
```

`corepack install` alone does not update `packageManager`; use `corepack use`.
Commit: `chore(deps): upgrade pnpm to X.Y.Z`.

## 3. Dependencies

1. See what's behind: `pnpm -r outdated`.
2. Update within ranges, then across majors:
   ```bash
   pnpm update -r            # within existing ranges
   pnpm update -r --latest   # to each package's `latest` tag, across majors
   ```
   For catalog dependencies, pnpm rewrites the catalog entry in
   `pnpm-workspace.yaml`, not the `package.json`. `--latest` will not move past
   an override, `packageExtensions` or `readPackage` pin. Use
   `pnpm update -r --latest "!pkg"` to leave a held package alone, or
   `-i` to pick interactively.
3. **Exact pins and held versions.** `--latest` skips exact pins. For each pin
   (`next`, `react`, `react-dom`, `@types/react*`, framework sets that must
   match each other, and anything in the repo's hold table):
   - `npm view <pkg> version` for the latest, and check peer constraints
     (`npm view <pkg>@<ver> peerDependencies`) before moving.
   - Move matched sets together (e.g. `react` + `react-dom` + types; a
     framework and its plugin/world packages at one version set).
   - Re-check every hold's "lift when" condition and lift the ones that are met.
   - Keep the hold table in sync with reality, in the same commit.
4. Revisit `overrides` added for security advisories: drop any the upstream
   packages now cover (`pnpm why <pkg>`), and run `pnpm audit`.
5. If the repo enforces a minimum release age and an install writes a
   `minimumReleaseAgeExclude` bypass, don't commit it — CI will reject it.
   Remove any stale, dated exclusion blocks.
6. For major bumps of fast-moving libraries, read the changelog / migration
   guide for the new version before fixing breakages; don't trust memory.
7. Commit in logical units: routine bumps in one commit, each breaking major
   (with its code fixes) in its own, e.g. `chore(deps): update dependencies`,
   `chore(deps): upgrade next to 17`.

## 4. Gates

Run from the root, fix what breaks, and commit fixes with the bump that needed
them:

1. `pnpm run pipeline` (or the repo's equivalent full build/lint/typecheck/test).
2. Anything CI runs that the local pipeline doesn't (e.g. `format:check`) —
   read `.github/workflows/` to find out.
3. E2E tests if the repo has them (Playwright, Cypress); install browsers first
   if needed. If there is no E2E harness, say so in the summary.
4. Final `pnpm -r outdated`: anything still behind should be a documented hold.

## Report

Lead with the result: Node, pnpm and notable majors moved (old → new), holds
lifted or still in place and why, gate results with any failures quoted, and
anything skipped.
