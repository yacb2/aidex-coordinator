#!/usr/bin/env bash
# test-mod.sh: `claude plugin validate` and `claude plugin test` on the plugin (the hooks module; tests in tests/mod/).
# Exit 0 pass, 1 fail, 2 SKIP where claude or those commands do not exist. Claude Code's folder is a temporary one.
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
command -v claude > /dev/null 2>&1 || { echo "SKIP: claude is not installed"; exit 2; }
TMP="$(mktemp -d "${TMPDIR:-/tmp}/test-mod.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
export CLAUDE_CONFIG_DIR="$TMP"
listed="$(claude plugin --help 2>&1)"
for verb in validate test; do
  grep -qE "^  $verb " <<<"$listed" || { echo "SKIP: claude has no 'plugin $verb'"; exit 2; }
done
failed=0
claude plugin validate . > "$TMP/validate.log" 2>&1 || failed=1
# A type error of a file is only a warning there.
grep -q 'error TS' "$TMP/validate.log" && failed=1
[[ $failed -eq 0 ]] || cat "$TMP/validate.log"
claude plugin test . || failed=1
exit $failed
