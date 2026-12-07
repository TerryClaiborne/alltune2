#!/bin/bash
set -uo pipefail

APP_DIR="${APP_DIR:-/var/www/html/alltune2}"
BMTD_DIR="${BMTD_DIR:-$APP_DIR/bmtd}"
CFG_FILE="${CFG_FILE:-$BMTD_DIR/config/bmtd.ini}"
default_backend_binary() {
  local arch
  arch="$(dpkg --print-architecture 2>/dev/null || uname -m 2>/dev/null || true)"

  case "$arch" in
    amd64|x86_64)
      printf '%s\n' "$BMTD_DIR/bin/bmtdamd"
      ;;
    arm64|aarch64)
      printf '%s\n' "$BMTD_DIR/bin/bmtd"
      ;;
    *)
      echo "Unsupported architecture for BMTD helper: ${arch:-unknown}. Supported: arm64/aarch64 and amd64/x86_64." >&2
      return 1
      ;;
  esac
}

BIN_FILE="${BIN_FILE:-$(default_backend_binary)}" || exit 1
RUN_DIR="$APP_DIR/run"
LOG_DIR="$APP_DIR/logs"
PID_FILE="$RUN_DIR/alltune2-bmtd.pid"
STATE_FILE="/run/alltune2-bmtd.state"
TMP_CFG="$RUN_DIR/alltune2-bmtd-live.ini"
LOG_FILE="$LOG_DIR/bmtd.log"
ALLTUNE_CFG="$APP_DIR/config.ini"
DMR_TERM_GRACE_MS=500
source "$APP_DIR/bin/alltune2-dmr-lifecycle.sh" || exit 1
source "$APP_DIR/bin/alltune2-private-link.sh" || exit 1

ensure_dirs() {
  mkdir -p "$RUN_DIR" "$LOG_DIR"
  chmod 755 "$RUN_DIR" "$LOG_DIR" >/dev/null 2>&1 || true
}

read_config_value() {
  local key="$1"
  awk -F= -v k="$key" '
    $1 ~ "^[[:space:]]*" k "[[:space:]]*$" {
      v=$2
      sub(/;.*/, "", v)
      gsub(/\r/, "", v)
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", v)
      if (v ~ /^".*"$/) {
        sub(/^"/, "", v)
        sub(/"$/, "", v)
      }
      print v
      exit
    }
  ' "$ALLTUNE_CFG" 2>/dev/null
}

read_mynode() {
  read_config_value "MYNODE"
}

read_private_node() {
  read_config_value "DVSWITCH_NODE"
}

valid_target() {
  local target="$1"
  [[ "$target" =~ ^[0-9]{1,7}#?$ ]] && [[ "$target" != *# || "${target%#}" =~ [1-9] ]]
}



clear_state() {
  dmr_publish_observation false
  rm -f "$STATE_FILE" "$PID_FILE" "$TMP_CFG"
}

status_json() {
  dmr_status_json bmtd_running "$TMP_CFG" "$@"
}

fail_json() {
  local action="$1"
  local message="$2"
  local target="${3-}"
  local pid="${4-}"
  status_json false "$action" "$message" false "$target" "$pid"
  exit 1
}

ok_json() {
  local action="$1"
  local message="$2"
  local active="$3"
  local target="${4-}"
  local pid="${5-}"
  status_json true "$action" "$message" "$active" "$target" "$pid"
  exit 0
}

disconnect_private_node() {
  private_link_disconnect_verified /usr/sbin/asterisk "$(read_mynode)" "$(read_private_node)" 20 0.1 2
}


make_live_config() {
  local target="$1"

  cp "$CFG_FILE" "$TMP_CFG" || return 1

  cat >> "$TMP_CFG" <<EOF

; Runtime values managed by AllTune2.
[behavior]
startup_tg=${target}

[testing]
enable_bm_network=true
EOF
}


prepare_audio_path() {
  local target="$1"
  if ! dmr_prepare_native_audio; then
    dmr_abort_startup || fail_json "start" "BMTD audio preparation failed; recovery pending." "$target"
    fail_json "start" "BMTD audio preparation failed; recovery verified." "$target"
  fi
}

wait_for_pid() {
  local pid=""

  for _ in 1 2 3 4 5; do
    pid="$(find_pid)" || return 1
    if [[ -n "$pid" ]]; then
      echo "$pid"
      return 0
    fi
    sleep 0.1
  done

  return 1
}

send_native_tune() {
  local target="$1" pid="$2" port
  port=$(dmr_control_rx_port "$TMP_CFG") || return 1
  /usr/bin/python3 "$APP_DIR/bin/alltune2-native-control.py" "$port" "$pid" "$target" 1 >/dev/null 2>&1
}

start_backend() {
  local target="$1" handoff="${2-}" source="${3:-tgifd}"
  local audio_check
  audio_check=$(/usr/bin/python3 "$APP_DIR/bin/alltune2-native-config-check.py" bmtd "$CFG_FILE") ||
    fail_json start "${audio_check:-Native audio configuration validation unavailable.}" "$target"
  ensure_dirs
  require_file "$BIN_FILE"
  require_file "$CFG_FILE"
  valid_target "$target" || fail_json "start" "Invalid BM talkgroup/private target." "$target"

  dmr_usrp_port >/dev/null || fail_json "start" "Invalid native USRP listen port." "$target"
  local existing_pid
  existing_pid="$(find_pid)" || fail_json "start" "BMTD process observation failed." "$target"
  if [[ "$handoff" == handoff ]]; then
    dmr_resume_allowed "$target" "$source" || fail_json start 'BMTD handoff state unverified; recovery pending.' "$target"
  elif [[ -z "$existing_pid" && -e "$STATE_FILE" ]]; then
    fail_json "start" "BMTD recovery pending; complete shutdown before startup." "$target"
  fi
  if [[ -z "$existing_pid" ]]; then
    dmr_recovery_permitted || fail_json "start" "USRP ownership unknown or conflicting." "$target"
  fi
  local recovery_source=""
  if [[ "$handoff" == handoff ]]; then recovery_source="$source"; fi
  dmr_write_state false "$target" "" "$recovery_source" "${DMR_HANDOFF_LINK:-absent}" || fail_json "start" "BMTD could not record startup recovery obligation." "$target"
  stop_proc || fail_json "start" "BMTD process termination unverified." "$target" "$(find_pid)"
  if ! make_live_config "$target"; then
    dmr_abort_startup || fail_json "start" "BMTD live config failed; recovery pending." "$target"
    fail_json "start" "BMTD live config failed; recovery verified." "$target"
  fi
  if [[ "$handoff" == handoff ]]; then
    dmr_handoff_resume_audio "$target" "$source" || fail_json start 'BMTD handoff audio release unverified; recovery pending.' "$target"
  else
    prepare_audio_path "$target"
  fi

  if ! (
    cd "$BMTD_DIR" || return 1
    nohup "$BIN_FILE" "$TMP_CFG" >/dev/null 2>&1 &
  ); then
    dmr_abort_startup || fail_json "start" "BMTD launch failed; recovery pending." "$target"
    fail_json "start" "BMTD launch failed; recovery verified." "$target"
  fi

  local pid
  if ! pid="$(wait_for_pid)"; then
    dmr_abort_startup || fail_json "start" "BMTD failed startup; recovery pending." "$target"
    fail_json "start" "BMTD failed to start. Check $LOG_FILE." "$target"
  fi

  if ! wait_for_native_usrp_ready "$pid"; then
    dmr_abort_startup || fail_json start 'BMTD USRP readiness failed; recovery pending.' "$target"
    fail_json start 'BMTD USRP readiness failed; recovery verified.' "$target"
  fi
  if ! dmr_wait_for_control_target "$TMP_CFG" "$pid" "$target" 1; then
    dmr_abort_startup || fail_json start 'BMTD target readiness failed; recovery pending.' "$target"
    fail_json start 'BMTD target readiness failed; recovery verified.' "$target"
  fi
  dmr_write_state true "$target" "$pid" || fail_json "start" "BMTD state publication failed; recovery required." "$target" "$pid"
  ok_json "start" "BMTD started." true "$target" "$pid"
}

start_mode() {
  local target="${1-}"
  start_backend "$target"
}

tune_mode() {
  local target="${1-}"
  ensure_dirs
  require_file "$BIN_FILE"
  require_file "$CFG_FILE"
  valid_target "$target" || fail_json "tune" "Invalid BM talkgroup/private target." "$target"

  # A running BM connection can retune in place, without disturbing
  # Analog_Bridge or the configured private node. Cross-network transitions enter via
  # start (no running BMTD) and retain prepare_audio_path + link refresh.
  local pid
  pid="$(find_pid)" || fail_json "check" "BMTD process observation failed."
  if [[ -z "$pid" ]]; then
    start_backend "$target"
  fi

  # Retune the running backend over its configured local control port.
  if ! send_native_tune "$target" "$pid"; then
    fail_json "tune" "BMTD retune rejected or outcome unverified." "$target" "$pid"
  fi
  dmr_write_state true "$target" "$pid" || fail_json "tune" "BMTD state publication failed." "$target" "$pid"
  ok_json "tune" "BMTD talkgroup updated live." true "$target" "$pid"
}



stop_mode() {
  local pid
  pid="$(find_pid)" || fail_json "stop" "BMTD process observation failed."
  if [[ -z "$pid" && ! -e "$STATE_FILE" ]]; then
    ok_json "stop" "BMTD already inactive." false "" ""
  fi


  stop_proc || fail_json "stop" "BMTD process termination unverified." "${target-}" "$(find_pid)"
  dmr_recovery_permitted || fail_json "stop" "USRP ownership unknown or conflicting; recovery withheld." "${target-}"

  dmr_retire_stopped_private_link bmtd || fail_json "stop" "BMTD private link removal unverified."
  dmr_restore_audio || fail_json "stop" "BMTD audio recovery unverified."

  clear_state || fail_json stop "Recovery marker cleanup failed; recovery unverified."
  status_json true "stop" "Returned to normal mode." false "" ""
}

status_mode() {
  ensure_dirs
  local pid target
  pid="$(find_pid)" || fail_json "check" "BMTD process observation failed."
  target=""

  if [[ -f "$STATE_FILE" ]]; then
    target="$(awk -F= '/^target=/{print $2; exit}' "$STATE_FILE" 2>/dev/null || true)"
  fi

  if [[ -n "$pid" ]]; then
    ok_json "status" "BMTD is active." true "$target" "$pid"
  fi

  if [[ -e "$STATE_FILE" ]]; then
    ok_json "status" "BMTD stopped; recovery remains unverified." false "$target" ""
  fi
  ok_json "status" "BMTD is not active." false "$target" ""
}

# Genuine previous-release recovery markers still block transitions.
# Read-only compatibility observations carry no recovery authority.
if ! dmr_check_legacy_markers; then
  echo 'ERROR: Previous-release native recovery marker exists; recover before updating.' >&2
  exit 1
fi
case "${1-}" in
  lifecycle-inventory) exec /usr/bin/python3 "$APP_DIR/bin/alltune2-dmr-process.py" inventory ;;
  start) start_mode "${2-}" ;;
  handoff) dmr_handoff_to bmtd tgifd "${2-}" ;;
  handoff-ipsc3) dmr_handoff_to bmtd ipsc3d "${2-}" "${3-}" "${4-}" ;;
  handoff-m17) dmr_handoff_to_m17 bmtd "${2-}" ;;
  resume-handoff) start_backend "${2-}" handoff "${3:-tgifd}" ;;
  tune) tune_mode "${2-}" ;;
  stop) stop_mode ;;
  status) status_mode ;;
  *) echo "Usage: $0 {start|tune|stop|status} [target]" >&2; exit 1 ;;
esac
