#!/usr/bin/env bash
# AllTune2 M17D backend through configured public/private nodes.
# WARNING: Temporarily interrupts the normal Analog_Bridge digital path.
# This is the AllTune2 M17D service launcher; never run it manually.
# Temporarily hands the configured Analog_Bridge USRP receive port to M17D.
# Restores service and removes the temporary link on every ordinary exit.
set -euo pipefail
# M17D-CONFIG-DRIVEN-IDENTITY-20261125
ROOT=/var/www/html/alltune2/m17d
CONFIG="$ROOT/config/m17d.ini"
source "$ROOT/../bin/alltune2-private-link.sh" || exit 1
source "$ROOT/../bin/alltune2-m17-recovery.sh" || exit 1

case "$(uname -m)" in
 aarch64|arm64)
  BIN="$ROOT/bin/m17d-arm64"
  EXPECTED_SHA256=cbd9470c61c36ab309ea4c3aa880782951dece8c1484de3e29f171e7528a35f5
  ;;
 x86_64|amd64)
  BIN="$ROOT/bin/m17amd64"
  EXPECTED_SHA256=0fd8803bbe4c617d307f49b3d9bbca4604ace335d62d0c12aba4b0d3d89e9c6e
  ;;
 *)
  echo "STOP: unsupported M17D architecture: $(uname -m)" >&2
  exit 1
  ;;
esac

TARGET="${1:-}"
HOST="${2:-}"
PORT="${3:-}"
MODULE="${4:-}"
DESTINATION="${5:-@ALL}"
RESUME="${6:-normal}"
linked=0
handoff=0
child=''

fail(){ echo "STOP: $*" >&2; exit 1; }

[[ -r "$CONFIG" ]] || fail "M17D config missing: $CONFIG"
mapfile -d '' -t fields < <(m17_read_config_fields "$CONFIG" \
  identity.callsign private_node.mynode private_node.private_node \
  private_node.asterisk_bin private_node.analog_bridge_service \
  'native_audio.usrp_host|usrp.host' 'native_audio.usrp_listen_port|usrp.listen_port' \
  'native_audio.usrp_send_port|usrp.send_port')
[[ ${#fields[@]} -eq 8 ]] || fail 'M17D configuration snapshot failed'
CALLSIGN=${fields[0]}
NODE=${fields[1]}
PRIVATE=${fields[2]}
AST=${fields[3]:-/usr/sbin/asterisk}
SERVICE=${fields[4]:-analog_bridge}
USRP_HOST=${fields[5]}
USRP_LISTEN_PORT=${fields[6]}
USRP_SEND_PORT=${fields[7]}
unset fields

CALLSIGN="${CALLSIGN^^}"

[[ "$CALLSIGN" =~ ^[A-Z0-9./-]{1,9}$ ]] ||
  fail "M17 callsign missing or invalid in $CONFIG"

[[ "$NODE" =~ ^[0-9]+$ ]] ||
  fail "M17 mynode missing or invalid in $CONFIG"

[[ "$PRIVATE" =~ ^[0-9]+$ ]] ||
  fail "M17 private_node missing or invalid in $CONFIG"

[[ -x "$AST" ]] ||
  fail "M17 Asterisk binary missing or invalid: $AST"

[[ -n "$SERVICE" ]] ||
  fail "M17 analog_bridge_service missing in $CONFIG"

[[ "$USRP_HOST" == "127.0.0.1" ]] ||
  fail "M17 USRP host must currently be 127.0.0.1"

[[ "$USRP_LISTEN_PORT" =~ ^[0-9]+$ ]] ||
  fail "M17 USRP listen_port missing or invalid"

[[ "$USRP_SEND_PORT" =~ ^[0-9]+$ ]] ||
  fail "M17 USRP send_port missing or invalid"

(( USRP_LISTEN_PORT >= 1 && USRP_LISTEN_PORT <= 65535 )) ||
  fail "M17 USRP listen_port out of range"

(( USRP_SEND_PORT >= 1 && USRP_SEND_PORT <= 65535 )) ||
  fail "M17 USRP send_port out of range"
link_present(){
 private_link_established "$AST" "$NODE" "$PRIVATE" OUT &&
 private_link_established "$AST" "$PRIVATE" "$NODE" IN &&
 timeout 3 "$AST" -rx "rpt nodes $NODE" | grep -Eq "(^|[[:space:],])T${PRIVATE}([[:space:],]|$)"
}
# An empty successful socket observation is different from a failed query.
port_owner(){
 local sockets
 sockets=$(timeout 2 ss -uanpH) || return 1
 awk -v port="$USRP_LISTEN_PORT" '$4 ~ (":" port "$")' <<< "$sockets"
}
single_socket_owner(){
 local owner="$1" identity="$2" rest
 [[ "$owner" != *$'\n'* && "$owner" == *"$identity"* && "$owner" == *pid=* ]] || return 1
 rest=${owner#*pid=}
 [[ "$rest" != *pid=* ]]
}
bridge_owns_port(){
 local owner
 owner=$(port_owner) || return 1
 single_socket_owner "$owner" '"Analog_Bridge"'
}
private_link_absent(){
 [[ "$(private_link_state "$AST" "$NODE" "$PRIVATE")" == absent &&
    "$(private_link_state "$AST" "$PRIVATE" "$NODE")" == absent ]]
}
# Only the launcher that released Analog Bridge may restore it on exit.
# Never restart it over a different owner or on an unavailable observation.
restore_audio_path(){
 m17_restore_audio_path "$SERVICE" "$CONFIG"
}
cleanup(){
 local status=$? absent=false resume=false forced=false oldchild="$child"
 trap - EXIT INT TERM
 if [[ -n "$oldchild" ]] && m17_retune_requested "$CONFIG" "$oldchild"; then resume=true; fi
 echo '=== RESTORE EXISTING DIGITAL AUDIO PATH ==='
 # Retire audio before relinquishing the private link or restoring the bridge.
 if [[ -n "$child" ]]; then
  kill -TERM "$child" 2>/dev/null || true
  for _ in {1..20}; do kill -0 "$child" 2>/dev/null || break; sleep 0.1; done
  if kill -0 "$child" 2>/dev/null; then
   echo "WARNING: M17D did not exit on TERM; forcing termination" >&2
   kill -KILL "$child" 2>/dev/null || true
   status=1
   forced=true
  fi
  if ! wait "$child" 2>/dev/null; then resume=false; fi
 fi
 if ! m17_link_ready_clear || ! m17_retune_clear; then
  resume=false
  status=1
 fi
 if ((handoff)); then
  if ((linked)); then
   # The runner attempted this link, so only it may request its removal.
   if m17_recovery_matches "$CONFIG" && m17_private_link_retire "$AST" "$NODE" "$PRIVATE"; then
    absent=true
   fi
  elif private_link_absent; then
   absent=true
  fi
  if [[ "$absent" != true ]]; then
   echo 'CRITICAL: Private link absence not verified; audio recovery withheld' >&2
   status=1
  elif [[ "$resume" == true && "$forced" == false && "$status" -eq 0 ]] &&
       m17_recovery_matches "$CONFIG" && m17_bridge_released "$SERVICE"; then
   echo '=== VERIFIED M17 RETUNE: AUDIO PATH RELEASED, RECOVERY OBLIGATION RETAINED ==='
  elif ! m17_recovery_matches "$CONFIG"; then
   echo "CRITICAL: Recovery configuration changed; audio recovery withheld" >&2
   status=1
  elif ! restore_audio_path; then
   status=1
  elif ! m17_recovery_finish "$CONFIG"; then
   echo "CRITICAL: Recovery marker could not be cleared" >&2
   status=1
  fi
 fi
 exit "$status"
}
[[ $EUID -eq 0 ]] || fail 'Run with sudo'
[[ "$TARGET" == "M17-M17#" || "$TARGET" =~ ^M17-[A-Z0-9-]+[[:space:]][A-Z]$ ]] || fail 'Invalid resolved M17 target'
[[ -n "$HOST" ]] || fail 'Missing M17 reflector host'
[[ "$PORT" =~ ^[0-9]+$ ]] || fail 'Invalid M17 reflector port'
[[ "$MODULE" =~ ^[A-Z]$ ]] || fail 'Invalid M17 module'
[[ "$DESTINATION" == "@ALL" || "$DESTINATION" == "#PARROT" ]] || fail 'Invalid M17 destination'
[[ "$RESUME" == normal || "$RESUME" == resume ]] || fail 'Invalid M17 startup path'
# Prevent concurrent executions of the M17 launcher.
exec 9>/run/lock/alltune2-m17d.lock
flock -n 9 || fail 'Another M17 streaming service is running'
[[ -x "$BIN" ]] || fail "M17D binary missing: $BIN"
[[ -r "$CONFIG" ]] || fail "M17D config missing: $CONFIG"
[[ "$(sha256sum "$BIN" | awk '{print $1}')" == "$EXPECTED_SHA256" ]] || fail "M17D binary hash mismatch; no live start"
[[ -f /etc/asterisk/rpt.conf ]] || fail 'Missing rpt.conf'
# Require valid configured public/private local node definitions.
# ASL3 installations may use an explicit local IAX port (for example 4568)
# or omit the port, so do not hard-code a node-specific IAX registration form.
node_registration_present() {
 local check_node="$1"
 grep -Eq "^[[:space:]]*${check_node}[[:space:]]*=[[:space:]]*radio@127\\.0\\.0\\.1(:[0-9]+)?/${check_node},NONE([[:space:]]*(;.*)?)?$" /etc/asterisk/rpt.conf
}

node_registration_present "$NODE" || fail "$NODE local registration not found"
node_registration_present "$PRIVATE" || fail "$PRIVATE local registration not found"
grep -Fqx "rxchannel = USRP/$USRP_HOST:$USRP_LISTEN_PORT:$USRP_SEND_PORT" /etc/asterisk/rpt.conf || fail "$PRIVATE USRP configuration differs"
private_node_idle_verified "$AST" "$PRIVATE" || fail 'Private node idle state unverified'
other=$(/usr/bin/python3 "$ROOT/../bin/alltune2-dmr-process.py" dmr-presence) || fail 'DMR process observation unavailable'
[[ "$other" == absent ]] || fail 'Another native DMR owner or recovery obligation exists'
if [[ "$RESUME" == resume ]]; then
 m17_recovery_matches "$CONFIG" || fail 'M17 retune recovery record does not match configuration'
 ! m17_retune_exists || fail 'M17 retune request still pending'
 m17_bridge_released "$SERVICE" || fail 'M17 retune audio path not released'
 if [[ "$(m17_recovery_scope "$CONFIG")" == dmr ]]; then
  for unit in mmdvm_bridge md380-emu; do
   state=$(systemctl is-active "$unit" 2>/dev/null) || :
   [[ "$state" == inactive ]] || fail 'DMR-scoped legacy service not inactive'
  done
 fi
else
 ! m17_recovery_exists && ! m17_retune_exists || fail 'Unfinished M17 recovery obligation'
 systemctl is-active --quiet "$SERVICE" || fail 'Analog_Bridge not active before handoff'
 bridge_owns_port || fail "Analog_Bridge does not own UDP $USRP_LISTEN_PORT"
fi
ss -uanpH | grep -E ":${USRP_SEND_PORT}[[:space:]].*asterisk" >/dev/null || fail "Asterisk does not own USRP receive port $USRP_SEND_PORT"
private_link_absent || fail "Private link absence not verified"
m17_link_ready_clear || fail 'Previous launcher certificate could not be cleared'
trap cleanup EXIT
trap 'exit 130' INT
# A requested systemd stop is normal; cleanup still reports recovery failures.
trap 'exit 0' TERM
if [[ "$RESUME" == resume ]]; then
 handoff=1
 echo '=== REUSE RELEASED M17 AUDIO PATH ==='
else
 echo "=== RELEASE ANALOG_BRIDGE USRP $USRP_LISTEN_PORT ==="
 scope=m17
 if [[ "$SERVICE" == analog_bridge ]]; then scope=dmr; fi
 m17_recovery_begin "$CONFIG" "$scope" || fail "M17 recovery record already exists or cannot be created"
 handoff=1
 m17_release_legacy_services "$CONFIG" "$SERVICE" || fail 'Legacy audio release unverified'
fi
for _ in {1..25}; do owner=$(port_owner) || fail "USRP observation unavailable"; [[ -z "$owner" ]] && break; sleep 0.2; done
owner=$(port_owner) || fail "USRP observation unavailable"
[[ -z "$owner" ]] || fail "USRP port $USRP_LISTEN_PORT still occupied; no M17 launch"
echo '=== START DIRECT M17D USRP BRIDGE ==='
stdbuf -oL -eL "$BIN" --live-usrp-qso --host "$HOST" --port "$PORT" --module "$MODULE" --callsign "$CALLSIGN" --destination "$DESTINATION" --config "$CONFIG" &
child=$!
for _ in {1..30}; do
 owner=$(port_owner) || fail "USRP observation unavailable"
 if single_socket_owner "$owner" "pid=$child,"; then break; fi
 kill -0 "$child" 2>/dev/null || fail 'M17D exited before USRP ready'
 sleep 0.1
done
owner=$(port_owner) || fail "USRP observation unavailable"
single_socket_owner "$owner" "pid=$child," || fail "M17D child does not exclusively own UDP $USRP_LISTEN_PORT"
echo "=== $NODE -> $PRIVATE TRANSCEIVE LINK ==="
linked=1
"$AST" -rx "rpt cmd $NODE ilink 3 $PRIVATE"
for _ in {1..30}; do link_present && break; sleep 0.2; done
link_present || fail "Link to $PRIVATE not confirmed"
m17_link_ready_publish "$child" || fail 'Private link readiness certificate could not be published'
echo '=== M17 STREAMING ACTIVE; STOP USING ALLTUNE2 DISCONNECT ==='
echo "M17D normal QSO path active on $TARGET through private node $PRIVATE."
set +e
wait "$child"
result=$?
set -e
child=''
if ((result)); then echo "M17D bridge returned $result" >&2; exit "$result"; fi
echo 'M17 streaming session completed; restoring prior audio path.'
