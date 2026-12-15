#!/usr/bin/env bash
# Decide what the release workflow does for TARGET (a commit; default HEAD).
# It reads TARGET's plugin.json with git show, so it runs from the
# workflow's own checkout and can release a commit older than this script.
# The version is the one the release PR wrote; this script never picks one.
#
# Prints key=value lines for $GITHUB_OUTPUT:
#   tag=v<version>     empty when there is nothing to do
#   target=<full sha>
#   tagged=true|false  the tag already exists on TARGET: a rerun resumes
#                      what an earlier run left unfinished
#   major=v<major>     move_major=true|false  only when no later release
#                      exists, so a resume never drags v<major> backwards
#   last=<release tag before this one, or empty>
# Exits non-zero when the version can't be released from TARGET.
set -euo pipefail

target=$(git rev-parse --verify "${1:-HEAD}^{commit}")
manifest=plugins/coding-protocol/.claude-plugin/plugin.json
version=$(git show "$target:$manifest" | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])')
if ! [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "::error::$manifest has version '$version', not MAJOR.MINOR.PATCH" >&2
  exit 1
fi
tag="v$version"

tagged=false
if existing=$(git rev-parse --verify --quiet "refs/tags/$tag^{commit}"); then
  if [ "$existing" != "$target" ]; then
    # Normal after any merge that leaves the version alone. A version tag
    # never moves, so there is nothing to do here.
    echo "$tag is on ${existing:0:7}, not ${target:0:7}; nothing to release until a release PR bumps the version." >&2
    echo "tag="
    exit 0
  fi
  tagged=true
fi

releases=$(git tag --list 'v*' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | grep -vxF "$tag" | sort -V || true)
highest=$(tail -1 <<<"$releases")
last=$(printf '%s\n%s\n' "$releases" "$tag" | grep . | sort -V | grep -B1 -xF "$tag" | grep -vxF "$tag" || true)
move_major=true
if [ -n "$highest" ] && [ "$(printf '%s\n%s\n' "$highest" "$tag" | sort -V | tail -1)" != "$tag" ]; then
  if [ "$tagged" = false ]; then
    echo "::error::$tag is lower than the last release $highest; a release only moves forward" >&2
    exit 1
  fi
  move_major=false  # resuming an old release: v<major> already points past it
fi

echo "tag=$tag"
echo "target=$target"
echo "tagged=$tagged"
echo "major=v${version%%.*}"
echo "move_major=$move_major"
echo "last=$last"
