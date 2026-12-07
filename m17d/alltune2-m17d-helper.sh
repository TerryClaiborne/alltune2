#!/usr/bin/env bash
# Root-only backend boundary. Invoke via the dedicated sudoers entry only.
set -euo pipefail
UNIT=alltune2-m17d.service
WRAPPER=/var/www/html/alltune2/m17d/alltune2-m17d-runner.sh

case "$(/usr/bin/uname -m)" in
  aarch64|arm64)
    BINARY=/var/www/html/alltune2/m17d/bin/m17d-arm64
    ;;
  x86_64|amd64)
    BINARY=/var/www/html/alltune2/m17d/bin/m17amd64
    ;;
  *)
    echo "Unsupported architecture for M17D: $(/usr/bin/uname -m)" >&2
    exit 1
    ;;
esac

READY_FILE=/run/alltune2-m17-ready
STATE_FILE=/var/www/html/alltune2/run/alltune2-m17d.state
HOSTS_URL=https://m17-project.github.io/hostfiles/M17Hosts.json
# M17D-HELPER-CONFIG-DRIVEN-20261125
M17D_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
M17D_CONFIG="$M17D_ROOT/config/m17d.ini"
source "$M17D_ROOT/../bin/alltune2-private-link.sh" || exit 1
source "$M17D_ROOT/../bin/alltune2-m17-recovery.sh" || exit 1
source "$M17D_ROOT/../bin/alltune2-dmr-lifecycle.sh" || exit 1
read_mynode(){ printf '%s\n' "$M17_NODE"; }
read_private_node(){ printf '%s\n' "$M17_PRIVATE"; }


[[ -r "$M17D_CONFIG" ]] || {
  echo "M17D config missing: $M17D_CONFIG" >&2
  exit 1
}
mapfile -d '' -t fields < <(m17_read_config_fields "$M17D_CONFIG" \
  private_node.mynode private_node.private_node private_node.asterisk_bin \
  private_node.analog_bridge_service 'native_audio.usrp_listen_port|usrp.listen_port' \
  runtime.ready_file runtime.retune_file runtime.retune_ack_file runtime.state_file)
[[ ${#fields[@]} -eq 9 ]] || { echo 'M17D configuration snapshot failed' >&2; exit 1; }
M17_NODE=${fields[0]}
M17_PRIVATE=${fields[1]}
ASTERISK_BIN=${fields[2]:-/usr/sbin/asterisk}
ANALOG_BRIDGE_SERVICE=${fields[3]:-analog_bridge}
USRP_LISTEN_PORT=${fields[4]}
READY_FILE=${fields[5]:-/run/alltune2-m17-ready}
RETUNE_FILE=${fields[6]:-/run/alltune2-m17-retune}
RETUNE_ACK_FILE=${fields[7]:-/run/alltune2-m17-retune-ack}
STATE_FILE=${fields[8]:-/var/www/html/alltune2/run/alltune2-m17d.state}
unset fields

[[ "$M17_NODE" =~ ^[0-9]+$ ]] || {
  echo "M17D mynode missing or invalid in $M17D_CONFIG" >&2
  exit 1
}

[[ "$M17_PRIVATE" =~ ^[0-9]+$ ]] || {
  echo "M17D private_node missing or invalid in $M17D_CONFIG" >&2
  exit 1
}

[[ -x "$ASTERISK_BIN" ]] || {
  echo "M17D Asterisk binary missing or invalid: $ASTERISK_BIN" >&2
  exit 1
}

[[ -n "$ANALOG_BRIDGE_SERVICE" ]] || {
  echo "M17D analog_bridge_service missing in $M17D_CONFIG" >&2
  exit 1
}

[[ "$USRP_LISTEN_PORT" =~ ^[0-9]+$ ]] || {
  echo "M17D USRP listen_port missing or invalid in $M17D_CONFIG" >&2
  exit 1
}


state_value(){
  local key="$1"
  [[ -r "$STATE_FILE" ]] || return 0
  /usr/bin/awk -F= -v k="$key" '$1==k {sub(/^[^=]*=/,""); print; exit}' "$STATE_FILE"
}

current_target(){
  state_value target
}

write_state(){
  local state_active="$1" state_target="$2" state_host="$3" state_port="$4" state_module="$5"
  /usr/bin/mkdir -p /var/www/html/alltune2/run
  /usr/bin/python3 - "$STATE_FILE" "$state_active" "$state_target" "$state_host" "$state_port" "$state_module" <<'M17_STATE_PY'
from pathlib import Path
import os
import sys
import tempfile

p = Path(sys.argv[1])
text = (
    f"active={sys.argv[2]}\n"
    f"target={sys.argv[3]}\n"
    f"host={sys.argv[4]}\n"
    f"port={sys.argv[5]}\n"
    f"module={sys.argv[6]}\n"
)

fd, tmp = tempfile.mkstemp(prefix=p.name + ".", dir=str(p.parent))
try:
    with os.fdopen(fd, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)
finally:
    if os.path.exists(tmp):
        os.unlink(tmp)
M17_STATE_PY
  /usr/bin/chown root:www-data "$STATE_FILE"
  /usr/bin/chmod 0640 "$STATE_FILE"
}

resolve_target(){
  /usr/bin/python3 - "$1" "$HOSTS_URL" /run/alltune2-m17-hosts.json <<'M17_RESOLVE_PY'
import json
import os
import re
import stat
import sys
import tempfile
import time
import urllib.request

raw = re.sub(r'\s+', ' ', sys.argv[1].strip().upper())
parts = raw.rsplit(' ', 1)
if len(parts) != 2:
    raise SystemExit("Target must be REFLECTOR MODULE, for example M17-432 C")
designator, module = parts
if not re.fullmatch(r'M17-[A-Z0-9-]+', designator):
    raise SystemExit("Invalid M17 reflector designator")
if not re.fullmatch(r'[A-Z]', module):
    raise SystemExit("Invalid M17 module")
url, cache = sys.argv[2:4]
MAX_BYTES = 8 * 1024 * 1024
MAX_AGE = 300

def decode(raw_bytes):
    if len(raw_bytes) > MAX_BYTES:
        raise ValueError("Reflector directory exceeds size limit")
    data = json.loads(raw_bytes)
    if not isinstance(data, dict) or not isinstance(data.get("reflectors"), list):
        raise ValueError("Invalid reflector directory")
    if not all(isinstance(row, dict) for row in data["reflectors"]):
        raise ValueError("Invalid reflector entry")
    return data

def fresh_cache():
    try:
        fd = os.open(cache, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as fh:
            meta = os.fstat(fh.fileno())
            if not stat.S_ISREG(meta.st_mode) or meta.st_uid != 0 or meta.st_mode & 0o022:
                return None
            if not 0 <= time.time() - meta.st_mtime <= MAX_AGE:
                return None
            return decode(fh.read(MAX_BYTES + 1))
    except (OSError, ValueError, TypeError):
        return None

def fetch_directory():
    with urllib.request.urlopen(url, timeout=10) as response:
        payload = response.read(MAX_BYTES + 1)
    data = decode(payload)
    # Atomic root-private cache. Cache publication is an optimization;
    # failure to write it must not reject a valid current directory.
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix='.alltune2-m17-hosts-', dir=os.path.dirname(cache))
        with os.fdopen(fd, 'wb') as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, cache)
    except OSError:
        pass
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
    return data

def lookup(data):
    matches = [row for row in data["reflectors"] if str(row.get("designator", "")).upper() == designator]
    if len(matches) != 1:
        raise ValueError(f"Reflector {designator} was not found uniquely in M17Hosts.json")
    row = matches[0]
    modules = row.get("modules", [])
    if not isinstance(modules, (list, str)) or module not in [str(x).upper() for x in modules]:
        raise ValueError(f"Module {module} is not advertised by {designator}")
    host = row.get("dns") or row.get("ipv4")
    port = row.get("port")
    if not isinstance(host, str) or not host or len(host) > 253 or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in host):
        raise ValueError(f"{designator} has no usable IPv4/DNS host")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError(f"{designator} has no usable reflector port")
    return "\t".join((f"{designator} {module}", host, str(port), module))

# A cached miss is not proof that a new reflector/module is unavailable.
# Refresh immediately on a miss. Never use expired data as a silent fallback.
data = fresh_cache()
if data is not None:
    try:
        print(lookup(data))
        raise SystemExit(0)
    except ValueError:
        pass
try:
    print(lookup(fetch_directory()))
except (OSError, ValueError, TypeError) as exc:
    raise SystemExit(str(exc))
M17_RESOLVE_PY
}
# The readiness certificate must identify the actual USRP socket owner.
# This works for both executable names, including AMD64 m17amd64.
port_owner(){
  local sockets
  sockets=$(/usr/bin/timeout 2 /usr/bin/ss -uanpH) || return 1
  /usr/bin/awk -v port="$USRP_LISTEN_PORT" '$4 ~ (":" port "$")' <<< "$sockets"
}
single_socket_owner(){
  local owner="$1" identity="$2" rest
  [[ "$owner" == *"$identity"* && "$owner" != *$'\n'* && "$owner" == *pid=* ]] || return 1
  rest=${owner#*pid=}
  [[ "$rest" != *pid=* ]]
}
port_owned_by(){
  local owner
  owner=$(port_owner) || return 1
  single_socket_owner "$owner" "$1"
}
ready(){
  [[ -r "$READY_FILE" ]] || return 1
  local pid path
  read -r pid < "$READY_FILE" || return 1
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  [[ -r "/proc/$pid/exe" ]] || return 1
  path=$(/usr/bin/readlink -f "/proc/$pid/exe") || return 1
  [[ "$path" == "$BINARY" ]] || return 1
  /usr/bin/kill -0 "$pid" 2>/dev/null && port_owned_by "pid=$pid," && m17_link_ready_matches "$pid"
}

json() {
  local ok="$1" action="$2" message="$3" active="$4" target="${5:-}"
  local running_state="${6:-false}" ready_state="${7:-false}" recovered_state="${8:-false}"
  local pending=false
  if [[ "$running_state" == false ]] && m17_recovery_pending; then pending=true; fi
  /usr/bin/python3 - "$ok" "$action" "$message" "$active" "$target" "$running_state" "$ready_state" "$recovered_state" "$pending" <<'M17_JSON_PY'
import json
import sys

print(json.dumps(dict(
    ok=sys.argv[1] == 'true',
    action=sys.argv[2],
    message=sys.argv[3],
    active=sys.argv[4] == 'true',
    target=sys.argv[5] if sys.argv[4] == 'true' else '',
    running=sys.argv[6] == 'true',
    ready=sys.argv[7] == 'true',
    audio_recovered=sys.argv[8] == 'true',
    recovery_pending=sys.argv[9] == 'true',
)))
M17_JSON_PY
}
active(){ /usr/bin/systemctl is-active --quiet "$UNIT"; }
service_present(){
  local state unit load active_state sub rest
  state="$(/usr/bin/timeout 3 /usr/bin/systemctl list-units --all --full --plain --no-legend "$UNIT" 2>/dev/null)" || return 0
  [[ -n "$state" ]] || return 1
  [[ "$state" != *$'\n'* ]] || return 0
  read -r unit load active_state sub rest <<< "$state"
  [[ "$unit" == "$UNIT" && -n "$sub" ]] || return 0
  case "$active_state" in inactive|failed) return 1;; *) return 0;; esac
}
binary_running(){
  local pid
  # Ambiguous or failed discovery blocks a new start instead of claiming idle.
  pid=$(/usr/bin/python3 "$M17D_ROOT/../bin/alltune2-dmr-process.py" find "$BINARY" "$STATE_FILE") || return 0
  [[ -n "$pid" ]]
}
running(){ service_present || binary_running; }
analog_recovered(){
  ! running && /usr/bin/systemctl is-active --quiet "$ANALOG_BRIDGE_SERVICE" && port_owned_by '"Analog_Bridge"'
}

linked(){
  # The launcher certificate proves the initial transceive handshake. The
  # live pair may subsequently be in either Transceive or Local Monitor.
  private_link_established "$ASTERISK_BIN" "$M17_NODE" "$M17_PRIVATE" OUT &&
    private_link_established "$ASTERISK_BIN" "$M17_PRIVATE" "$M17_NODE" IN
}
# Stop and retune share the same verified shutdown contract. The runner
# normally restores the audio path; the stopped-session helper can complete
# recovery only with its exact root-owned obligation and verified idle path.
private_link_absent(){
  [[ "$(private_link_state "$ASTERISK_BIN" "$M17_NODE" "$M17_PRIVATE")" == absent &&
     "$(private_link_state "$ASTERISK_BIN" "$M17_PRIVATE" "$M17_NODE")" == absent ]]
}
stop_service_verified(){
  if running; then
    /usr/bin/systemctl stop "$UNIT" >/dev/null 2>&1 || return 1
  fi
  for _ in {1..40}; do
    running || break
    /usr/bin/sleep 0.25
  done
  ! running
}
# Only an exact configured recovery record, verified idle private link,
# released/bridge-owned socket, and launcher lock permit recovery. This
# also handles interruption between the two M17-only service invocations.
stop_session(){
  stop_service_verified || return 1
  (
    exec 8>/run/lock/alltune2-m17d.lock
    flock -n 8 || exit 1
    ! running || exit 1
    if m17_recovery_exists; then
      m17_recovery_matches "$M17D_CONFIG" || exit 1
      # No other native backend may own a recovery obligation. Inspect the
      # three DMR processes and markers under the existing API authority.
      m17_other_native_idle || exit 1
      if ! private_link_absent; then
        # A stopped M17 owner may have left its own private link behind.
        # Only a released audio socket authorizes targeted retirement.
        local owner
        owner=$(port_owner) || exit 1
        [[ -z "$owner" ]] || exit 1
        m17_private_link_retire "$ASTERISK_BIN" "$M17_NODE" "$M17_PRIVATE" || exit 1
      fi
      private_link_absent && private_node_idle_verified "$ASTERISK_BIN" "$M17_PRIVATE" || exit 1
      # A DMR-origin session also owes md380 recovery, even when the
      # Analog_Bridge socket is already present.
      if ! analog_recovered || [[ "$(m17_recovery_scope "$M17D_CONFIG")" == dmr ]]; then
        m17_restore_audio_path "$ANALOG_BRIDGE_SERVICE" "$M17D_CONFIG" || exit 1
      fi
      analog_recovered || exit 1
      m17_link_ready_clear || exit 1
      m17_recovery_finish "$M17D_CONFIG" || exit 1
    else
      private_link_absent && analog_recovered || exit 1
    fi
    m17_link_ready_clear && m17_retune_clear || exit 1
  )
}
m17_other_native_idle(){
  local observation
  observation=$(/usr/bin/python3 "$M17D_ROOT/../bin/alltune2-dmr-process.py" dmr-presence) || return 1
  [[ "$observation" == absent ]]
}
# Successful retune leaves the original root recovery record intact. The
# old child is gone and the private link absent; no bridge stop/start cycle.
# If the runner restored the ordinary path (e.g. forced shutdown), use
# the established normal start only after verifying that recovery.
retune_session(){
  local pid
  ready && linked || return 1
  # Local Monitor and unexpected direct-link layouts retain the established
  # full recovery path. Only a verified local pair qualifies for reuse.
  if ! private_link_established "$ASTERISK_BIN" "$M17_NODE" "$M17_PRIVATE" OUT ||
     ! private_link_established "$ASTERISK_BIN" "$M17_PRIVATE" "$M17_NODE" IN; then
    stop_session || return 1
    echo normal
    return 0
  fi
  read -r pid < "$READY_FILE" || return 1
  m17_retune_request "$M17D_CONFIG" "$pid" || return 1
  if ! stop_service_verified; then return 1; fi
  (
    exec 8>/run/lock/alltune2-m17d.lock
    flock -n 8 || exit 1
    ! running && private_link_absent && ! m17_retune_exists && m17_other_native_idle || exit 1
    if m17_recovery_exists; then
      m17_recovery_matches "$M17D_CONFIG" && m17_bridge_released "$ANALOG_BRIDGE_SERVICE" || exit 1
      echo resume
    else
      analog_recovered || exit 1
      echo normal
    fi
  )
}
resolve_requested_target(){
   requested="$2"

   [[ -n "$requested" ]] || {
     json false "$1" 'M17 target required.' false ""
     return 1
   }

   if [[ "${requested^^}" != "M17-M17#" ]]; then
     if ! resolved="$(resolve_target "$requested" 2>&1)"; then
       json false "$1" "$resolved" false ""
       return 1
     fi
   fi

   destination="@ALL"
   if [[ "${requested^^}" == "M17-M17#" ]]; then
     requested="M17-M17 Z"
     destination="#PARROT"
     resolved="$(resolve_target "$requested" 2>&1)" || {
       json false "$1" "$resolved" false ""
       return 1
     }
     IFS=$'\t' read -r resolved_target host port module <<<"$resolved"
     target="M17-M17#"
   else
     IFS=$'\t' read -r target host port module <<<"$resolved"
   fi

   [[ -n "$target" ]] || {
     json false "$1" 'Resolved M17 target is empty.' false ""
     return 1
   }

   [[ -n "$host" ]] || {
     json false "$1" 'Resolved M17 host is empty.' false ""
     return 1
   }

   [[ "$port" =~ ^[0-9]+$ ]] || {
     json false "$1" 'Resolved M17 port is invalid.' false ""
     return 1
   }

   [[ "$module" =~ ^[A-Z]$ ]] || {
     json false "$1" 'Resolved M17 module is invalid.' false ""
     return 1
   }

   return 0
}
m17_handoff_failure(){
  local live=false
  if running; then live=true; fi
  json false handoff "$1" false "" "$live" false false
  exit 1
}
# Validate DMR destination while the existing M17 session is still running.
# No configuration changes or service operations until all checks pass.
m17_handoff_to_dmr(){
  local destination="$1" target="$2" slot="${3:-}" server="${4:-}"
  local APP_DIR ALLTUNE_CFG CFG_FILE helper binary marker arch path digest section host port key state
  APP_DIR=$(cd "$M17D_ROOT/.." && pwd) || m17_handoff_failure 'Application directory unverified.'
  ALLTUNE_CFG="$APP_DIR/config.ini"
  arch=$(/usr/bin/uname -m)
  case "$destination" in
    bmtd)
      [[ "$target" =~ ^[0-9]{1,7}#?$ ]] || m17_handoff_failure 'Invalid BM target.'
      CFG_FILE="$APP_DIR/bmtd/config/bmtd.ini"; helper="$APP_DIR/bmtd/alltune2-bmtd-helper.sh"
      case "$arch" in aarch64|arm64) binary="$APP_DIR/bmtd/bin/bmtd";; x86_64|amd64) binary="$APP_DIR/bmtd/bin/bmtdamd";; *) m17_handoff_failure 'Unsupported architecture.';; esac;;
    tgifd)
      [[ "$target" =~ ^[0-9]{1,8}$ ]] || m17_handoff_failure 'Invalid TGIF target.'
      CFG_FILE="$APP_DIR/tgif/config/tgifd.ini"; helper="$APP_DIR/tgif/alltune2-tgifd-helper.sh"
      case "$arch" in aarch64|arm64) binary="$APP_DIR/tgif/bin/tgifd";; x86_64|amd64) binary="$APP_DIR/tgif/bin/tgifdamd";; *) m17_handoff_failure 'Unsupported architecture.';; esac;;
    ipsc3d)
      [[ "$target" =~ ^[0-9]{1,8}$ ]] && ((10#$target >= 1 && 10#$target <= 16777215)) || m17_handoff_failure 'Invalid IPSC3 target.'
      target=$((10#$target))
      [[ "$slot" =~ ^[12]$ ]] || m17_handoff_failure 'Invalid IPSC3 slot.'
      case "$server" in us|vk|nz|freedmr_uk|uk) section="server_$server";; *) m17_handoff_failure 'Invalid IPSC3 server.';; esac
      CFG_FILE="$APP_DIR/ipsc3/config/ipsc3d.ini"; helper="$APP_DIR/ipsc3/alltune2-ipsc3d-helper.sh"
      case "$arch" in aarch64|arm64) binary="$APP_DIR/ipsc3/bin/ipsc3d-arm64";; x86_64|amd64) binary="$APP_DIR/ipsc3/bin/ipsc3d-amd64";; *) m17_handoff_failure 'Unsupported architecture.';; esac
      host=$(read_ini_value "$section" host "$CFG_FILE") || m17_handoff_failure 'IPSC3 profile unavailable.'
      port=$(read_ini_value "$section" port "$CFG_FILE") || m17_handoff_failure 'IPSC3 profile unavailable.'
      key=$(read_ini_value "$section" security_key "$CFG_FILE") || m17_handoff_failure 'IPSC3 profile unavailable.'
      [[ -n "$host" && -n "$key" && "$port" =~ ^[0-9]{1,5}$ ]] && ((10#$port >= 1 && 10#$port <= 65535)) || m17_handoff_failure 'Invalid IPSC3 profile.';;
    *) m17_handoff_failure 'Invalid DMR destination.';;
  esac
  [[ -x "$helper" && -r "$CFG_FILE" && -x "$binary" ]] || m17_handoff_failure 'DMR destination installation unavailable.'
  dmr_same_native_endpoint "$M17D_CONFIG" "$CFG_FILE" && dmr_same_private_nodes "$M17D_CONFIG" "$CFG_FILE" || dmr_handoff_unavailable
  [[ "$ANALOG_BRIDGE_SERVICE" == analog_bridge && "$ASTERISK_BIN" == /usr/sbin/asterisk ]] || dmr_handoff_unavailable
  # We do not stop an active legacy MMDVM service here: normal fallback owns
  # that path. Only the independent md380 emulator may still be active.
  state=$(systemctl is-active mmdvm_bridge 2>/dev/null) || :
  [[ "$state" == inactive ]] || dmr_handoff_unavailable
  state=$(systemctl is-active md380-emu 2>/dev/null) || :
  [[ "$state" == active || "$state" == inactive ]] || dmr_handoff_unavailable
  running && active && ready && linked && m17_other_native_idle || m17_handoff_failure 'M17 source not ready or another native owner exists.'
  m17_recovery_matches "$M17D_CONFIG" && ! m17_retune_exists || m17_handoff_failure 'M17 recovery state unverified.'
  private_link_established "$ASTERISK_BIN" "$M17_NODE" "$M17_PRIVATE" OUT &&
    private_link_established "$ASTERISK_BIN" "$M17_PRIVATE" "$M17_NODE" IN || dmr_handoff_unavailable
  digest=$(m17_recovery_digest "$M17D_CONFIG") || m17_handoff_failure 'M17 configuration unreadable.'
  marker="${M17_RECOVERY_FILE%/*}/alltune2-$destination.state"
  [[ ! -e "$marker" && ! -L "$marker" ]] || m17_handoff_failure 'Destination recovery marker already exists.'
  # Existing verified retune retirement leaves the bridge down only on a
  # clean child exit. Forced/error exits restore the ordinary audio path.
  path=$(retune_session) || m17_handoff_failure 'M17 retirement or recovery unverified.'
  [[ "$path" == resume || "$path" == normal ]] || m17_handoff_failure 'Unexpected M17 retirement state.'
  rm -f -- "$READY_FILE" || m17_handoff_failure 'M17 readiness cleanup failed.'
  write_state false "$(current_target)" "" "" "" || m17_handoff_failure 'M17 display state cleanup failed.'
  if [[ "$path" == normal ]]; then
    # The source has already stopped, so this is not a read-only fallback.
    # Launch through the ordinary verified destination startup instead.
    if [[ "$destination" == ipsc3d ]]; then exec "$helper" start "$target" "$slot" "$server"; fi
    exec "$helper" start "$target"
    m17_handoff_failure 'Destination start failed.'
  fi
  exec 8>/run/lock/alltune2-m17d.lock
  flock -n 8 || m17_handoff_failure 'M17 launcher lock unavailable.'
  ! running && private_link_absent && m17_other_native_idle && ! m17_retune_exists &&
    m17_recovery_matches "$M17D_CONFIG" && m17_bridge_released "$ANALOG_BRIDGE_SERVICE" &&
    [[ "$(m17_recovery_digest "$M17D_CONFIG")" == "$digest" ]] || m17_handoff_failure 'M17 release unverified; recovery pending.'
  # Commit the full DMR restoration duty BEFORE stopping the emulator. If
  # interrupted before rename, M17 stop/recover understands this record.
  native_marker_replace "$M17_RECOVERY_FILE" active=false "target=$target" pid= handoff_from=m17d "m17_digest=$digest" scope=dmr || m17_handoff_failure 'Recovery transfer preparation failed.'
  state=$(systemctl is-active md380-emu 2>/dev/null) || :
  case "$state" in active) systemctl stop md380-emu || m17_handoff_failure 'Emulator release failed.';; inactive) :;; *) m17_handoff_failure 'Emulator state unverified.';; esac
  dmr_native_handoff_idle absent && private_link_absent || m17_handoff_failure 'Native audio release unverified.'
  native_marker_transfer "$M17_RECOVERY_FILE" "$marker" || m17_handoff_failure 'Atomic recovery transfer failed.'
  exec 8>&-
  if [[ "$destination" == ipsc3d ]]; then exec "$helper" resume-handoff "$target" m17d "$slot" "$server"; fi
  exec "$helper" resume-handoff "$target" m17d
  m17_handoff_failure 'Destination helper launch failed.'
}
# Stop/status must remain available even after a user enters an invalid DSP value.
case "${1:-}" in
 preflight|start|tune|resume-handoff)
   if ! audio_check=$(/usr/bin/python3 "$M17D_ROOT/../bin/alltune2-native-config-check.py" m17d "$M17D_CONFIG"); then
     json false "$1" "${audio_check:-Native audio configuration validation unavailable.}" false ""
     exit 0
   fi
   ;;
esac

case "${1:-}" in
 handoff-bm) m17_handoff_to_dmr bmtd "${2:-}" ;;
 handoff-tgif) m17_handoff_to_dmr tgifd "${2:-}" ;;
 handoff-ipsc3) m17_handoff_to_dmr ipsc3d "${2:-}" "${3:-}" "${4:-}" ;;
 preflight)
   if [[ ! -x "$BINARY" || ! -x "$WRAPPER" ]]; then
     json false preflight 'M17D binary or launcher not installed.' false ""
     exit 0
   fi
   # No service, link, audio or state-file mutation during preflight.
   if ! resolve_requested_target preflight "${2:-}"; then exit 0; fi
   /usr/bin/python3 - "$target" <<'PY_PREFLIGHT'
import json,sys
print(json.dumps({"ok": True, "target": sys.argv[1]}))
PY_PREFLIGHT
   ;;
 status)
   target="$(current_target)"

   if active && ready && linked; then
     json true status 'M17D active.' true "$target" true true false
   elif running; then
     json true status 'M17D running but not ready.' false "" true false false
   else
     # Status must never mutate lifecycle state.
     if m17_recovery_pending; then
       json true status "M17D recovery pending; explicit disconnect verification required." false "" false false false
     elif analog_recovered; then
       json true status 'M17D inactive; audio path recovered.' false "" false false true
     else
       json true status 'M17D inactive; audio path recovery not verified.' false "" false false false
     fi
   fi
   ;;

 start|tune|resume-handoff)
   # A request for the already-active target needs no directory lookup.
   requested="${2:-}"
   if [[ "$1" != resume-handoff ]] && running && active && ready && linked && [[ "$(current_target)" == "$requested" ]]; then
     json true "$1" 'M17D already connected.' true "$requested" true true false
     exit 0
   fi
   resolve_requested_target "$1" "$requested" || exit 0
   M17_START_PATH=normal
   if [[ "$1" == resume-handoff ]]; then
     if running || ! m17_other_native_idle || ! m17_incoming_handoff_matches "$M17D_CONFIG" "$target" "${3:-}" ||
        ! private_link_absent || ! m17_bridge_released "$ANALOG_BRIDGE_SERVICE" || m17_retune_exists; then
       json false "$1" 'M17 transferred recovery record or released audio unverified.' false ""
       exit 0
     fi
     M17_START_PATH=resume
   fi

   [[ -x "$BINARY" && -x "$WRAPPER" ]] || {
     json false "$1" 'M17D binary or launcher not installed.' false ""
     exit 0
   }

   if running; then
     current="$(current_target)"

     if ! active || ! ready || ! linked; then
       json false "$1" 'M17D exists but is not ready; stop/recover before retrying.' false "" true false false
       exit 0
     fi

     if [[ "$current" == "$target" ]]; then
       json true "$1" 'M17D already connected.' true "$target" true true false
       exit 0
     fi

     if ! M17_START_PATH=$(retune_session); then
       running_state=false; if running; then running_state=true; fi
       json false "$1" 'M17 retune recovery not verified; new target not started.' false "" "$running_state" false false
       exit 0
     fi

     write_state false "$current" "" "" ""
   fi
   # The guarded wrapper independently rejects active links, running backends and incorrect port ownership.
   # Reject a stale certificate before starting the new service.
   if [[ "$M17_START_PATH" == resume ]]; then
     if ! m17_recovery_matches "$M17D_CONFIG" || ! m17_bridge_released "$ANALOG_BRIDGE_SERVICE" || m17_retune_exists; then
       json false "$1" 'M17 retune audio release unverified; new session not started.' false ""
       exit 0
     fi
   elif [[ "$M17_START_PATH" != normal ]] || m17_recovery_exists || m17_retune_exists; then
     json false "$1" "M17D recovery pending; new session not started." false ""
     exit 0
   fi
   /usr/bin/rm -f "$READY_FILE"
   /usr/bin/systemctl reset-failed "$UNIT" >/dev/null 2>&1 || true
   if ! /usr/bin/systemd-run --quiet --collect --unit=alltune2-m17d \
     --property=KillMode=mixed --property=TimeoutStopSec=25s \
     /usr/bin/bash "$WRAPPER" "$target" "$host" "$port" "$module" "${destination:-@ALL}" "$M17_START_PATH" >/dev/null 2>&1; then
     if stop_session; then
       json false "$1" 'Unable to start M17D service; audio recovered.' false "" false false true
     else
       running_state=false; if running; then running_state=true; fi
       json false "$1" 'Unable to start M17D service; recovery unverified.' false "" "$running_state" false false
     fi
     exit 0
   fi
   for _ in {1..60}; do
     if active && ready && linked; then
       # Real reflector ACK, USRP ownership and private link are verified above.
       write_state true "$target" "$host" "$port" "$module"
       json true "$1" 'M17 reflector acknowledged; audio path verified.' true "$target" true true false
       exit 0
     fi
     active || break
     /usr/bin/sleep 0.2
   done
   # On failure stop service and let its EXIT trap restore normal audio.
   if stop_session; then
     json false "$1" "M17D failed to become ready; audio path recovered." false "" false false true
   else
     running_state=false; if running; then running_state=true; fi
     json false "$1" "M17D failed to become ready; recovery unverified. Inspect system journal." false "" "$running_state" false false
   fi
   ;;
 stop)
   if stop_session; then
     /usr/bin/rm -f "$READY_FILE"
     old_target="$(current_target)"
     write_state false "$old_target" "" "" ""
     json true stop "M17 disconnected; Analog_Bridge owns UDP $USRP_LISTEN_PORT." false "" false false true
   else
     running_state=false
     if running; then running_state=true; fi
     json false stop "M17 shutdown or audio recovery not verified; inspect journal and private link." false "" "$running_state" false false
   fi
   ;;
 *) json false "${1:-invalid}" 'Usage: status|start|tune|stop.' false ;;
esac
