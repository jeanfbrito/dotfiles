#!/usr/bin/env bash
# auto-mode-rewrite-guard.sh <hook command...> -- run a PreToolUse hook that
# rewrites tool input, and drop its rewrite in auto mode.
#
# Auto mode reviews the call that the model wrote. A hook that returns
# `updatedInput` with no `permissionDecision` changes the call after that
# review, and Claude Code then denies it ("a hook changed this call's input
# after auto mode reviewed it"). Each denial costs the model a full turn to
# repeat the call. RTK (`rtk hook claude`) rewrites most Bash calls this way
# (rtk-ai/rtk#4627, open). A rewrite that carries a decision is kept: RTK
# returns "allow" only when your own allow rules cover the command.
# Outside auto mode, the hook's output passes through unchanged.
#
# In auto mode, call `rtk <command>` yourself when an output is large.
#
# usage in settings.json:  bash ~/.claude/hooks/auto-mode-rewrite-guard.sh rtk hook claude
#        auto-mode-rewrite-guard.sh --selftest

set -u

if [ "${1:-}" = "--selftest" ]; then
  self=${BASH_SOURCE[0]}
  rewrite='{"hookSpecificOutput":{"hookEventName":"PreToolUse","updatedInput":{"command":"rtk ls"}}}'
  allowed='{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow","updatedInput":{"command":"rtk ls"}}}'
  run() { printf '{"permission_mode":"%s","tool_input":{"command":"ls"}}' "$1" | bash "$self" printf '%s' "$2"; }
  [ -z "$(run auto "$rewrite")" ] || { echo "FAIL: auto mode kept a rewrite with no decision" >&2; exit 1; }
  [ "$(run auto "$allowed")" = "$allowed" ] || { echo "FAIL: auto mode dropped a rewrite with a decision" >&2; exit 1; }
  [ "$(run default "$rewrite")" = "$rewrite" ] || { echo "FAIL: default mode changed the output" >&2; exit 1; }
  [ "$(run auto '')" = "" ] || { echo "FAIL: empty output" >&2; exit 1; }
  printf '{"permission_mode":"auto"}' | bash "$self" sh -c 'echo blocked >&2; exit 2' 2>/dev/null
  [ $? -eq 2 ] || { echo "FAIL: exit code 2 of the hook did not pass through" >&2; exit 1; }
  echo "selftest OK"
  exit 0
fi

[ $# -gt 0 ] || { echo "usage: auto-mode-rewrite-guard.sh <hook command...>" >&2; exit 0; }

input=$(cat)
output=$(printf '%s' "$input" | "$@")
status=$?

if [ "$status" -eq 0 ] && [ -n "$output" ] && command -v jq >/dev/null 2>&1 \
   && [ "$(printf '%s' "$input" | jq -r '.permission_mode // ""' 2>/dev/null)" = "auto" ] \
   && printf '%s' "$output" | jq -e '.hookSpecificOutput | has("updatedInput") and (has("permissionDecision") | not)' >/dev/null 2>&1; then
  exit 0
fi

[ -n "$output" ] && printf '%s\n' "$output"
exit "$status"
