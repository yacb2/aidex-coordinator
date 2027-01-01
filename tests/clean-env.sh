# Sourced by the runner and the shell tests: what a worker session lends to the commands it runs is not for a test (see isolate.py).
for v in $(compgen -v AIDEX_COORDINATOR_) PERSONAL_COORDINATOR CLAUDE_PROJECT_DIR CLAUDE_PLUGIN_ROOT CLAUDE_PLUGIN_DATA CLAUDE_CONFIG_DIR CLAUDE_CODE_PLUGIN_DIRS; do
  unset "$v"
done
unset v
