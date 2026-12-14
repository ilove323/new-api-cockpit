#!/usr/bin/env bash
# The standalone scripts perform browser actions; node --test by itself does not run them.
set -euo pipefail
cd "$(dirname "$0")/.."
out=$(mktemp)
trap 'rm -f "$out"' EXIT

check_tests() {
  node --test --test-reporter=tap "$@" > "$out" || { cat "$out"; exit 1; }
  tail -9 "$out"
  grep -Eq '^# tests [1-9][0-9]*$' "$out"
  grep -qx '# cancelled 0' "$out"
  grep -qx '# skipped 0' "$out"
  grep -qx '# todo 0' "$out"
}

case "${1:-web}" in
  web)
    # Never use a local paid relay or write screenshots when running this suite.
    unset STUDIO_PAID_RELAY STUDIO_ALLOW_PAID STUDIO_REGRESSION_OUTPUT STUDIO_ARTIFACT_DIR
    unset COCKPIT_CHAT_ARTIFACT_DIR COCKPIT_CHANNEL_FLOW_SCREENSHOTS COCKPIT_MANUAL_SCREENSHOTS
    export COCKPIT_REQUIRE_BROWSER=1
    export COCKPIT_PYTHON="${COCKPIT_PYTHON:-$PWD/.venv/bin/python}"
    check_tests tests/*.cjs
    for script in tests/browser/*.cjs; do
      echo "Running $script"
      node "$script" | tee "$out"
      test -s "$out"
    done
    ;;
  vsix)
    # Local maintainer check. The Linux release only packages the extension.
    cd vsix
    node - <<'JS'
const manifest = require('./package.json'), lock = require('./package-lock.json');
if (!/^\d+\.\d+\.\d+$/.test(manifest.version) ||
    manifest.version !== lock.version || manifest.version !== lock.packages[''].version) {
  throw new Error('Plugin version must be stable and match the lockfile');
}
JS
    npm run check
    npm run compile
    check_tests test/*.test.cjs
    ;;
  *) echo 'Usage: tests/check-node.sh [web|vsix]' >&2; exit 2 ;;
esac
