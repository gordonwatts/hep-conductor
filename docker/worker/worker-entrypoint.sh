#!/usr/bin/env bash
set -euo pipefail

profile_name="${HEP_CONDUCTOR_PROVIDER_PROFILE:-}"
state_path="${HEP_CONDUCTOR_PROVIDER_STATE_PATH:-}"
if [[ -n "$profile_name" && -n "$state_path" ]]; then
  mkdir -p "$state_path"
  cp /opt/hep-conductor-profiles/profile.config.toml "$state_path/$profile_name.config.toml"
fi

if [[ "${HEP_CONDUCTOR_INTERACTIVE_SHELL:-}" == "1" ]]; then
  exec bash
fi

provider="${HEP_CONDUCTOR_PROVIDER:-}"

if [[ -z "$provider" ]]; then
  echo "HEP_CONDUCTOR_PROVIDER is required for container workers" >&2
  exit 2
fi

if [[ $# -eq 0 ]]; then
  prompt_path="${HEP_CONDUCTOR_PROMPT_PATH:-}"
  if [[ -z "$prompt_path" || ! -f "$prompt_path" ]]; then
    echo "HEP_CONDUCTOR_PROMPT_PATH must point to the assembled worker prompt" >&2
    exit 2
  fi
  prompt="$(<"$prompt_path")"
  case "$provider" in
    codex)
      codex_args=(exec --sandbox workspace-write --ask-for-approval never --ignore-rules)
      if [[ -n "$profile_name" ]]; then
        codex_args+=(--profile "$profile_name")
      fi
      exec codex "${codex_args[@]}" "$prompt"
      ;;
    claude_code)
      exec claude -p "$prompt"
      ;;
    copilot)
      exec copilot -p "$prompt"
      ;;
    *)
      exec "$provider" "$prompt"
      ;;
  esac
fi

case "$provider" in
  codex)
    exec codex "$@"
    ;;
  claude_code)
    exec claude "$@"
    ;;
  copilot)
    exec copilot "$@"
    ;;
  *)
    exec "$provider" "$@"
    ;;
esac
