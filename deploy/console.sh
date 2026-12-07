#!/usr/bin/env bash
# Compact UniFi-style release installer presentation, with private diagnostics.
hid_init() {
  umask 077
  exec 3>&1
  HID_LOG="$(mktemp /tmp/hiddify-unifi-install.XXXXXX)"
  HID_STEP="Preparing"
  HID_BLUE="" HID_GREEN="" HID_RED="" HID_RESET="" HID_BOLD="" HID_DIM=""
  if [[ -t 3 && "$TERM" != dumb && ! -v NO_COLOR ]]; then
    HID_BLUE="$(printf '\033[36m')"
    HID_GREEN="$(printf '\033[32m')"
    HID_RED="$(printf '\033[31m')"
    HID_RESET="$(printf '\033[0m')"
    HID_BOLD="$(printf '\033[1m')"
    HID_DIM="$(printf '\033[2m')"
  fi
  if [[ ! -v HID_INSTALL_BANNER || "$HID_INSTALL_BANNER" != 1 ]]; then
    printf '\n  %s%sHiddify Client for UniFi · v%s%s\n' "$HID_BOLD" "$HID_BLUE" "$1" "$HID_RESET" >&3
    printf '  %sDistribution: iskyneon/hiddify-unifi%s\n\n' "$HID_DIM" "$HID_RESET" >&3
  fi
  trap 'hid_exit "$?"' EXIT
}
hid_exit() {
  local status="$1"
  trap - EXIT
  if [[ "$status" != 0 ]]; then
    printf '  %s✕%s %s\n' "$HID_RED" "$HID_RESET" "$HID_STEP" >&3
    local why
    why="$(awk 'NF{line=$0} END{print line}' "$HID_LOG")"
    [[ -z "$why" ]] || printf '    %s\n' "$why" >&3
    printf '    Log: %s\n\n' "$HID_LOG" >&3
  else
    rm -f "$HID_LOG"
  fi
  exit "$status"
}
hid_run() {
  HID_STEP="$1"
  shift
  "$@" >>"$HID_LOG" 2>&1
  printf '  %s✓%s %s\n' "$HID_GREEN" "$HID_RESET" "$HID_STEP" >&3
}
hid_success() {
  printf '\n  %s%s%s%s\n' "$HID_BOLD" "$HID_GREEN" "$1" "$HID_RESET" >&3
}
hid_note() {
  printf '  %s\n' "$1" >&3
}
