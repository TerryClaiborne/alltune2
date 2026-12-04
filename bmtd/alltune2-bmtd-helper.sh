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
DVSWITCH_SH="${DVSWITCH_SH:-/opt/MMDVM_Bridge/dvswitch.sh}"
RUN_DIR="$APP_DIR/run"
LOG_DIR="$APP_DIR/logs"
PID_FILE="$RUN_DIR/alltune2-bmtd.pid"
STATE_FILE="$RUN_DIR/alltune2-bmtd.state"
TMP_CFG="$RUN_DIR/alltune2-bmtd-live.ini"
LOG_FILE="$LOG_DIR/bmtd.log"
ALLTUNE_CFG="$APP_DIR/config.ini"
DMR_TERM_GRACE_MS=500
source "$APP_DIR/bin/alltune2-dmr-lifecycle.sh" || exit 1
source "$APP_DIR/bin/alltune2-private-link.sh" || exit 1

json_escape() {
python3 - "$1" <<'JSON_ESCAPE'
import json
import sys
print(json.dumps(sys.argv[1]))
JSON_ESCAPE
}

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
  [[ -n "$target" && "$target" =~ ^[0-9]+#?$ ]]
}

listener_31100() {
  ss -H -lunp 2>/dev/null | awk '$4 ~ /:31100$/ && $0 ~ /Analog_Bridge/ {found=1} END {exit found ? 0 : 1}'
}

link_present() {
  local main_node="$1"
  local private_node="$2"
  [[ -n "$main_node" && -n "$private_node" ]] || return 1

  /usr/sbin/asterisk -rx "rpt nodes ${main_node}" 2>/dev/null \
    | grep -Eq "(^|[[:space:]])[TC]${private_node}([[:space:]]|$)"
}

clear_state() {
  rm -f "$STATE_FILE" "$PID_FILE" "$TMP_CFG"
}

status_json() {
  local ok="$1"
  local action="$2"
  local message="$3"
  local active="$4"
  local target="$5"
  local pid="$6"
  local main_node private_node link="false"

  main_node="$(read_mynode)"
  private_node="$(read_private_node)"

  if link_present "$main_node" "$private_node"; then
    link="true"
  fi

  cat <<EOF
{
  "ok": ${ok},
  "action": $(json_escape "$action"),
  "message": $(json_escape "$message"),
  "active": ${active},
  "recovery_pending": $( [[ -z "$pid" && -e "$STATE_FILE" ]] && echo true || echo false ),
  "target": $(json_escape "$target"),
  "bmtd_running": $( [[ -n "$pid" ]] && echo true || echo false ),
  "mmdvm_bridge": $(json_escape "$(service_state mmdvm_bridge)"),
  "analog_bridge": $(json_escape "$(service_state analog_bridge)"),
  "pid": $(json_escape "$pid"),
  "config_file": $(json_escape "$TMP_CFG"),
  "state_file": $(json_escape "$STATE_FILE"),
  "pid_file": $(json_escape "$PID_FILE"),
  "log_file": $(json_escape "$LOG_FILE"),
  "private_node_linked": ${link}
}
EOF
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

refresh_private_node() {
  local main_node private_node
  main_node="$(read_mynode)"
  private_node="$(read_private_node)"
  [[ -n "$main_node" && -n "$private_node" ]] || return 0

  /usr/sbin/asterisk -rx "rpt cmd ${main_node} ilink 1 ${private_node}" >/dev/null 2>&1 || true
  sleep 0.25
  /usr/sbin/asterisk -rx "rpt cmd ${main_node} ilink 3 ${private_node}" >/dev/null 2>&1 || true

  for _ in 1 2 3 4 5 6 7 8 9 10 11 12; do
    if link_present "$main_node" "$private_node"; then
      sleep 0.35
      return 0
    fi
    sleep 0.10
  done

  # If Asterisk is slow to report the token, preserve a short settle instead
  # of returning immediately and recreating the stale-link race.
  sleep 0.75
  return 0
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

native_audio_enabled() {
  local value
  value="$(read_ini_value "native_audio" "enabled" "$CFG_FILE")"
  value="${value,,}"

  case "$value" in
    1|yes|true|on) return 0 ;;
    *) return 1 ;;
  esac
}

prepare_audio_path() {
  local target="$1"

  if native_audio_enabled; then
    if ! dmr_prepare_native_audio; then
      dmr_abort_startup || fail_json "start" "BMTD audio preparation failed; recovery pending." "$target"
      fail_json "start" "BMTD audio preparation failed; recovery verified." "$target"
    fi

    refresh_private_node
    return 0
  fi

  systemctl stop mmdvm_bridge >/dev/null 2>&1 || true

  if systemctl is-active --quiet analog_bridge; then
    systemctl restart analog_bridge >/dev/null 2>&1 || true
  else
    systemctl start analog_bridge >/dev/null 2>&1 || true
  fi

  for _ in 1 2 3 4 5 6 7 8 9 10; do
    listener_31100 && break
    sleep 0.10
  done

  tune_analog_bridge_target "$target"
  refresh_private_node

  return 0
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

send_tlv_tune() {
  local target="$1"

  local port
  port=$(dmr_control_rx_port "$TMP_CFG") || return 1
  python3 - "$target" "$port" <<'BMTD_TLV_TUNE'
import socket
import sys

target = sys.argv[1].encode("ascii")

if len(target) > 255:
    raise SystemExit("target too long")

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.sendto(bytes([0x03, len(target)]) + target, ("127.0.0.1", int(sys.argv[2])))
sock.close()
BMTD_TLV_TUNE
}

start_backend() {
  local target="$1"
  ensure_dirs
  require_file "$BIN_FILE"
  require_file "$CFG_FILE"
  valid_target "$target" || fail_json "start" "Invalid BM talkgroup/private target." "$target"

  if native_audio_enabled; then
    dmr_usrp_port >/dev/null || fail_json "start" "Invalid native USRP listen port." "$target"
  fi
  local existing_pid
  existing_pid="$(find_pid)" || fail_json "start" "BMTD process observation failed." "$target"
  if [[ -z "$existing_pid" && -e "$STATE_FILE" ]]; then
    fail_json "start" "BMTD recovery pending; complete shutdown before startup." "$target"
  fi
  if [[ -z "$existing_pid" ]] && native_audio_enabled; then
    dmr_recovery_permitted || fail_json "start" "USRP ownership unknown or conflicting." "$target"
  fi
  dmr_write_state false "$target" "" || fail_json "start" "BMTD could not record startup recovery obligation." "$target"
  stop_proc || fail_json "start" "BMTD process termination unverified." "$target" "$(find_pid)"
  if ! make_live_config "$target"; then
    dmr_abort_startup || fail_json "start" "BMTD live config failed; recovery pending." "$target"
    fail_json "start" "BMTD live config failed; recovery verified." "$target"
  fi
  prepare_audio_path "$target"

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
  if ! send_tlv_tune "$target"; then
    fail_json "tune" "BMTD TLV retune failed." "$target" "$pid"
  fi
  dmr_write_state true "$target" "$pid" || fail_json "tune" "BMTD state publication failed." "$target" "$pid"
  ok_json "tune" "BMTD talkgroup updated live." true "$target" "$pid"
}

tune_analog_bridge_target() {
  local target="$1"

  if [[ ! -x "$DVSWITCH_SH" ]]; then
    fail_json "start" "dvswitch.sh is missing or not executable." "$target"
  fi

  "$DVSWITCH_SH" mode DMR >/dev/null 2>&1 || true
  "$DVSWITCH_SH" tune "$target" >/dev/null 2>&1 || {
    stop_proc || fail_json "start" "BMTD process termination unverified." "$target" "$(find_pid)"
    reset_analog_bridge_tg0
    disconnect_private_node || fail_json "start" "BMTD failed startup; private link removal unverified." "$target"
    clear_state
    fail_json "start" "Failed to tune BM target $target." "$target"
  }
}

reset_analog_bridge_tg0() {
  if [[ -x "$DVSWITCH_SH" ]]; then
    "$DVSWITCH_SH" tune 0 >/dev/null 2>&1 || true
  fi
}

stop_mode() {
  local was_native=false pid
  pid="$(find_pid)" || fail_json "stop" "BMTD process observation failed."
  if [[ -z "$pid" && ! -e "$STATE_FILE" ]]; then
    ok_json "stop" "BMTD already inactive." false "" ""
  fi

  if native_audio_enabled; then
    was_native=true
  fi

  if [[ -z "$pid" ]]; then
    # An old state marker does not prove ownership of a currently linked node.
    [[ "$(private_link_state /usr/sbin/asterisk "$(read_mynode)" "$(read_private_node)")" == absent ]] ||
      fail_json "stop" "BMTD recovery pending; private link absence not verified."
  fi
  stop_proc || fail_json "stop" "BMTD process termination unverified." "${target-}" "$(find_pid)"
  if native_audio_enabled; then
    dmr_recovery_permitted || fail_json "stop" "USRP ownership unknown or conflicting; recovery withheld." "${target-}"
  fi

  if [[ "$was_native" == "true" ]]; then
    disconnect_private_node || fail_json "stop" "BMTD private link removal unverified."
    dmr_restore_audio || fail_json "stop" "BMTD audio recovery unverified."
  else
    reset_analog_bridge_tg0
    disconnect_private_node || fail_json "stop" "BMTD private link removal unverified."
    systemctl stop mmdvm_bridge >/dev/null 2>&1 || fail_json "stop" "Could not stop MMDVM Bridge."
  fi

  clear_state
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

case "${1-}" in
  start) start_mode "${2-}" ;;
  tune) tune_mode "${2-}" ;;
  stop) stop_mode ;;
  status) status_mode ;;
  *) echo "Usage: $0 {start|tune|stop|status} [target]" >&2; exit 1 ;;
esac
