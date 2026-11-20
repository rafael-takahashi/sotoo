#!/bin/sh
# Sign the extension as *unlisted* on addons.mozilla.org (private: not published or
# searchable; Mozilla runs automated review and returns a signed .xpi).
#
# Needs AMO API credentials: https://addons.mozilla.org/developers/addon/api/key/
#   AMO_JWT_ISSUER=user:... AMO_JWT_SECRET=... ./firefox/sign.sh
# Then install the .xpi it saves in firefox/web-ext-artifacts/ via about:addons
# (gear menu -> "Install Add-on From File...").
#
# Bump "version" in extension/manifest.json before re-signing a changed extension.
set -eu
cd "$(dirname "$0")"
: "${AMO_JWT_ISSUER:?set AMO_JWT_ISSUER}"
: "${AMO_JWT_SECRET:?set AMO_JWT_SECRET}"
npm ci --ignore-scripts --no-fund --no-audit
exec node_modules/.bin/web-ext sign \
  --source-dir extension \
  --artifacts-dir web-ext-artifacts \
  --channel unlisted \
  --api-key "$AMO_JWT_ISSUER" \
  --api-secret "$AMO_JWT_SECRET"
