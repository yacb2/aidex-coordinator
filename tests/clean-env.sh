# Sourced by the runner and the shell tests: what a worker session lends to the commands it runs is not for a test (see isolate.py).
for v in $(compgen -v AIDEX_COORDINATOR_) $(compgen -v CLAUDE) PERSONAL_COORDINATOR NO_CLAUDE_RESTORE; do
  unset "$v"
done
unset v
