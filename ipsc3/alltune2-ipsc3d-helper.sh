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
DVSWITCH_SH="${DVSWITCH_SH:-/opt/MMDVM_Bridge/dvswitch.sh}"
RUN_DIR="$APP_DIR/run"
LOG_DIR="$APP_DIR/logs"
PID_FILE="$RUN_DIR/alltune2-ipsc3d.pid"
STATE_FILE="$RUN_DIR/alltune2-ipsc3d.state"
LOG_FILE="$LOG_DIR/ipsc3d.log"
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
  local mynode dvnode

  mynode="$(awk -F= '/^[[:space:]]*MYNODE[[:space:]]*=/{v=$2; sub(/;.*/,"",v); gsub(/\r/,"",v); gsub(/^[[:space:]]+|[[:space:]]+$/,"",v); print v; exit}' "$ALLTUNE_CFG" 2>/dev/null || true)"
  dvnode="$(awk -F= '/^[[:space:]]*DVSWITCH_NODE[[:space:]]*=/{v=$2; sub(/;.*/,"",v); gsub(/\r/,"",v); gsub(/^[[:space:]]+|[[:space:]]+$/,"",v); print v; exit}' "$ALLTUNE_CFG" 2>/dev/null || true)"

  if [[ -n "$mynode" ]]; then
    write_ini_value "private_node" "mynode" "$mynode" "$CFG_FILE"
    write_ini_value "private_node" "enabled" "true" "$CFG_FILE"
  fi

  if [[ -n "$dvnode" ]]; then
    write_ini_value "private_node" "private_node" "$dvnode" "$CFG_FILE"
  fi
}

m17_running() {
  local state exe path m17bin
  state="$(systemctl show alltune2-m17d.service -p ActiveState --value 2>/dev/null || true)"
  if [[ "$state" == active || "$state" == activating || "$state" == deactivating || "$state" == reloading ]]; then
    return 0
  fi
  for m17bin in "$APP_DIR/m17d/bin/m17d-arm64" "$APP_DIR/m17d/bin/m17amd64"; do
    for exe in /proc/[0-9]*/exe; do
      [[ -e "$exe" ]] || continue
      path="$(readlink -f "$exe" 2>/dev/null || true)"
      [[ "$path" == "$m17bin" ]] && return 0
    done
  done
  return 1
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

  write_ini_value "ipsc3" "server" "$server" "$CFG_FILE"
  write_ini_value "ipsc3" "host" "$host" "$CFG_FILE"
  write_ini_value "ipsc3" "port" "$port" "$CFG_FILE"
  write_ini_value "ipsc3" "security_key" "$key" "$CFG_FILE"
}

native_audio_enabled() {
  local enabled
  enabled="$(read_ini_value "native_audio" "enabled" "$CFG_FILE")"

  case "${enabled,,}" in
    1|true|yes|on) return 0 ;;
    *) return 1 ;;
  esac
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
  local verified="${7:-null}" slot="${8:-}" matches="${9:-null}"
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
  "target_verified": ${verified},
  "slot": $(json_escape "$slot"),
  "target_config_matches": ${matches},
  "ipsc3d_running": $( [[ -n "$pid" ]] && echo true || echo false ),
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
  status_json true "$action" "$message" "$active" "$target" "$pid" "${6:-null}" "${7:-}" "${8:-null}"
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
  local tg="$1" slot="$2" rx_port="$3" native="${4:-false}"
  python3 - "$tg" "$slot" "$rx_port" "$native" <<'PY'
import secrets, socket, sys, time
text, slot, port, native = sys.argv[1:]
if not text.isascii() or not text.isdigit() or len(text) > 8 or not 1 <= int(text) <= 16777215 or slot not in ('1', '2'):
    sys.exit('Invalid IPSC3 retune target')
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
    sock.connect(('127.0.0.1', int(port)))
    if native == 'true':
        request_id = secrets.token_hex(16)
        issued = time.monotonic_ns()
        payload = f'{request_id}:{issued}:{int(text)}:{slot}'.encode('ascii')
        sock.send(bytes([0x09, len(payload)]) + payload)
        # Single send: never retry an operation with an unknown outcome.
        deadline = time.monotonic() + 3.0
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError()
                sock.settimeout(remaining)
                reply = sock.recv(512)
                prefix = (request_id + ':').encode('ascii')
                if len(reply) < 2 or reply[0] != 0x0a or reply[1] != len(reply)-2 or not reply[2:].startswith(prefix):
                    continue
                result = reply[2+len(prefix):]
                if result != b'applied':
                    sys.exit('IPSC3 local retune rejected or incomplete')
                break
        except OSError:
            sys.exit('IPSC3 local retune outcome unverified')
    else:
        tg, slot = text.encode(), slot.encode()
        for tag, payload in ((0x03, tg), (0x05, b'txTg='+tg), (0x05, b'txSlot='+slot)):
            sock.send(bytes([tag, len(payload)]) + payload)
PY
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


tune_analog_bridge_target() {
  local target="$1"
  [[ -x "$DVSWITCH_SH" ]] || return 0

  "$DVSWITCH_SH" mode DMR >/dev/null 2>&1 || true
  "$DVSWITCH_SH" tune "$target" >/dev/null 2>&1 || true
}

start_backend() {
  local target="$1"
  if m17_running; then
    fail_json "start" "M17D is still present; IPSC3D not started." "$target" "$(find_pid)"
  fi
  sync_from_alltune
  if native_audio_enabled; then
    dmr_usrp_port >/dev/null || fail_json "start" "Invalid native USRP listen port." "$target"
  fi
  local existing_pid
  existing_pid="$(find_pid)" || fail_json "start" "IPSC3D process observation failed." "$target"
  if [[ -z "$existing_pid" && -e "$STATE_FILE" ]]; then
    fail_json "start" "IPSC3D recovery pending; complete shutdown before startup." "$target"
  fi
  if [[ -z "$existing_pid" ]] && native_audio_enabled; then
    dmr_recovery_permitted || fail_json "start" "USRP ownership unknown or conflicting." "$target"
  fi
  dmr_write_state false "$target" "" || fail_json "start" "IPSC3D could not record startup recovery obligation." "$target"
  stop_proc || fail_json "start" "IPSC3D process termination unverified." "$target" "$(find_pid)"

  if native_audio_enabled; then
    if ! dmr_prepare_native_audio; then
      dmr_abort_startup || fail_json "start" "IPSC3D audio preparation failed; recovery pending." "$target"
      fail_json "start" "IPSC3D audio preparation failed; recovery verified." "$target"
    fi
  else
    systemctl stop mmdvm_bridge >/dev/null 2>&1 || fail_json "start" "Could not stop MMDVM Bridge." "$target"
    # Original IPSC3 audio path.
    systemctl restart analog_bridge >/dev/null 2>&1 || true
    tune_analog_bridge_target "$target"
  fi

  if ! (
    cd "$IPSC3D_DIR" || exit 1
    # IPSC3D writes to log_file in ipsc3d.ini. Do not also redirect stdout/stderr
    # to the same file, or every IPSC3D log line is duplicated.
    nohup "$BIN_FILE" "$CFG_FILE" >/dev/null 2>&1 &
  ); then
    dmr_abort_startup || fail_json "start" "IPSC3D launch failed; recovery pending." "$target"
    fail_json "start" "IPSC3D launch failed; recovery verified." "$target"
  fi
  local pid
  if ! pid="$(wait_for_pid)"; then
    dmr_abort_startup || fail_json "start" "IPSC3D failed startup; recovery pending." "$target"
    fail_json "start" "IPSC3D failed to start. Check /var/www/html/alltune2/logs/ipsc3d.log." "$target"
  fi

  dmr_write_state true "$target" "$pid" || fail_json "start" "IPSC3D state publication failed; recovery required." "$target" "$pid"

  # Do not refresh the private DVSwitch node after IPSC3D is already live.
  # On faster nodes this delayed refresh can cause a second IPSC3 audio blip.
  # Wait briefly for the existing IPSC3D/private-node attach to settle before
  # reporting success to the web UI.
  wait_for_private_node_link

  # Process/link startup is not yet a verified local target observation.
  if native_audio_enabled; then
    ok_json "start" "IPSC3D started." true "$target" "$pid" false
  fi
  ok_json "start" "IPSC3D started." true "$target" "$pid"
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
    sync_from_alltune
    start_backend "$tg"
    return 0
  fi

  # Native same-server retune: apply TG and slot in one local transaction.
  # Do not persist the requested target or publish success before its reply.
  rxport="$(dmr_control_rx_port "$CFG_FILE")" || fail_json "tune" "IPSC3D control receive port unavailable." "$tg" "$pid"
  local native=false
  if native_audio_enabled; then
    native=true
  else
    # Preserve the existing legacy path and its bridge configuration sync.
    apply_server_profile "$server"
    write_tune_settings "$tg" "$slot" || fail_json "tune" "IPSC3D target configuration update failed." "$tg" "$pid"
    sync_from_alltune
  fi
  send_tlv_tune "$tg" "$slot" "$rxport" "$native" || fail_json "tune" "IPSC3D retune rejected or outcome unverified." "$(read_target)" "$pid"
  if [[ "$native" == true ]]; then
    write_tune_settings "$tg" "$slot" || fail_json "tune" "IPSC3D retune applied but configuration publication failed." "$tg" "$pid"
  fi
  dmr_write_state true "$tg" "$pid" || fail_json "tune" "IPSC3D state publication failed." "$tg" "$pid"

  if [[ "$native" == true ]]; then
    ok_json "tune" "IPSC3 talkgroup updated live." true "$tg" "$pid" true "$slot" true
  fi
  ok_json "tune" "IPSC3 talkgroup updated live." true "$tg" "$pid"
}

stop_mode() {
  local pid target
  target="$(read_target)"
  pid="$(find_pid)" || fail_json "stop" "IPSC3D process observation failed." "$target"
  if [[ -z "$pid" && ! -e "$STATE_FILE" ]]; then
    ok_json "stop" "IPSC3D already inactive." false "$target" ""
  fi
  if [[ -z "$pid" ]]; then
    # An old state marker does not prove ownership of a currently linked node.
    [[ "$(private_link_state /usr/sbin/asterisk "$(read_mynode)" "$(read_private_node)")" == absent ]] ||
      fail_json "stop" "IPSC3D recovery pending; private link absence not verified."
  fi
  stop_proc || fail_json "stop" "IPSC3D process termination unverified." "${target-}" "$(find_pid)"
  if native_audio_enabled; then
    dmr_recovery_permitted || fail_json "stop" "USRP ownership unknown or conflicting; recovery withheld." "${target-}"
  fi
  disconnect_private_node || fail_json "stop" "IPSC3D private link removal unverified." "$target"

  # Do not restart mmdvm_bridge after IPSC3D disconnect.
  # Other DVSwitch modes start mmdvm_bridge when they need it.

  # Native IPSC3D temporarily owns the USRP audio path. Restore the
  # normal Analog_Bridge/md380 path when IPSC3D releases ownership.
  if native_audio_enabled; then
    dmr_restore_audio || fail_json "stop" "IPSC3D audio recovery unverified." "$target"
  else
    systemctl stop mmdvm_bridge >/dev/null 2>&1 || fail_json "stop" "Could not stop MMDVM Bridge." "$target"
  fi
  clear_state

  # Do not pass the old PID to status_json after stop. The process was
  # already stopped, so passing the stale PID made ipsc3d_running report true.
  ok_json "stop" "Returned to normal mode." false "$target" ""
}

# No write or replay of an uncertain retune: ask the running client for its
# actual local target/slot. A nonce and expected PID prevent stale replies.
read_native_target() {
  python3 - "$1" "$2" <<'PYQUERY'
import secrets, socket, sys, time
port, expected_pid = map(int, sys.argv[1:])
nonce = secrets.token_hex(16).encode('ascii')
prefix = nonce + b':state:'
try:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(('127.0.0.1', port))
        sock.send(bytes([0x0b, len(nonce)]) + nonce)
        deadline = time.monotonic() + 0.5
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError()
            sock.settimeout(remaining)
            reply = sock.recv(512)
            if len(reply) < 2 or reply[0] != 0x0a or reply[1] != len(reply)-2 or not reply[2:].startswith(prefix):
                continue
            fields = reply[2+len(prefix):].split(b':')
            if len(fields) != 3 or not all(x.isdigit() and len(x) <= 10 for x in fields):
                continue
            pid, tg, slot = map(int, fields)
            if pid != expected_pid:
                continue
            if not 1 <= tg <= 16777215 or slot not in (1, 2):
                sys.exit(1)
            print(tg, slot)
            break
except (OSError, ValueError):
    sys.exit(1)
PYQUERY
}

status_mode() {
  ensure_dirs
  local pid target
  pid="$(find_pid)" || fail_json "check" "IPSC3D process observation failed."
  target="$(read_target)"
  if [[ -n "$pid" ]]; then
    if native_audio_enabled; then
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
    ok_json "status" "IPSC3D is active." true "$target" "$pid"
  fi
  if [[ -e "$STATE_FILE" ]]; then
    ok_json "status" "IPSC3D stopped; recovery remains unverified." false "$target" ""
  fi
  ok_json "status" "IPSC3D is not active." false "$target" ""
}

case "${1-}" in
  start) start_mode "${2-}" "${3-}" "${4-us}" ;;
  tune) tune_mode "${2-}" "${3-}" "${4-us}" ;;
  stop) stop_mode ;;
  status) status_mode ;;
  *) echo "Usage: $0 {start|tune|stop|status} [tg] [slot]" >&2; exit 1 ;;
esac
