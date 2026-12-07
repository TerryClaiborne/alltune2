#!/bin/bash
set -euo pipefail

APP_DIR="${APP_DIR:-/var/www/html/alltune2}"
IPSC3D_DIR="${IPSC3D_DIR:-$APP_DIR/ipsc3}"
CFG_FILE="${CFG_FILE:-$IPSC3D_DIR/config/ipsc3d.ini}"
default_backend_binary() {
  local arch
  arch="$(dpkg --print-architecture 2>/dev/null || uname -m 2>/dev/null || true)"

  case "$arch" in
    amd64|x86_64)
      printf '%s\n' "$IPSC3D_DIR/bin/ipsc3d-amd64"
      ;;
    arm64|aarch64)
      printf '%s\n' "$IPSC3D_DIR/bin/ipsc3d-arm64"
      ;;
    *)
      echo "Unsupported architecture for IPSC3D helper: ${arch:-unknown}. Supported: arm64/aarch64 and amd64/x86_64." >&2
      return 1
      ;;
  esac
}

BIN_FILE="${BIN_FILE:-$(default_backend_binary)}" || exit 1
RUN_DIR="$APP_DIR/run"
LOG_DIR="$APP_DIR/logs"
PID_FILE="$RUN_DIR/alltune2-ipsc3d.pid"
STATE_FILE="/run/alltune2-ipsc3d.state"
LOG_FILE="$LOG_DIR/ipsc3d.log"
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
  [[ -f "$ALLTUNE_CFG" ]] || return 0
  local mynode dvnode
  local -a updates=()

  mynode="$(awk -F= '/^[[:space:]]*MYNODE[[:space:]]*=/{v=$2; sub(/;.*/,"",v); gsub(/\r/,"",v); gsub(/^[[:space:]]+|[[:space:]]+$/,"",v); print v; exit}' "$ALLTUNE_CFG" 2>/dev/null || true)"
  dvnode="$(awk -F= '/^[[:space:]]*DVSWITCH_NODE[[:space:]]*=/{v=$2; sub(/;.*/,"",v); gsub(/\r/,"",v); gsub(/^[[:space:]]+|[[:space:]]+$/,"",v); print v; exit}' "$ALLTUNE_CFG" 2>/dev/null || true)"

  if [[ -n "$mynode" ]]; then
    updates+=(private_node mynode "$mynode" private_node enabled true)
  fi

  if [[ -n "$dvnode" ]]; then
    updates+=(private_node private_node "$dvnode")
  fi
  dmr_write_ini_values "$CFG_FILE" "${updates[@]}"
}

m17_running() {
  local observation
  # A single exact process scan; an unsuccessful observation is not idle.
  observation=$(/usr/bin/python3 "$APP_DIR/bin/alltune2-dmr-process.py" m17-presence) || return 0
  [[ "$observation" != absent ]]
}

read_target() {
  read_ini_value "ipsc3" "startup_tg" "$CFG_FILE"
}

normalize_server() {
  case "${1:-us}" in
    us|vk|freedmr_uk|uk|nz) echo "${1:-us}" ;;
    *) return 1 ;;
  esac
}

read_server() {
  local server
  server="$(read_ini_value "ipsc3" "server" "$CFG_FILE")"
  normalize_server "${server:-us}" || echo "us"
}

server_section() {
  case "$1" in
    us)         echo "server_us" ;;
    vk)         echo "server_vk" ;;
    freedmr_uk) echo "server_freedmr_uk" ;;
    uk)         echo "server_uk" ;;
    nz)         echo "server_nz" ;;
    *) return 1 ;;
  esac
}

apply_server_profile() {
  local server="$1"
  local section host port key

  server="$(normalize_server "$server")"     || fail_json "server" "Invalid IPSC3 server." "$(read_target)" "$(find_pid)"

  section="$(server_section "$server")"
  host="$(read_ini_value "$section" "host" "$CFG_FILE")"
  port="$(read_ini_value "$section" "port" "$CFG_FILE")"
  key="$(read_ini_value "$section" "security_key" "$CFG_FILE")"

  [[ -n "$host" ]] || fail_json "server" "IPSC3 server host is missing for $server." "$(read_target)" "$(find_pid)"
  [[ "$port" =~ ^[0-9]+$ ]] || fail_json "server" "Invalid IPSC3 server port for $server." "$(read_target)" "$(find_pid)"
  [[ -n "$key" ]] || fail_json "server" "IPSC3 security key is missing for $server." "$(read_target)" "$(find_pid)"

  dmr_write_ini_values "$CFG_FILE" ipsc3 server "$server" ipsc3 host "$host" \
    ipsc3 port "$port" ipsc3 security_key "$key" ||
    fail_json "server" "IPSC3 server configuration update failed." "$(read_target)" "$(find_pid)"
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
  dmr_status_json ipsc3d_running "$CFG_FILE" "$@"
}

fail_json() {
  local action="$1" message="$2" target="${3-}" pid="${4-}"
  status_json false "$action" "$message" false "$target" "$pid"
  exit 1
}

ok_json() {
  local action="$1" message="$2" active="$3" target="${4-}" pid="${5-}"
  status_json true "$action" "$message" "$active" "$target" "$pid" "${6:-null}" "${7:-}" "${8:-null}"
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
  /usr/bin/python3 "$APP_DIR/bin/alltune2-native-control.py" "$3" "$4" "$1" "$2" >/dev/null 2>&1
}

valid_tune_target() {
  [[ "$1" =~ ^[0-9]{1,8}$ ]] && (( 10#$1 >= 1 && 10#$1 <= 16777215 ))
}

write_tune_settings() {
  # One private INI replacement for the related target and slot values.
  python3 - "$CFG_FILE" "$1" "$2" <<'PY'
import configparser, os, stat, sys, tempfile
path, tg, slot = sys.argv[1:]
cp = configparser.ConfigParser(interpolation=None)
cp.optionxform = str
with open(path) as f:
    cp.read_file(f)
if not cp.has_section('ipsc3'):
    cp.add_section('ipsc3')
cp['ipsc3']['startup_tg'] = tg
cp['ipsc3']['default_slot'] = slot
cp['ipsc3']['options'] = ''
meta = os.stat(path, follow_symlinks=False)
if not stat.S_ISREG(meta.st_mode):
    raise ValueError('Expected regular private configuration')
fd, tmp = tempfile.mkstemp(prefix='.ipsc3-tune-', dir=os.path.dirname(path))
try:
    with os.fdopen(fd, 'w') as f:
        os.fchown(f.fileno(), meta.st_uid, meta.st_gid)
        os.fchmod(f.fileno(), stat.S_IMODE(meta.st_mode))
        cp.write(f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
finally:
    if os.path.exists(tmp):
        os.unlink(tmp)
PY
}



start_backend() {
  local target="$1" handoff="${2-}" source="${3-}"
  local audio_check
  audio_check=$(/usr/bin/python3 "$APP_DIR/bin/alltune2-native-config-check.py" ipsc3d "$CFG_FILE") ||
    fail_json start "${audio_check:-Native audio configuration validation unavailable.}" "$target"
  if m17_running; then
    fail_json "start" "M17D is still present; IPSC3D not started." "$target" "$(find_pid)"
  fi
  sync_from_alltune || fail_json "start" "IPSC3D configuration synchronization failed." "$target"
  dmr_usrp_port >/dev/null || fail_json "start" "Invalid native USRP listen port." "$target"
  local existing_pid
  existing_pid="$(find_pid)" || fail_json "start" "IPSC3D process observation failed." "$target"
  if [[ "$handoff" == handoff ]]; then
    dmr_resume_allowed "$target" "$source" || fail_json start "IPSC3D handoff state unverified; recovery pending." "$target"
  elif [[ -z "$existing_pid" && -e "$STATE_FILE" ]]; then
    fail_json "start" "IPSC3D recovery pending; complete shutdown before startup." "$target"
  fi
  if [[ -z "$existing_pid" ]]; then
    dmr_recovery_permitted || fail_json "start" "USRP ownership unknown or conflicting." "$target"
  fi
  dmr_write_state false "$target" "" "$source" "${DMR_HANDOFF_LINK:-absent}" || fail_json "start" "IPSC3D could not record startup recovery obligation." "$target"
  stop_proc || fail_json "start" "IPSC3D process termination unverified." "$target" "$(find_pid)"

  if [[ "$handoff" == handoff ]]; then
    dmr_handoff_resume_audio "$target" "$source" || fail_json start "IPSC3D handoff audio release unverified; recovery pending." "$target"
  else
    # Server changes restart the daemon. Until the shared retained-link
    # handoff supports this transition, retire the old private link safely.
    if [[ -n "$existing_pid" ]]; then
      disconnect_private_node || fail_json "start" "IPSC3D old link removal unverified; recovery pending." "$target"
    fi
    if ! dmr_prepare_native_audio; then
      dmr_abort_startup || fail_json "start" "IPSC3D audio preparation failed; recovery pending." "$target"
      fail_json "start" "IPSC3D audio preparation failed; recovery verified." "$target"
    fi
  fi

  if ! (
    cd "$IPSC3D_DIR" || exit 1
    # IPSC3D writes to log_file in ipsc3d.ini. Do not also redirect stdout/stderr
    # to the same file, or every IPSC3D log line is duplicated.
    nohup "$BIN_FILE" "$CFG_FILE" --managed-private-link >/dev/null 2>&1 &
  ); then
    dmr_abort_startup || fail_json "start" "IPSC3D launch failed; recovery pending." "$target"
    fail_json "start" "IPSC3D launch failed; recovery verified." "$target"
  fi
  local pid
  if ! pid="$(wait_for_pid)"; then
    dmr_abort_startup || fail_json "start" "IPSC3D failed startup; recovery pending." "$target"
    fail_json "start" "IPSC3D failed to start. Check /var/www/html/alltune2/logs/ipsc3d.log." "$target"
  fi

  if ! wait_for_native_usrp_ready "$pid"; then
      dmr_abort_startup || fail_json "start" "IPSC3D USRP readiness failed; recovery pending." "$target"
      fail_json "start" "IPSC3D USRP readiness failed; recovery verified." "$target"
    fi
    # A bound socket is not a completed login/activation. Use the existing
    # nonce and exact PID query before declaring this native startup ready.
    local ready_port ready_slot ready_result ready_pid ready=false
    ready_slot=$(read_ini_value ipsc3 default_slot "$CFG_FILE")
    if ready_port=$(dmr_control_rx_port "$CFG_FILE"); then
      for _ in {1..12}; do
        ready_pid=$(find_pid) || break
        [[ "$ready_pid" == "$pid" ]] || break
        if ready_result=$(read_native_target "$ready_port" "$pid") &&
           [[ "$ready_result" == "$target $ready_slot" ]]; then
          ready=true
          break
        fi
        sleep 0.10
      done
    fi
    if [[ "$ready" != true ]]; then
      dmr_abort_startup || fail_json "start" "IPSC3D target readiness failed; recovery pending." "$target"
      fail_json "start" "IPSC3D target readiness failed; recovery verified." "$target"
    fi
  dmr_write_state true "$target" "$pid" || fail_json "start" "IPSC3D state publication failed; recovery required." "$target" "$pid"

  ok_json "start" "IPSC3D started." true "$target" "$pid" false
}

start_mode() {
  local tg="${1-}" slot="${2-}" server="${3-us}"
  local previous_server

  ensure_dirs
  require_file "$BIN_FILE"
  require_file "$CFG_FILE"

  valid_tune_target "$tg" || fail_json "start" "Invalid IPSC3 talkgroup." "$tg"
  tg="$((10#$tg))"
  [[ "$slot" =~ ^[12]$ ]] || fail_json "start" "Invalid IPSC3 timeslot. Use 1 or 2." "$tg"

  server="$(normalize_server "$server")"     || fail_json "start" "Invalid IPSC3 server." "$tg"

  dmr_start_allowed || fail_json "start" "IPSC3D recovery pending or process observation failed." "$tg"
  previous_server="$(read_server)"
  local observed_pid
  observed_pid="$(find_pid)" || fail_json "start" "IPSC3D process observation failed." "$tg"
  if [[ -n "$observed_pid" && "$previous_server" == "$server" ]]; then
    tune_mode "$tg" "$slot" "$server"
    return 0
  fi
  apply_server_profile "$server"
  write_tune_settings "$tg" "$slot" || fail_json "start" "IPSC3D target configuration update failed." "$tg"

  start_backend "$tg"
}

resume_handoff_mode() {
  local tg="${1-}" source="${2-}" slot="${3-}" server="${4-}"
  ensure_dirs
  require_file "$BIN_FILE"
  require_file "$CFG_FILE"
  valid_tune_target "$tg" || fail_json start 'Invalid IPSC3 handoff target.' "$tg"
  tg=$((10#$tg))
  [[ "$slot" =~ ^[12]$ ]] || fail_json start 'Invalid IPSC3 handoff slot.' "$tg"
  server=$(normalize_server "$server") || fail_json start 'Invalid IPSC3 handoff server.' "$tg"
  dmr_resume_allowed "$tg" "$source" || fail_json start 'IPSC3D handoff state unverified; recovery pending.' "$tg"
  apply_server_profile "$server"
  write_tune_settings "$tg" "$slot" || fail_json start 'IPSC3D handoff configuration update failed.' "$tg"
  start_backend "$tg" handoff "$source"
}

tune_mode() {
  local tg="${1-}" slot="${2-}" server="${3-us}"
  local previous_server pid rxport

  ensure_dirs
  require_file "$BIN_FILE"
  require_file "$CFG_FILE"

  valid_tune_target "$tg" || fail_json "tune" "Invalid IPSC3 talkgroup." "$tg"
  tg="$((10#$tg))"
  [[ "$slot" =~ ^[12]$ ]] || fail_json "tune" "Invalid IPSC3 timeslot. Use 1 or 2." "$tg"

  server="$(normalize_server "$server")"     || fail_json "tune" "Invalid IPSC3 server." "$tg"

  dmr_start_allowed || fail_json "tune" "IPSC3D recovery pending or process observation failed." "$tg"
  previous_server="$(read_server)"
  pid="$(find_pid)" || fail_json "check" "IPSC3D process observation failed."

  if [[ -z "$pid" || "$previous_server" != "$server" ]]; then
    apply_server_profile "$server"
    write_tune_settings "$tg" "$slot" || fail_json "tune" "IPSC3D target configuration update failed." "$tg" "$pid"
    start_backend "$tg"
    return 0
  fi

  # Native same-server retune: apply TG and slot in one local transaction.
  # Do not persist the requested target or publish success before its reply.
  rxport="$(dmr_control_rx_port "$CFG_FILE")" || fail_json "tune" "IPSC3D control receive port unavailable." "$tg" "$pid"
  send_native_tune "$tg" "$slot" "$rxport" "$pid" || fail_json tune "IPSC3D retune rejected or outcome unverified." "$(read_target)" "$pid"
  write_tune_settings "$tg" "$slot" || fail_json tune "IPSC3D retune applied but configuration publication failed." "$tg" "$pid"
  dmr_write_state true "$tg" "$pid" || fail_json tune "IPSC3D state publication failed." "$tg" "$pid"
  ok_json tune "IPSC3 talkgroup updated live." true "$tg" "$pid" true "$slot" true

}

stop_mode() {
  local pid target
  target="$(read_target)"
  pid="$(find_pid)" || fail_json "stop" "IPSC3D process observation failed." "$target"
  if [[ -z "$pid" && ! -e "$STATE_FILE" ]]; then
    ok_json "stop" "IPSC3D already inactive." false "$target" ""
  fi
  stop_proc || fail_json "stop" "IPSC3D process termination unverified." "${target-}" "$(find_pid)"
  dmr_recovery_permitted || fail_json "stop" "USRP ownership unknown or conflicting; recovery withheld." "${target-}"
  dmr_retire_stopped_private_link ipsc3d || fail_json "stop" "IPSC3D private link removal unverified." "$target"

  # Do not restart mmdvm_bridge after IPSC3D disconnect.
  # Other DVSwitch modes start mmdvm_bridge when they need it.

  # Native IPSC3D temporarily owns the USRP audio path. Restore the
  # normal Analog_Bridge/md380 path when IPSC3D releases ownership.
  dmr_restore_audio || fail_json "stop" "IPSC3D audio recovery unverified." "$target"
  clear_state || fail_json stop "Recovery marker cleanup failed; recovery unverified."

  # Do not pass the old PID to status_json after stop. The process was
  # already stopped, so passing the stale PID made ipsc3d_running report true.
  ok_json "stop" "Returned to normal mode." false "$target" ""
}

# No write or replay of an uncertain retune: ask the running client for its
# actual local target/slot. A nonce and expected PID prevent stale replies.
read_native_target() {
  /usr/bin/python3 "$APP_DIR/bin/alltune2-native-control.py" "$1" "$2" 2>/dev/null
}

status_mode() {
  ensure_dirs
  local pid target
  pid="$(find_pid)" || fail_json "check" "IPSC3D process observation failed."
  target="$(read_target)"
  if [[ -n "$pid" ]]; then
    local port result actual slot saved_slot confirmed_pid
      saved_slot="$(read_ini_value ipsc3 default_slot "$CFG_FILE")"
      if port="$(dmr_control_rx_port "$CFG_FILE")" && result="$(read_native_target "$port" "$pid")" &&
         confirmed_pid="$(find_pid)" && [[ "$confirmed_pid" == "$pid" ]]; then
        read -r actual slot <<< "$result"
        if [[ "$actual" == "$target" && "$slot" == "$saved_slot" ]]; then
          ok_json "status" "IPSC3D local target verified." true "$actual" "$pid" true "$slot" true
        fi
        ok_json "status" "IPSC3D running target differs from saved settings; explicit retune required to synchronize." true "$actual" "$pid" true "$slot" false
      fi
      ok_json "status" "IPSC3D running; local target unverified." true "$target" "$pid" false
  fi
  if [[ -e "$STATE_FILE" ]]; then
    ok_json "status" "IPSC3D stopped; recovery remains unverified." false "$target" ""
  fi
  ok_json "status" "IPSC3D is not active." false "$target" ""
}

# Genuine previous-release recovery markers still block transitions.
# Read-only compatibility observations carry no recovery authority.
if ! dmr_check_legacy_markers; then
  echo 'ERROR: Previous-release native recovery marker exists; recover before updating.' >&2
  exit 1
fi
case "${1-}" in
  handoff-bm) dmr_handoff_to ipsc3d bmtd "${2-}" ;;
  handoff-tgif) dmr_handoff_to ipsc3d tgifd "${2-}" ;;
  handoff-m17) dmr_handoff_to_m17 ipsc3d "${2-}" ;;
  resume-handoff) resume_handoff_mode "${2-}" "${3-}" "${4-}" "${5-}" ;;
  start) start_mode "${2-}" "${3-}" "${4-us}" ;;
  tune) tune_mode "${2-}" "${3-}" "${4-us}" ;;
  stop) stop_mode ;;
  status) status_mode ;;
  *) echo "Usage: $0 {start|tune|stop|status} [tg] [slot]" >&2; exit 1 ;;
esac
