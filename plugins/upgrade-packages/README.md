# upgrade-packages

One skill, [`upgrade-packages`](skills/upgrade-packages/SKILL.md): bring a
pnpm monorepo up to the latest releases, then prove nothing regressed.

It works through four steps, committing each on its own branch:

1. **Node**, from `.node-version` / `.nvmrc`, to the newest release (asking
   before an odd, non-LTS major), updated everywhere the version appears.
2. **pnpm**, via `corepack use pnpm@latest`, which also rewrites
   `packageManager`.
3. **Dependencies**, with `pnpm update -r` then `--latest`, including catalog
   entries. Exact pins and the repo's documented holds are checked one by one,
   and a hold is lifted only once its condition is met.
4. **Gates**: the repo's full pipeline, anything else CI runs, and E2E tests
   where they exist.

It reads the repo's agent docs (`AGENTS.md`, `CLAUDE.md`, `.claude/rules/`)
first, so a version policy written there wins over "latest".

## Install

```
/plugin install upgrade-packages@agent-plugins
```

or, in any agent that reads Agent Skills:

```bash
npx skills add chukaofili/agent-plugins --skill upgrade-packages
```
