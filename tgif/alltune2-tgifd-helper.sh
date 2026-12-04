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
DVSWITCH_SH="${DVSWITCH_SH:-/opt/MMDVM_Bridge/dvswitch.sh}"
RUN_DIR="$APP_DIR/run"
LOG_DIR="$APP_DIR/logs"
PID_FILE="$RUN_DIR/alltune2-tgifd.pid"
STATE_FILE="$RUN_DIR/alltune2-tgifd.state"
LOG_FILE="$LOG_DIR/tgifd.log"
ALLTUNE_CFG="$APP_DIR/config.ini"
DMR_TERM_GRACE_MS=3000
DMR_PORT_RELEASE_INTERVAL=0.05
source "$APP_DIR/bin/alltune2-dmr-lifecycle.sh" || exit 1
source "$APP_DIR/bin/alltune2-private-link.sh" || exit 1

json_escape() {
python3 - <<'PY' "$1"
import json,sys
print(json.dumps(sys.argv[1]))
PY
}

ensure_dirs() {
  mkdir -p "$RUN_DIR" "$LOG_DIR"
  chmod 755 "$RUN_DIR" "$LOG_DIR" || true
}

write_ini_value() {
  local section="$1"
  local key="$2"
  local value="$3"
  local file="$4"
  python3 - "$section" "$key" "$value" "$file" <<'PY'
import configparser, sys
section,key,value,file=sys.argv[1:]
cp=configparser.ConfigParser(interpolation=None)
cp.optionxform=str
cp.read(file)
if section not in cp:
    cp[section] = {}
cp[section][key] = value
with open(file, 'w') as f:
    cp.write(f)
PY
}

sync_from_alltune() {
  [[ -f "$ALLTUNE_CFG" ]] || return 0
  local key mynode dvnode
  key="$(awk -F= '/^[[:space:]]*TGIF_HotspotSecurityKey[[:space:]]*=/{v=$2; sub(/;.*/,"",v); gsub(/\r/,"",v); gsub(/^[[:space:]]+|[[:space:]]+$/,"",v); print v; exit}' "$ALLTUNE_CFG" 2>/dev/null || true)"
  mynode="$(awk -F= '/^[[:space:]]*MYNODE[[:space:]]*=/{v=$2; sub(/;.*/,"",v); gsub(/\r/,"",v); gsub(/^[[:space:]]+|[[:space:]]+$/,"",v); print v; exit}' "$ALLTUNE_CFG" 2>/dev/null || true)"
  dvnode="$(awk -F= '/^[[:space:]]*DVSWITCH_NODE[[:space:]]*=/{v=$2; sub(/;.*/,"",v); gsub(/\r/,"",v); gsub(/^[[:space:]]+|[[:space:]]+$/,"",v); print v; exit}' "$ALLTUNE_CFG" 2>/dev/null || true)"
  if [[ -n "$key" && "$key" != "CHANGE_ME" ]]; then
    write_ini_value "tgif" "security_key" "$key" "$CFG_FILE"
  fi
  if [[ -n "$mynode" ]]; then
    write_ini_value "private_node" "mynode" "$mynode" "$CFG_FILE"
    write_ini_value "private_node" "enabled" "true" "$CFG_FILE"
  fi
  if [[ -n "$dvnode" ]]; then
    write_ini_value "private_node" "private_node" "$dvnode" "$CFG_FILE"
  fi
}

native_audio_enabled() {
  local enabled
  enabled="$(read_ini_value "native_audio" "enabled" "$CFG_FILE")"

  case "${enabled,,}" in
    1|true|yes|on) return 0 ;;
    *) return 1 ;;
  esac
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


link_present() {
  local main_node="$1"
  local private_node="$2"
  [[ -n "$main_node" && -n "$private_node" ]] || return 1

  # Asterisk shows connected private nodes as tokens like T<node> or C<node>.
  # Match token boundaries so a partial number cannot create a false hit.
  /usr/sbin/asterisk -rx "rpt nodes ${main_node}" 2>/dev/null \
    | grep -Eq "(^|[[:space:]])[TC]${private_node}([[:space:]]|$)"
}

clear_state() {
  rm -f "$STATE_FILE" "$PID_FILE"
}

status_json() {
  local ok="$1" action="$2" message="$3" active="$4" target="$5" pid="$6"
  local main_node private_node link="false"
  main_node="$(read_mynode)"
  private_node="$(read_private_node)"
  if link_present "$main_node" "$private_node"; then link="true"; fi
  cat <<EOF
{
  "ok": ${ok},
  "action": $(json_escape "$action"),
  "message": $(json_escape "$message"),
  "active": ${active},
  "recovery_pending": $( [[ -z "$pid" && -e "$STATE_FILE" ]] && echo true || echo false ),
  "target": $(json_escape "$target"),
  "tgif_running": $( [[ -n "$pid" ]] && echo true || echo false ),
  "mmdvm_bridge": $(json_escape "$(service_state mmdvm_bridge)"),
  "analog_bridge": $(json_escape "$(service_state analog_bridge)"),
  "pid": $(json_escape "$pid"),
  "config_file": $(json_escape "$CFG_FILE"),
  "state_file": $(json_escape "$STATE_FILE"),
  "pid_file": $(json_escape "$PID_FILE"),
  "log_file": $(json_escape "$LOG_FILE"),
  "private_node_linked": ${link}
}
EOF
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


wait_for_private_node_link() {
  local main_node private_node
  main_node="$(read_mynode)"
  private_node="$(read_private_node)"
  [[ -n "$main_node" && -n "$private_node" ]] || return 0

  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if link_present "$main_node" "$private_node"; then
      return 0
    fi
    sleep 0.25
  done

  return 0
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

send_tlv_tune() {
  local tg="$1"
  local rx_port="$2"
  python3 - "$tg" "$rx_port" <<'PY'
import socket, sys
tg = sys.argv[1].encode()
port = int(sys.argv[2])
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
pkts = [
    bytes([0x03, len(tg)]) + tg,
    bytes([0x05, len(b"txTg=" + tg)]) + (b"txTg=" + tg),
]
for pkt in pkts:
    sock.sendto(pkt, ("127.0.0.1", port))
sock.close()
PY
}


tune_analog_bridge_target() {
  local target="$1"
  [[ -x "$DVSWITCH_SH" ]] || return 0

  "$DVSWITCH_SH" mode DMR >/dev/null 2>&1 || true
  "$DVSWITCH_SH" tune "$target" >/dev/null 2>&1 || true
}

start_backend() {
  local target="$1"
  sync_from_alltune
  if native_audio_enabled; then
    dmr_usrp_port >/dev/null || fail_json "start" "Invalid native USRP listen port." "$target"
  fi
  local existing_pid
  existing_pid="$(find_pid)" || fail_json "start" "TGIFD process observation failed." "$target"
  if [[ -z "$existing_pid" && -e "$STATE_FILE" ]]; then
    fail_json "start" "TGIFD recovery pending; complete shutdown before startup." "$target"
  fi
  if [[ -z "$existing_pid" ]] && native_audio_enabled; then
    dmr_recovery_permitted || fail_json "start" "USRP ownership unknown or conflicting." "$target"
  fi
  dmr_write_state false "$target" "" || fail_json "start" "TGIFD could not record startup recovery obligation." "$target"
  stop_proc || fail_json "start" "TGIFD process termination unverified." "$target" "$(find_pid)"

  if native_audio_enabled; then
    if ! dmr_prepare_native_audio; then
      dmr_abort_startup || fail_json "start" "TGIFD audio preparation failed; recovery pending." "$target"
      fail_json "start" "TGIFD audio preparation failed; recovery verified." "$target"
    fi
  else
    systemctl stop mmdvm_bridge >/dev/null 2>&1 || fail_json "start" "Could not stop MMDVM Bridge." "$target"
    # Original TGIF bridge path.
    systemctl restart analog_bridge >/dev/null 2>&1 || true
    tune_analog_bridge_target "$target"
  fi

  if ! (
    cd "$TGIFD_DIR" || exit 1
    # TGIFD writes to log_file in tgifd.ini. Do not also redirect stdout/stderr
    # to the same file, or every TGIFD log line is duplicated.
    nohup "$BIN_FILE" "$CFG_FILE" >/dev/null 2>&1 &
  ); then
    dmr_abort_startup || fail_json "start" "TGIFD launch failed; recovery pending." "$target"
    fail_json "start" "TGIFD launch failed; recovery verified." "$target"
  fi
  local pid
  if ! pid="$(wait_for_pid)"; then
    dmr_abort_startup || fail_json "start" "TGIFD failed startup; recovery pending." "$target"
    fail_json "start" "TGIFD failed to start. Check /var/www/html/alltune2/logs/tgifd.log." "$target"
  fi

  dmr_write_state true "$target" "$pid" || fail_json "start" "TGIFD state publication failed; recovery required." "$target" "$pid"

  # Do not refresh the private DVSwitch node after TGIFD is already live.
  # On faster nodes this delayed refresh can cause a second TGIF audio blip.
  # Wait briefly for the existing TGIFD/private-node attach to settle before
  # reporting success to the web UI.
  wait_for_private_node_link

  ok_json "start" "TGIFD started." true "$target" "$pid"
}

start_mode() {
  local tg="${1-}"
  ensure_dirs
  require_file "$BIN_FILE"
  require_file "$CFG_FILE"
  [[ -n "$tg" && "$tg" =~ ^[0-9]+$ ]] || fail_json "start" "Invalid TGIF talkgroup." "$tg"
  dmr_start_allowed || fail_json "start" "TGIFD recovery pending or process observation failed." "$tg"
  write_ini_value "tgif" "startup_tg" "$tg" "$CFG_FILE"
  write_ini_value "tgif" "options" "StartRef=${tg};RelinkTime=60" "$CFG_FILE"
  local observed_pid
  observed_pid="$(find_pid)" || fail_json "start" "TGIFD process observation failed." "$tg"
  if [[ -n "$observed_pid" ]]; then
    tune_mode "$tg"
    return 0
  fi
  start_backend "$tg"
}

tune_mode() {
  local tg="${1-}"
  ensure_dirs
  require_file "$BIN_FILE"
  require_file "$CFG_FILE"
  [[ -n "$tg" && "$tg" =~ ^[0-9]+$ ]] || fail_json "tune" "Invalid TGIF talkgroup." "$tg"
  dmr_start_allowed || fail_json "tune" "TGIFD recovery pending or process observation failed." "$tg"
  write_ini_value "tgif" "startup_tg" "$tg" "$CFG_FILE"
  write_ini_value "tgif" "options" "StartRef=${tg};RelinkTime=60" "$CFG_FILE"
  sync_from_alltune

  # Fast TGIF->TGIF retune: leave Analog_Bridge, private node, and backend
  # running. The modified backend updates both local TLV and TGIF RPTO StartRef.
  local pid rxport
  pid="$(find_pid)" || fail_json "check" "TGIFD process observation failed."
  if [[ -z "$pid" ]]; then
    start_backend "$tg"
  fi
  rxport="$(dmr_control_rx_port "$CFG_FILE")" || fail_json "tune" "TGIFD control receive port unavailable." "$tg" "$pid"
  send_tlv_tune "$tg" "$rxport" || fail_json "tune" "TGIFD control send failed." "$tg" "$pid"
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
  if [[ -z "$pid" ]]; then
    # An old state marker does not prove ownership of a currently linked node.
    [[ "$(private_link_state /usr/sbin/asterisk "$(read_mynode)" "$(read_private_node)")" == absent ]] ||
      fail_json "stop" "TGIFD recovery pending; private link absence not verified."
  fi
  stop_proc || fail_json "stop" "TGIFD process termination unverified." "${target-}" "$(find_pid)"
  if native_audio_enabled; then
    dmr_recovery_permitted || fail_json "stop" "USRP ownership unknown or conflicting; recovery withheld." "${target-}"
  fi
  disconnect_private_node || fail_json "stop" "TGIFD private link removal unverified." "$target"
  # Do not restart mmdvm_bridge after TGIFD disconnect.
  # Other DVSwitch modes start mmdvm_bridge when they need it.

  # Native TGIFD temporarily owns USRP directly. Restore the normal
  # Analog_Bridge/md380 path when TGIF releases ownership.
  if native_audio_enabled; then
    dmr_restore_audio || fail_json "stop" "TGIFD audio recovery unverified." "$target"
  else
    systemctl stop mmdvm_bridge >/dev/null 2>&1 || fail_json "stop" "Could not stop MMDVM Bridge." "$target"
  fi
  clear_state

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

case "${1-}" in
  start) start_mode "${2-}" ;;
  tune) tune_mode "${2-}" ;;
  stop) stop_mode ;;
  status) status_mode ;;
  *) echo "Usage: $0 {start|tune|stop|status} [tg]" >&2; exit 1 ;;
esac
