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

m17_ini_value(){
  /usr/bin/python3 - "$M17D_CONFIG" "$1" "$2" <<'M17_HELPER_INI_PY'
import configparser
import sys

path, section, key = sys.argv[1:4]

cfg = configparser.ConfigParser(interpolation=None)
with open(path, "r", encoding="utf-8") as fh:
    cfg.read_file(fh)

if not cfg.has_section(section) or not cfg.has_option(section, key):
    raise SystemExit(2)

print(cfg.get(section, key).strip())
M17_HELPER_INI_PY
}

[[ -r "$M17D_CONFIG" ]] || {
  echo "M17D config missing: $M17D_CONFIG" >&2
  exit 1
}

M17_NODE="$(m17_ini_value private_node mynode 2>/dev/null || true)"
M17_PRIVATE="$(m17_ini_value private_node private_node 2>/dev/null || true)"
ASTERISK_BIN="$(m17_ini_value private_node asterisk_bin 2>/dev/null || true)"
ASTERISK_BIN="${ASTERISK_BIN:-/usr/sbin/asterisk}"
ANALOG_BRIDGE_SERVICE="$(m17_ini_value private_node analog_bridge_service 2>/dev/null || true)"
ANALOG_BRIDGE_SERVICE="${ANALOG_BRIDGE_SERVICE:-analog_bridge}"
USRP_LISTEN_PORT="$(m17_ini_value native_audio usrp_listen_port 2>/dev/null || m17_ini_value usrp listen_port 2>/dev/null || true)"

READY_FILE="$(m17_ini_value runtime ready_file 2>/dev/null || true)"
RETUNE_FILE="$(m17_ini_value runtime retune_file 2>/dev/null || true)"
RETUNE_ACK_FILE="$(m17_ini_value runtime retune_ack_file 2>/dev/null || true)"
STATE_FILE="$(m17_ini_value runtime state_file 2>/dev/null || true)"
READY_FILE="${READY_FILE:-/run/alltune2-m17-ready}"
RETUNE_FILE="${RETUNE_FILE:-/run/alltune2-m17-retune}"
RETUNE_ACK_FILE="${RETUNE_ACK_FILE:-/run/alltune2-m17-retune-ack}"
STATE_FILE="${STATE_FILE:-/var/www/html/alltune2/run/alltune2-m17d.state}"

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
  /usr/bin/python3 - "$1" "$HOSTS_URL" <<'M17_RESOLVE_PY'
import json
import re
import sys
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

with urllib.request.urlopen(sys.argv[2], timeout=10) as response:
    data = json.load(response)

matches = [
    row for row in data.get("reflectors", [])
    if str(row.get("designator", "")).upper() == designator
]

if len(matches) != 1:
    raise SystemExit(
        f"Reflector {designator} was not found uniquely in M17Hosts.json"
    )

row = matches[0]

modules = [str(x).upper() for x in row.get("modules", [])]
if module not in modules:
    raise SystemExit(f"Module {module} is not advertised by {designator}")

host = row.get("dns") or row.get("ipv4")
port = row.get("port")

if not host:
    raise SystemExit(f"{designator} has no usable IPv4/DNS host")

if not isinstance(port, int) or not 1 <= port <= 65535:
    raise SystemExit(f"{designator} has no usable reflector port")

print("\t".join((f"{designator} {module}", str(host), str(port), module)))
M17_RESOLVE_PY
}
# The readiness certificate must identify the actual USRP socket owner.
# This works for both executable names, including AMD64 m17amd64.
port_owner(){
  local sockets
  sockets=$(/usr/bin/timeout 2 /usr/bin/ss -uanpH) || return 1
  /usr/bin/awk -v port="$USRP_LISTEN_PORT" '$4 ~ (":" port "$")' <<< "$sockets"
}
port_owned_by(){
  local owner rest
  owner=$(port_owner) || return 1
  [[ "$owner" == *"$1"* && "$owner" != *$'\n'* && "$owner" == *pid=* ]] || return 1
  rest=${owner#*pid=}
  [[ "$rest" != *pid=* ]]
}
ready(){
  [[ -r "$READY_FILE" ]] || return 1
  local pid path
  read -r pid < "$READY_FILE" || return 1
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  [[ -r "/proc/$pid/exe" ]] || return 1
  path=$(/usr/bin/readlink -f "/proc/$pid/exe") || return 1
  [[ "$path" == "$BINARY" ]] || return 1
  /usr/bin/kill -0 "$pid" 2>/dev/null && port_owned_by "pid=$pid,"
}

json() {
  local ok="$1" action="$2" message="$3" active="$4" target="${5:-}"
  local running_state="${6:-false}" ready_state="${7:-false}" recovered_state="${8:-false}"
  local pending=false
  if [[ "$running_state" == false ]] && m17_recovery_exists; then pending=true; fi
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
  local state
  state="$(/usr/bin/systemctl show "$UNIT" -p ActiveState --value 2>/dev/null || true)"
  [[ "$state" == active || "$state" == activating || "$state" == deactivating || "$state" == reloading ]]
}
binary_running(){
  local exe path
  for exe in /proc/[0-9]*/exe; do
    [[ -e "$exe" ]] || continue
    path=$(/usr/bin/readlink -f "$exe" 2>/dev/null || true)
    [[ "$path" == "$BINARY" ]] && return 0
  done
  return 1
}
running(){ service_present || binary_running; }
analog_recovered(){
  ! running && /usr/bin/systemctl is-active --quiet "$ANALOG_BRIDGE_SERVICE" && port_owned_by '"Analog_Bridge"'
}

linked(){
  # Transceive links are visible in `rpt nodes`.
  if "$ASTERISK_BIN" -rx "rpt nodes $M17_NODE" 2>/dev/null \
      | /usr/bin/grep -Eq "(^|[[:space:],])[TC]${M17_PRIVATE}([[:space:],]|$)"; then
    return 0
  fi

  # app_rpt Local Monitor (ilink 8) intentionally disappears from `rpt nodes`
  # but remains a real connection in `rpt stats`.
  "$ASTERISK_BIN" -rx "rpt stats $M17_NODE" 2>/dev/null \
    | /usr/bin/grep -E 'Nodes currently connected to us' \
    | /usr/bin/grep -Eq "(^|[^0-9])${M17_PRIVATE}([^0-9]|$)"
}
# Stop and retune share the same verified shutdown contract. The runner
# alone restores the audio path; the helper never starts/restarts the bridge.
private_link_absent(){
  [[ "$(private_link_state "$ASTERISK_BIN" "$M17_NODE" "$M17_PRIVATE")" == absent ]]
}
stop_session(){
  if running; then
    /usr/bin/systemctl stop "$UNIT" >/dev/null 2>&1 || return 1
  fi
  for _ in {1..40}; do
    running || break
    /usr/bin/sleep 0.25
  done
  running && return 1
  # systemctl stop is synchronous with ordinary runner cleanup. No duplicate
  # repair operation here, including when an unrelated native owner is active.
  # A failed/killed runner may leave an obligation. Only clear it when
  # the original configuration, verified idle path and launcher lock agree.
  (
    exec 8>/run/lock/alltune2-m17d.lock
    flock -n 8 || exit 1
    analog_recovered && private_link_absent || exit 1
    if m17_recovery_exists; then m17_recovery_finish "$M17D_CONFIG" || exit 1; fi
  )
}
case "${1:-}" in
 status)
   target="$(current_target)"

   if active && ready && linked; then
     json true status 'M17D active.' true "$target" true true false
   elif running; then
     json true status 'M17D running but not ready.' false "" true false false
   else
     # Status must never mutate lifecycle state.
     if m17_recovery_exists; then
       json true status "M17D recovery pending; explicit disconnect verification required." false "" false false false
     elif analog_recovered; then
       json true status 'M17D inactive; audio path recovered.' false "" false false true
     else
       json true status 'M17D inactive; audio path recovery not verified.' false "" false false false
     fi
   fi
   ;;

 start|tune)
   requested="${2:-}"

   [[ -n "$requested" ]] || {
     json false "$1" 'M17 target required.' false ""
     exit 0
   }

   if [[ "${requested^^}" != "M17-M17#" ]]; then
     if ! resolved="$(resolve_target "$requested" 2>&1)"; then
       json false "$1" "$resolved" false ""
       exit 0
     fi
   fi

   destination="@ALL"
   if [[ "${requested^^}" == "M17-M17#" ]]; then
     requested="M17-M17 Z"
     destination="#PARROT"
     resolved="$(resolve_target "$requested" 2>&1)" || {
       json false "$1" "$resolved" false ""
       exit 0
     }
     IFS=$'\t' read -r resolved_target host port module <<<"$resolved"
     target="M17-M17#"
   else
     IFS=$'\t' read -r target host port module <<<"$resolved"
   fi

   [[ -n "$target" ]] || {
     json false "$1" 'Resolved M17 target is empty.' false ""
     exit 0
   }

   [[ -n "$host" ]] || {
     json false "$1" 'Resolved M17 host is empty.' false ""
     exit 0
   }

   [[ "$port" =~ ^[0-9]+$ ]] || {
     json false "$1" 'Resolved M17 port is invalid.' false ""
     exit 0
   }

   [[ "$module" =~ ^[A-Z]$ ]] || {
     json false "$1" 'Resolved M17 module is invalid.' false ""
     exit 0
   }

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

     if ! stop_session; then
       running_state=false; if running; then running_state=true; fi
       json false "$1" 'M17 retune recovery not verified; new target not started.' false "" "$running_state" false false
       exit 0
     fi

     write_state false "$current" "" "" ""
   fi
   # The guarded wrapper independently rejects active links, running backends and incorrect port ownership.
   # Reject a stale certificate before starting the new service.
   if m17_recovery_exists; then
     json false "$1" "M17D recovery pending; new session not started." false ""
     exit 0
   fi
   /usr/bin/rm -f "$READY_FILE"
   /usr/bin/systemctl reset-failed "$UNIT" >/dev/null 2>&1 || true
   if ! /usr/bin/systemd-run --quiet --collect --unit=alltune2-m17d \
     --property=KillMode=mixed --property=TimeoutStopSec=25s \
     /usr/bin/bash "$WRAPPER" "$target" "$host" "$port" "$module" "${destination:-@ALL}" >/dev/null 2>&1; then
     json false "$1" 'Unable to start M17D service.' false; exit 0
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
