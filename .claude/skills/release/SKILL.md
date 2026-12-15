---
name: release
description: Use when releasing coding-protocol from this repo, when asked to cut, tag, bump or publish a release, when merged fixes need to reach repos pinned to `@v<major>`, or when the `v<major>` tag needs moving. Covers picking the version, the five places it lives, the changelog entry and the release PR; after merge the release workflow tags, moves the major tag, publishes and builds the image, and this covers watching it, finishing a failed run, and withdrawing a bad release.
# Repo tooling, not part of any plugin: keeps `npx skills add` from offering it.
metadata:
  internal: true
---

# Release

For this repo only; it isn't part of any plugin. Releases are what the
outside world sees: repos run the merge-gate action at `@v<major>`, so moving
that tag ships code into every one of them at once.

## 1. Is there anything to release?

```bash
git fetch --tags origin
git log --oneline "$(git describe --tags --abbrev=0 --match 'v*.*.*' origin/main)"..origin/main
```

Nothing but merges of docs-only PRs is still a release if a user reads those
docs through the installed skills. Unmerged PRs are not in it; wait for them
or say they're left out.

## 2. Pick the version

[Semantic Versioning](https://semver.org), read from the user's side:

- **Patch:** a fix. Nobody has to change anything to get it.
- **Minor:** something new (a skill, a rule, a file `setup` installs), or a
  fix that needs repos to act, such as adding a workflow. Say what in an
  "Upgrading from" section.
- **Major:** anything that breaks a repo that does nothing: a renamed input,
  a removed check, a changed config key. A major gets a new `v<major>` tag
  and the old one stays where it is.

When unsure between two, take the higher. The bump is the only notice a
pinned repo gets.

## 3. The release PR

Branch `chore/release-<version>` from an up-to-date `main`. The version lives
in five places, and `scripts/validate.py` fails if they disagree:

- `plugins/coding-protocol/.claude-plugin/plugin.json`
- `.claude-plugin/marketplace.json`
- the header comment of `plugins/coding-protocol/AGENTS.md`
- the same header in `plugins/coding-protocol/skills/setup/references/AGENTS.md`
- the pin example in `plugins/coding-protocol/README.md`

Find them by the old version rather than from this list, in case one moved:

```bash
git grep -n '<old version>' -- ':!plugins/coding-protocol/CHANGELOG.md' ':!.github/workflows/'
```

For a major, the templates under `skills/setup/templates/` call the action at
`@v<major>`; update those too.

Add the changelog entry at the top of `plugins/coding-protocol/CHANGELOG.md`:

```markdown
## <version> — <YYYY-MM-DD>

### Upgrading from <previous minor>   (only when repos must act)
### Added / ### Changed / ### Fixed
```

Each item says what a user sees change, not which file moved. Link the PRs.

```bash
python3 scripts/validate.py
node --test '.github/actions/merge-gate/*.test.mjs'
```

One commit, `chore(release): coding-protocol <version>`. Open the PR with
that title and `ssa-show`; it touches no gate code. Its body lists what is
in the release. It merges like any other PR: approval, then merge. The
merge is the release.

The version bump can also ride in the feature PR itself when a maintainer
asks for it; the release then happens when that PR merges.

## 4. After merge: the workflow releases it

Once `validate` passes on `main`, `.github/workflows/release.yml` reads the
version from `plugin.json`. If `v<version>` isn't tagged yet, it tags the
merge commit, moves `v<major>` to it, publishes the GitHub release and
starts the image build. A merge that leaves the version alone releases
nothing. You do nothing but watch. Look runs up by this release, not by
"newest": the newest run can belong to another merge or a backfill.

```bash
gh run list --workflow release.yml --commit <merge sha>
gh run list --workflow coding-protocol-image.yml --limit 100 \
  --json databaseId,displayTitle,status,conclusion \
  --jq '.[] | select(.displayTitle == "Image v<version>")'
```

The image lookup matches the whole title, so `v3.6.1` never picks up
`v3.6.10`. It searches the last 100 runs; raise `--limit` if the release is
older. Runs from before titles carried the version have no reliable title
(some show the workflow name, some the merge commit, and a `v<major>` push
shares its release's title), so go by what each candidate built:

```bash
gh run view <id> --json event,headBranch   # push run: headBranch is the exact tag pushed
gh run view <id> --log | grep -m1 ' ref: '   # dispatched run: the ref it was asked to build
```

Rule a run out only when one of these shows a different ref. If the log is
gone or shows no `ref:`, the run is unverified, not ruled out.

- **A release run failed:** re-run it (`gh run rerun <id>`). It skips what
  is already done (the tag, a published release). While the release isn't
  published yet, it also starts the image build again; rebuilding the same
  version is harmless.
- **An image run failed:** re-run that run, not the release.
- **A commit the workflow skipped:** `gh workflow run release.yml -f
  sha=<commit on main>`.
- **Withdrawing a bad release** (rare): `gh release delete v<version>
  --cleanup-tag --yes`, point `v<major>` back with `git tag -f v<major>
  v<previous> && git push -f origin v<major>`, tell users to pin
  `@v<previous>`, and ship the fix as the next patch. Don't leave
  `plugin.json` on the withdrawn version: the next merge would release it
  again.

## 5. Check it landed

```bash
git ls-remote --tags origin 'v<major>' 'v<version>'   # same SHA, the merge commit
gh api repos/chukaofili/agent-plugins/releases/latest --jq .tag_name   # v<version>
```

Then name the repos that will pick it up on their next gate run, and anything
they must do themselves: an "Upgrading from" step isn't done until each repo
has done it.
