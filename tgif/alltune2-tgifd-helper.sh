#!/bin/bash
set -euo pipefail

APP_DIR="${APP_DIR:-/var/www/html/alltune2}"
TGIFD_DIR="${TGIFD_DIR:-$APP_DIR/tgif}"
CFG_FILE="${CFG_FILE:-$TGIFD_DIR/config/tgifd.ini}"
default_backend_binary() {
  local arch
  arch="$(dpkg --print-architecture 2>/dev/null || uname -m 2>/dev/null || true)"

  case "$arch" in
    amd64|x86_64)
      printf '%s\n' "$TGIFD_DIR/bin/tgifdamd"
      ;;
    arm64|aarch64)
      printf '%s\n' "$TGIFD_DIR/bin/tgifd"
      ;;
    *)
      echo "Unsupported architecture for TGIFD helper: ${arch:-unknown}. Supported: arm64/aarch64 and amd64/x86_64." >&2
      return 1
      ;;
  esac
}

BIN_FILE="${BIN_FILE:-$(default_backend_binary)}" || exit 1
RUN_DIR="$APP_DIR/run"
LOG_DIR="$APP_DIR/logs"
PID_FILE="$RUN_DIR/alltune2-tgifd.pid"
STATE_FILE="/run/alltune2-tgifd.state"
LOG_FILE="$LOG_DIR/tgifd.log"
ALLTUNE_CFG="$APP_DIR/config.ini"
DMR_TERM_GRACE_MS=3000
DMR_PORT_RELEASE_INTERVAL=0.05
source "$APP_DIR/bin/alltune2-dmr-lifecycle.sh" || exit 1
source "$APP_DIR/bin/alltune2-private-link.sh" || exit 1

ensure_dirs() {
  mkdir -p "$RUN_DIR" "$LOG_DIR"
  chmod 755 "$RUN_DIR" "$LOG_DIR" || true
}

sync_from_alltune() {
  local tg="$1" key="" mynode="" dvnode=""
  local -a updates=(tgif startup_tg "$tg" tgif options "StartRef=${tg};RelinkTime=60")
  if [[ -f "$ALLTUNE_CFG" ]]; then
    key="$(awk -F= '/^[[:space:]]*TGIF_HotspotSecurityKey[[:space:]]*=/{v=$2; sub(/;.*/,"",v); gsub(/\r/,"",v); gsub(/^[[:space:]]+|[[:space:]]+$/,"",v); print v; exit}' "$ALLTUNE_CFG" 2>/dev/null || true)"
    mynode="$(awk -F= '/^[[:space:]]*MYNODE[[:space:]]*=/{v=$2; sub(/;.*/,"",v); gsub(/\r/,"",v); gsub(/^[[:space:]]+|[[:space:]]+$/,"",v); print v; exit}' "$ALLTUNE_CFG" 2>/dev/null || true)"
    dvnode="$(awk -F= '/^[[:space:]]*DVSWITCH_NODE[[:space:]]*=/{v=$2; sub(/;.*/,"",v); gsub(/\r/,"",v); gsub(/^[[:space:]]+|[[:space:]]+$/,"",v); print v; exit}' "$ALLTUNE_CFG" 2>/dev/null || true)"
  fi
  if [[ -n "$key" && "$key" != "CHANGE_ME" ]]; then
    updates+=(tgif security_key "$key")
  fi
  if [[ -n "$mynode" ]]; then
    updates+=(private_node mynode "$mynode" private_node enabled true)
  fi
  if [[ -n "$dvnode" ]]; then
    updates+=(private_node private_node "$dvnode")
  fi
  dmr_write_ini_values "$CFG_FILE" "${updates[@]}"
}


read_target() {
  read_ini_value "tgif" "startup_tg" "$CFG_FILE"
}

read_mynode() {
  read_ini_value "private_node" "mynode" "$CFG_FILE"
}

read_private_node() {
  read_ini_value "private_node" "private_node" "$CFG_FILE"
}



clear_state() {
  dmr_publish_observation false
  rm -f "$STATE_FILE" "$PID_FILE"
}

status_json() {
  dmr_status_json tgif_running "$CFG_FILE" "$@"
}

fail_json() {
  local action="$1" message="$2" target="${3-}" pid="${4-}"
  status_json false "$action" "$message" false "$target" "$pid"
  exit 1
}

ok_json() {
  local action="$1" message="$2" active="$3" target="${4-}" pid="${5-}"
  status_json true "$action" "$message" "$active" "$target" "$pid"
  exit 0
}

disconnect_private_node() {
  private_link_disconnect_verified /usr/sbin/asterisk "$(read_mynode)" "$(read_private_node)"
}



wait_for_pid() {
  local pid=""

  for _ in 1 2 3 4 5 6 7 8 9 10; do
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
  local target="$1" port="$2" pid="$3" slot
  slot=$(read_ini_value control inbound_slot "$CFG_FILE") || return 1
  /usr/bin/python3 "$APP_DIR/bin/alltune2-native-control.py" "$port" "$pid" "$target" "${slot:-2}" >/dev/null 2>&1
}



start_backend() {
  local target="$1" handoff="${2-}" source="${3:-bmtd}"
  local audio_check
  audio_check=$(/usr/bin/python3 "$APP_DIR/bin/alltune2-native-config-check.py" tgifd "$CFG_FILE") ||
    fail_json start "${audio_check:-Native audio configuration validation unavailable.}" "$target"
  dmr_usrp_port >/dev/null || fail_json "start" "Invalid native USRP listen port." "$target"
  local existing_pid
  existing_pid="$(find_pid)" || fail_json "start" "TGIFD process observation failed." "$target"
  if [[ "$handoff" == handoff ]]; then
    dmr_resume_allowed "$target" "$source" || fail_json start 'TGIFD handoff state unverified; recovery pending.' "$target"
  elif [[ -z "$existing_pid" && -e "$STATE_FILE" ]]; then
    fail_json "start" "TGIFD recovery pending; complete shutdown before startup." "$target"
  fi
  if [[ -z "$existing_pid" ]]; then
    dmr_recovery_permitted || fail_json "start" "USRP ownership unknown or conflicting." "$target"
  fi
  sync_from_alltune "$target" || fail_json "start" "TGIFD configuration update failed." "$target"
  local recovery_source=""
  if [[ "$handoff" == handoff ]]; then recovery_source="$source"; fi
  dmr_write_state false "$target" "" "$recovery_source" "${DMR_HANDOFF_LINK:-absent}" || fail_json "start" "TGIFD could not record startup recovery obligation." "$target"
  stop_proc || fail_json "start" "TGIFD process termination unverified." "$target" "$(find_pid)"

  if [[ "$handoff" == handoff ]]; then
    dmr_handoff_resume_audio "$target" "$source" || fail_json start 'TGIFD handoff audio release unverified; recovery pending.' "$target"
  else
    if ! dmr_prepare_native_audio; then
      dmr_abort_startup || fail_json "start" "TGIFD audio preparation failed; recovery pending." "$target"
      fail_json "start" "TGIFD audio preparation failed; recovery verified." "$target"
    fi
  fi

  if ! (
    cd "$TGIFD_DIR" || exit 1
    # TGIFD writes to log_file in tgifd.ini. Do not also redirect stdout/stderr
    # to the same file, or every TGIFD log line is duplicated.
    nohup "$BIN_FILE" "$CFG_FILE" --managed-private-link >/dev/null 2>&1 &
  ); then
    dmr_abort_startup || fail_json "start" "TGIFD launch failed; recovery pending." "$target"
    fail_json "start" "TGIFD launch failed; recovery verified." "$target"
  fi
  local pid
  if ! pid="$(wait_for_pid)"; then
    dmr_abort_startup || fail_json "start" "TGIFD failed startup; recovery pending." "$target"
    fail_json "start" "TGIFD failed to start. Check /var/www/html/alltune2/logs/tgifd.log." "$target"
  fi

  if ! wait_for_native_usrp_ready "$pid"; then
    dmr_abort_startup || fail_json "start" "TGIFD native USRP readiness failed; recovery pending." "$target"
    fail_json "start" "TGIFD native USRP readiness failed; recovery verified." "$target"
  fi
  local slot
  slot=$(read_ini_value control inbound_slot "$CFG_FILE") || slot=2
  if ! dmr_wait_for_control_target "$CFG_FILE" "$pid" "$target" "${slot:-2}"; then
    dmr_abort_startup || fail_json start 'TGIFD target readiness failed; recovery pending.' "$target"
    fail_json start 'TGIFD target readiness failed; recovery verified.' "$target"
  fi

  dmr_write_state true "$target" "$pid" || fail_json "start" "TGIFD state publication failed; recovery required." "$target" "$pid"

  ok_json "start" "TGIFD started." true "$target" "$pid"
}

start_mode() {
  local tg="${1-}" handoff="${2-}" source="${3:-bmtd}"
  ensure_dirs
  require_file "$BIN_FILE"
  require_file "$CFG_FILE"
  [[ "$tg" =~ ^[0-9]{1,8}$ ]] && (( 10#$tg <= 16777215 )) || fail_json "start" "Invalid TGIF talkgroup." "$tg"
  if [[ "$handoff" == handoff ]]; then
    dmr_resume_allowed "$tg" "$source" || fail_json start 'TGIFD handoff state unverified; recovery pending.' "$tg"
  else
    dmr_start_allowed || fail_json "start" "TGIFD recovery pending or process observation failed." "$tg"
  fi
  local observed_pid
  observed_pid="$(find_pid)" || fail_json "start" "TGIFD process observation failed." "$tg"
  if [[ -n "$observed_pid" ]]; then
    [[ "$handoff" != handoff ]] || fail_json start 'Unexpected TGIFD process during handoff.' "$tg" "$observed_pid"
    tune_mode "$tg"
    return 0
  fi
  start_backend "$tg" "$handoff" "$source"
}

tune_mode() {
  local tg="${1-}"
  ensure_dirs
  require_file "$BIN_FILE"
  require_file "$CFG_FILE"
  [[ "$tg" =~ ^[0-9]{1,8}$ ]] && (( 10#$tg <= 16777215 )) || fail_json "tune" "Invalid TGIF talkgroup." "$tg"
  dmr_start_allowed || fail_json "tune" "TGIFD recovery pending or process observation failed." "$tg"

  # Fast TGIF->TGIF retune: leave Analog_Bridge, private node, and backend
  # running. Acknowledged native control updates TGIF RPTO StartRef.
  local pid rxport
  pid="$(find_pid)" || fail_json "check" "TGIFD process observation failed."
  if [[ -z "$pid" ]]; then
    start_backend "$tg"
  fi
  rxport="$(dmr_control_rx_port "$CFG_FILE")" || fail_json "tune" "TGIFD control receive port unavailable." "$tg" "$pid"
  send_native_tune "$tg" "$rxport" "$pid" || fail_json "tune" "TGIFD retune rejected or outcome unverified." "$tg" "$pid"
  sync_from_alltune "$tg" || fail_json "tune" "TGIFD retune applied but configuration publication failed." "$tg" "$pid"
  dmr_write_state true "$tg" "$pid" || fail_json "tune" "TGIFD state publication failed." "$tg" "$pid"
  ok_json "tune" "TGIF talkgroup updated live." true "$tg" "$pid"
}

stop_mode() {
  local pid target
  target="$(read_target)"
  pid="$(find_pid)" || fail_json "stop" "TGIFD process observation failed." "$target"
  if [[ -z "$pid" && ! -e "$STATE_FILE" ]]; then
    ok_json "stop" "TGIFD already inactive." false "$target" ""
  fi
  stop_proc || fail_json "stop" "TGIFD process termination unverified." "${target-}" "$(find_pid)"
  dmr_recovery_permitted || fail_json "stop" "USRP ownership unknown or conflicting; recovery withheld." "${target-}"
  dmr_retire_stopped_private_link tgifd || fail_json "stop" "TGIFD private link removal unverified." "$target"
  # Do not restart mmdvm_bridge after TGIFD disconnect.
  # Other DVSwitch modes start mmdvm_bridge when they need it.

  # Native TGIFD temporarily owns USRP directly. Restore the normal
  # Analog_Bridge/md380 path when TGIF releases ownership.
  dmr_restore_audio || fail_json "stop" "TGIFD audio recovery unverified." "$target"
  clear_state || fail_json stop "Recovery marker cleanup failed; recovery unverified."

  # Do not pass the old PID to status_json after stop. The process was
  # already stopped, so passing the stale PID made tgif_running report true.
  ok_json "stop" "Returned to normal mode." false "$target" ""
}

status_mode() {
  ensure_dirs
  local pid target
  pid="$(find_pid)" || fail_json "check" "TGIFD process observation failed."
  target="$(read_target)"
  if [[ -n "$pid" ]]; then
    ok_json "status" "TGIFD is active." true "$target" "$pid"
  fi
  if [[ -e "$STATE_FILE" ]]; then
    ok_json "status" "TGIFD stopped; recovery remains unverified." false "$target" ""
  fi
  ok_json "status" "TGIFD is not active." false "$target" ""
}

# Genuine previous-release recovery markers still block transitions.
# Read-only compatibility observations carry no recovery authority.
if ! dmr_check_legacy_markers; then
  echo 'ERROR: Previous-release native recovery marker exists; recover before updating.' >&2
  exit 1
fi
case "${1-}" in
  start) start_mode "${2-}" ;;
  handoff) dmr_handoff_to tgifd bmtd "${2-}" ;;
  handoff-ipsc3) dmr_handoff_to tgifd ipsc3d "${2-}" "${3-}" "${4-}" ;;
  handoff-m17) dmr_handoff_to_m17 tgifd "${2-}" ;;
  resume-handoff) start_mode "${2-}" handoff "${3:-bmtd}" ;;
  tune) tune_mode "${2-}" ;;
  stop) stop_mode ;;
  status) status_mode ;;
  *) echo "Usage: $0 {start|tune|stop|status} [tg]" >&2; exit 1 ;;
esac
