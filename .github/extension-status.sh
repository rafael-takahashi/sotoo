#!/usr/bin/env bash
# Should release <tag> sign the Firefox extension? Prints "sign" or "skip".
# Compares firefox/extension/ with the previous tag; the first tag always signs.
# Fails if the extension changed but its manifest version didn't (AMO never signs a
# version twice). Usage: .github/extension-status.sh v0.2.0
set -euo pipefail

tag=$1
ext=firefox/extension
previous=$(git describe --tags --abbrev=0 "$tag^" 2>/dev/null || true)

version_at() {
  git show "$1:$ext/manifest.json" | node -p 'JSON.parse(require("fs").readFileSync(0, "utf8")).version'
}

if [ -z "$previous" ]; then
  echo sign
elif git diff --quiet "$previous" "$tag" -- "$ext"; then
  echo skip
elif [ "$(version_at "$previous")" = "$(version_at "$tag")" ]; then
  echo "::error::$ext changed since $previous but its version is still $(version_at "$tag"): bump \"version\" in $ext/manifest.json" >&2
  exit 1
else
  echo sign
fi
