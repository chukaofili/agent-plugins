#!/usr/bin/env bash
# Decide what the release workflow tags for the commit checked out at HEAD.
# The version is the one the release PR wrote into plugin.json; this script
# never picks one. Prints key=value lines for $GITHUB_OUTPUT:
#   tag=v<version>  major=v<major>  last=<previous release tag or empty>
# or tag= alone when that version is already tagged (nothing to release).
# Exits non-zero when the version can't be released from this commit.
set -euo pipefail

manifest=plugins/coding-protocol/.claude-plugin/plugin.json
version=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$manifest")
if ! [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "::error::$manifest has version '$version', not MAJOR.MINOR.PATCH" >&2
  exit 1
fi
tag="v$version"

if existing=$(git rev-parse --verify --quiet "refs/tags/$tag^{commit}"); then
  if [ "$existing" = "$(git rev-parse HEAD)" ]; then
    echo "$tag is already on this commit; nothing to release." >&2
  else
    echo "$tag already exists on ${existing:0:7}; nothing to release until the next release PR bumps the version." >&2
  fi
  echo "tag="
  exit 0
fi

last=$(git tag --list 'v*' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -1 || true)
if [ -n "$last" ] && [ "$(printf '%s\n%s\n' "$last" "$tag" | sort -V | tail -1)" != "$tag" ]; then
  echo "::error::$tag is lower than the last release $last; a release only moves forward" >&2
  exit 1
fi

echo "tag=$tag"
echo "major=v${version%%.*}"
echo "last=$last"
