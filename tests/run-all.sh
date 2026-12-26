#!/usr/bin/env bash
# run-all.sh: every tests/test-*.sh and tests/test_*.py, all at the same time. Exit 2 with a SKIP line is a skip; anything else
# but 0 fails the run.
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
TMP="$(mktemp -d "${TMPDIR:-/tmp}/run-all.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
unset AIDEX_COORDINATOR_PROJECT # a worker that runs this has it, and it stands for a profile that is not there
tests=(tests/test-*.sh tests/test_*.py)
for t in "${tests[@]}"; do
  case "$t" in *.py) run=python3 ;; *) run=bash ;; esac
  { "$run" "$t" > "$TMP/${t##*/}.log" 2>&1; echo $? > "$TMP/${t##*/}.rc"; } &
done
wait
failed=0
for t in "${tests[@]}"; do
  log="$TMP/${t##*/}.log" rc="$(cat "$TMP/${t##*/}.rc")"
  if [[ $rc -eq 0 ]]; then echo "PASS  $t"
  elif [[ $rc -eq 2 ]] && grep -q '^SKIP' "$log"; then echo "SKIP  $t"
  else echo "FAIL  $t (exit $rc)"; cat "$log"; failed=$((failed + 1)); fi
done
echo "$failed failed"
[[ $failed -eq 0 ]]
