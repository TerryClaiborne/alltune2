# Shared BMTD/TGIFD/IPSC3D helper primitives. Sourced by root-owned helpers.
# The API transition lock serializes web actions; these observations do not
# reserve ports against independent system administrators or other services.
DMR_HANDOFF_LINK=absent
DMR_STOP_FORCED=false
# Observations are best-effort; their failure must not block audio recovery.
dmr_publish_observation() {
  local name=${STATE_FILE##*/}
  name=${name#alltune2-}; name=${name%.state}
  /usr/bin/python3 "$APP_DIR/bin/alltune2-dmr-process.py" publish-observation \
    "$APP_DIR" "$name" "$1" "${2-}" "${3-}" >/dev/null 2>&1 || :
}
dmr_check_legacy_markers() {
  local path backend
  for backend in bmtd tgifd ipsc3d; do
    path="$RUN_DIR/alltune2-$backend.state"
    if [[ -e "$path" || -L "$path" ]]; then
      /usr/bin/python3 "$APP_DIR/bin/alltune2-dmr-process.py" check-legacy-markers "$APP_DIR"
      return $?
    fi
  done
}
find_pid() {
  /usr/bin/python3 "$APP_DIR/bin/alltune2-dmr-process.py" find "$BIN_FILE" "$PID_FILE"
}

stop_proc() {
  local result
  DMR_STOP_FORCED=false
  result=$(/usr/bin/python3 "$APP_DIR/bin/alltune2-dmr-process.py" stop-report "$BIN_FILE" "$DMR_TERM_GRACE_MS") || return 1
  case "$result" in
    graceful) ;;
    forced|absent) DMR_STOP_FORCED=true;;
    *) return 1;;
  esac
  dmr_publish_observation false
  # Keep state until the caller has also verified its recovery obligations.
}

# The BMTD runtime copy is the configuration used by its running daemon.
# Other DMR daemons read their permanent configuration at startup.
dmr_control_rx_port() {
  local config="$1" port
  [[ -r "$config" ]] || return 1
  port=$(read_ini_value control rx_port "$config") || return 1
  port=${port:-31103}
  [[ "$port" =~ ^[0-9]{1,5}$ ]] || return 1
  ((10#$port >= 1 && 10#$port <= 65535)) || return 1
  printf '%d\n' "$((10#$port))"
}

# Startup may be waiting for a remote login. Query until the correct live
# daemon reports the intended local subscription; never infer it from a socket.
dmr_wait_for_control_target() {
  local config="$1" pid="$2" target="$3" slot="$4" port result live_pid
  port=$(dmr_control_rx_port "$config") || return 1
  local digits=${target%#} suffix=""
  [[ "$digits" =~ ^[0-9]{1,8}$ ]] || return 1
  [[ "$target" != *# ]] || suffix="#"
  target="$((10#$digits))$suffix"
  local deadline=$((SECONDS+10))
  while ((SECONDS < deadline)); do
    live_pid=$(find_pid) || return 1
    [[ "$live_pid" == "$pid" ]] || return 1
    if result=$(/usr/bin/python3 "$APP_DIR/bin/alltune2-native-control.py" "$port" "$pid" 2>/dev/null) && [[ "$result" == "$target $slot" ]]; then
      return 0
    fi
    sleep 0.10
  done
  return 1
}

dmr_usrp_port() {
  local port
  port=$(read_ini_value native_audio usrp_listen_port "$CFG_FILE") || return 1
  [[ "$port" =~ ^[0-9]{1,5}$ ]] || return 1
  ((10#$port >= 1 && 10#$port <= 65535)) || return 1
  printf '%d\n' "$((10#$port))"
}

dmr_port_owner() {
  local port sockets
  port=$(dmr_usrp_port) || return 1
  sockets=$(timeout 2 ss -H -uanp 2>/dev/null) || return 1
  awk -v port="$port" '$4 ~ (":" port "$")' <<< "$sockets"
}

dmr_bridge_socket() {
  local owner="$1" rest
  [[ "$owner" != *$'\n'* && "$owner" == *'"Analog_Bridge"'* && "$owner" == *pid=* ]] || return 1
  rest=${owner#*pid=}
  [[ "$rest" != *pid=* ]]
}

dmr_recovery_permitted() {
  local owner
  owner=$(dmr_port_owner) || return 1
  [[ -z "$owner" ]] || dmr_bridge_socket "$owner"
}

dmr_restore_audio() {
  local owner deadline
  owner=$(dmr_port_owner) || return 1
  if [[ -n "$owner" ]]; then
    dmr_bridge_socket "$owner" || return 1
    systemctl is-active --quiet analog_bridge || return 1
  fi
  systemctl stop mmdvm_bridge >/dev/null 2>&1 || return 1
  systemctl start md380-emu >/dev/null 2>&1 || return 1
  if [[ -z "$owner" ]]; then
    # Recheck before starting: never restore over another observed owner.
    dmr_recovery_permitted || return 1
    systemctl start analog_bridge >/dev/null 2>&1 || return 1
  fi
  deadline=$((SECONDS+12))
  while ((SECONDS < deadline)); do
    owner=$(dmr_port_owner) || return 1
    if dmr_bridge_socket "$owner" && systemctl is-active --quiet analog_bridge && systemctl is-active --quiet md380-emu; then
      return 0
    fi
    [[ -z "$owner" ]] || dmr_bridge_socket "$owner" || return 1
    sleep 0.25
  done
  return 1
}

dmr_prepare_native_audio() {
  local owner interval="${DMR_PORT_RELEASE_INTERVAL:-0.1}"
  # Validate the configured port and observe ownership before any service change.
  dmr_recovery_permitted || return 1
  if ! systemctl stop mmdvm_bridge >/dev/null 2>&1 ||
     ! systemctl stop analog_bridge >/dev/null 2>&1 ||
     ! systemctl stop md380-emu >/dev/null 2>&1; then
    return 1
  fi
  for _ in {1..20}; do
    if ! owner=$(dmr_port_owner); then break; fi
    [[ -n "$owner" ]] || return 0
    sleep "$interval"
  done
  return 1
}

# Publish the existing lifecycle marker before touching the audio path. A
# failed write must prevent startup; a crash must not erase the obligation.
dmr_write_state() {
  local active="$1" target="$2" pid="${3-}" handoff_from="${4-}" link="${5-}" staged
  staged=$(mktemp "$STATE_FILE.XXXXXXXX") || return 1
  if ! { printf 'active=%s\ntarget=%s\npid=%s\n' "$active" "$target" "$pid" &&
         { [[ -z "$handoff_from" ]] || printf 'handoff_from=%s\n' "$handoff_from"; } &&
         { [[ "$link" != retained ]] || printf 'handoff_link=retained\n'; }; } > "$staged" ||
     ! mv -fT -- "$staged" "$STATE_FILE"; then
    rm -f -- "$staged"
    return 1
  fi
  # The PID file is only a hint; exact executable discovery is authoritative.
  if [[ -n "$pid" ]]; then
    printf '%s\n' "$pid" > "$PID_FILE" || return 1
  else
    rm -f -- "$PID_FILE" || return 1
  fi
  dmr_publish_observation "$active" "$target" "$pid"
}

# Used only by a failed startup. No stale marker authorizes unlinking a
# currently established link. Keep the marker on every uncertain outcome.
dmr_abort_startup() {
  local unlink_ok=true
  # A retained link is deliberately part of this synchronous startup. Remove
  # it before attempting to stop a failed destination, even if retirement
  # later fails. A normal/old marker alone does not authorize unlinking.
  if [[ "${DMR_HANDOFF_LINK:-absent}" == retained ]]; then
    disconnect_private_node || unlink_ok=false
  fi
  stop_proc || return 1
  [[ "$unlink_ok" == true ]] || return 1
  dmr_recovery_permitted || return 1
  [[ "$(private_link_state /usr/sbin/asterisk "$(read_mynode)" "$(read_private_node)")" == absent ]] || return 1
  dmr_restore_audio || return 1
  clear_state || return 1
}

# A pending marker must block even config writes made by start/tune wrappers.
dmr_start_allowed() {
  local pid
  pid=$(find_pid) || return 1
  [[ ! -L "$STATE_FILE" ]] && [[ -n "$pid" || ! -e "$STATE_FILE" ]]
}

# All three native DMR helpers use the same read-only private-link observation.
link_present() {
  local main_node="$1" private_node="$2"
  [[ -n "$main_node" && -n "$private_node" ]] || return 1
  /usr/sbin/asterisk -rx "rpt nodes ${main_node}" 2>/dev/null |
    grep -Eq "(^|[[:space:]])[TC]${private_node}([[:space:]]|$)"
}

# Destination preflight only. Recovery must never depend on an editable
# enabled flag or a newly invalid gain setting.
native_audio_enabled() {
  local value
  value=$(read_ini_value native_audio enabled "$CFG_FILE") || return 1
  case "${value,,}" in 1|yes|true|on) return 0;; *) return 1;; esac
}

# Serialize each status reply in one interpreter, rather than starting a
# separate interpreter for every string field. Preserve the public JSON schema.
dmr_status_json() {
  local running_key="$1" config_file="$2" ok="$3" action="$4" message="$5"
  local active="$6" target="$7" pid="$8" verified="${9:-null}"
  local slot="${10:-}" matches="${11:-null}" main_node private_node link=false pending=false
  main_node="$(read_mynode)"
  private_node="$(read_private_node)"
  if link_present "$main_node" "$private_node"; then link=true; fi
  if [[ -z "$pid" && -e "$STATE_FILE" ]]; then pending=true; fi
  python3 - "$running_key" "$config_file" "$ok" "$action" "$message" "$active" \
    "$target" "$pid" "$verified" "$slot" "$matches" "$link" "$pending" \
    "$(service_state mmdvm_bridge)" "$(service_state analog_bridge)" \
    "$STATE_FILE" "$PID_FILE" "$LOG_FILE" <<'PY_STATUS'
import json, sys
(key, config, ok, action, message, active, target, pid, verified, slot,
 matches, link, pending, mmdvm, analog, state, pidfile, log) = sys.argv[1:]
result = {
    "ok": json.loads(ok), "action": action, "message": message,
    "active": json.loads(active), "recovery_pending": json.loads(pending),
    "target": target, key: bool(pid), "mmdvm_bridge": mmdvm,
    "analog_bridge": analog, "pid": pid, "config_file": config,
    "state_file": state, "pid_file": pidfile, "log_file": log,
    "private_node_linked": json.loads(link),
}
if key == "ipsc3d_running":
    result.update(target_verified=json.loads(verified), slot=slot,
                  target_config_matches=json.loads(matches))
print(json.dumps(result))
PY_STATUS
}

# Apply related configuration keys together, skip unchanged values, and publish
# atomically with the original owner/mode. No partial INI on failed writes.
dmr_write_ini_values() {
  local file="$1"; shift
  python3 - "$file" 3< <(if (($#)); then printf '%s\0' "$@"; fi) <<'PY_INI'
import configparser, os, stat, sys, tempfile
path = sys.argv[1]
with os.fdopen(3, 'rb') as updates:
    raw = updates.read()
if raw and not raw.endswith(b'\0'):
    raise ValueError("Truncated configuration update")
values = [os.fsdecode(v) for v in raw.split(b'\0')[:-1]] if raw else []
if len(values) % 3:
    raise ValueError("Expected section/key/value triples")
meta = os.stat(path, follow_symlinks=False)
if not stat.S_ISREG(meta.st_mode):
    raise ValueError("Expected regular private configuration")
cp = configparser.ConfigParser(interpolation=None)
cp.optionxform = str
with open(path) as f:
    cp.read_file(f)
changed = False
for i in range(0, len(values), 3):
    section, key, value = values[i:i+3]
    if not cp.has_section(section):
        cp.add_section(section)
    if cp.get(section, key, fallback=None, raw=True) != value:
        cp.set(section, key, value)
        changed = True
if changed:
    fd, temp = tempfile.mkstemp(prefix=".alltune2-config-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w") as f:
            os.fchown(f.fileno(), meta.st_uid, meta.st_gid)
            os.fchmod(f.fileno(), stat.S_IMODE(meta.st_mode))
            cp.write(f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
PY_INI
}

service_state() {
  local name="$1"
  systemctl is-active "$name" 2>/dev/null || true
}

read_ini_value() {
  local section="$1"
  local key="$2"
  local file="$3"
  awk -F= -v s="$section" -v k="$key" '
    BEGIN{insec=0}
    /^[[:space:]]*\[/ {
      sec=$0
      gsub(/^[[:space:]]*\[/,"",sec)
      gsub(/\][[:space:]]*$/,"",sec)
      insec=(sec==s)
      next
    }
    insec && $1 ~ "^[[:space:]]*" k "[[:space:]]*$" {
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
  ' "$file" 2>/dev/null
}

require_file() {
  [[ -e "$1" ]] || fail_json "check" "Required file not found: $1"
}

# Direct BM/TGIF handoff: transfer the single durable recovery obligation
# only after the old daemon is verified absent and the audio/link state is safe. The
# caller holds the existing API lifecycle lock. No other network is changed.
# Incompatible setups return a read-only fallback before any mutation.
dmr_handoff_unavailable() {
  printf '{"ok":false,"handoff_unavailable":true}\n'
  exit 0
}

dmr_native_config_enabled() {
  local v
  v=$(read_ini_value native_audio enabled "$1") || return 1
  case "${v,,}" in 1|yes|true|on) return 0;; *) return 1;; esac
}

dmr_same_native_endpoint() {
  local a="$1" b="$2" key x y
  dmr_native_config_enabled "$a" && dmr_native_config_enabled "$b" || return 1
  for key in usrp_host usrp_listen_port usrp_send_port; do
    x=$(read_ini_value native_audio "$key" "$a") || return 1
    y=$(read_ini_value native_audio "$key" "$b") || return 1
    [[ -n "$x" && "$x" == "$y" ]] || return 1
    if [[ "$key" == usrp_host ]]; then
      [[ "$x" == 127.0.0.1 ]] || return 1
    else
      [[ "$x" =~ ^[0-9]{1,5}$ ]] && ((10#$x >= 1 && 10#$x <= 65535)) || return 1
    fi
  done
}

dmr_same_private_nodes() {
  local a="$1" b="$2" main remote key expected
  main=$(read_mynode) || return 1
  remote=$(read_private_node) || return 1
  [[ "$main" =~ ^[0-9]+$ && "$remote" =~ ^[0-9]+$ && "$main" != "$remote" ]] || return 1
  # TGIF synchronizes its private-node IDs from the main config on startup.
  # Refuse direct handoff if the currently loaded configuration differs.
  local global_main global_remote
  global_main=$(awk -F= '/^[[:space:]]*MYNODE[[:space:]]*=/{v=$2; sub(/;.*/,"",v); gsub(/[\r"[:space:]]/,"",v); print v; exit}' "$ALLTUNE_CFG") || return 1
  global_remote=$(awk -F= '/^[[:space:]]*DVSWITCH_NODE[[:space:]]*=/{v=$2; sub(/;.*/,"",v); gsub(/[\r"[:space:]]/,"",v); print v; exit}' "$ALLTUNE_CFG") || return 1
  [[ "$global_main" == "$main" && "$global_remote" == "$remote" ]] || return 1
  for key in mynode private_node; do
    expected="$main"; [[ "$key" != private_node ]] || expected="$remote"
    [[ "$(read_ini_value private_node "$key" "$a")" == "$expected" &&
       "$(read_ini_value private_node "$key" "$b")" == "$expected" ]] || return 1
  done
}

dmr_bridges_inactive() {
  local service status
  for service in mmdvm_bridge analog_bridge md380-emu; do
    status=$(systemctl is-active "$service" 2>/dev/null) || :
    [[ "$status" == inactive ]] || return 1
  done
}

# A process ID alone does not prove that native audio initialization succeeded.
# Observe the configured USRP listener; refuse foreign or ambiguous owners.
wait_for_native_usrp_ready() {
  local pid="$1" owner observed
  [[ "$pid" =~ ^[1-9][0-9]*$ ]] || return 1
  for _ in {1..30}; do
    owner=$(dmr_port_owner) || return 1
    if [[ -n "$owner" ]]; then
      dmr_exact_socket_owner "$owner" "$pid" || return 1
      observed=$(find_pid) || return 1
      [[ "$observed" == "$pid" ]] || return 1
      return 0
    fi
    sleep 0.10
  done
  return 1
}

dmr_exact_socket_owner() {
  local owner="$1" pid="$2" remainder
  [[ "$pid" =~ ^[1-9][0-9]*$ && "$owner" != *$'\n'* && "$owner" == *"pid=$pid,"* ]] || return 1
  remainder=${owner#*pid=}
  [[ "$remainder" != *pid=* ]]
}

# Conservative fast path: require the expected direct loopback transceive
# pair on both sides. An omitted, malformed or monitor link is not eligible.
dmr_local_transceive_side() {
  local node="$1" peer="$2" direction="$3" modes
  private_link_established /usr/sbin/asterisk "$node" "$peer" "$direction" || return 1
  modes=$(timeout 2 /usr/sbin/asterisk -rx "rpt nodes $node" 2>/dev/null) || return 1
  awk -v p="$peer" '
    /^\*+[[:space:]]*CONNECTED NODES[[:space:]]*\*+[[:space:]]*$/ {h++; next}
    !NF {next}
    h==1 {gsub(/,/," "); for(i=1;i<=NF;i++){if($i!~/^[TRLC][[:alnum:]_.:-]+$/ || $i=="R000000") bad++; if(substr($i,2)==p){n++; if($i=="T" p) good++}}; next}
    {bad++}
    END {exit !(h==1 && n==1 && good==1 && !bad)}' <<< "$modes"
}

dmr_local_transceive() {
  local main remote
  main=$(read_mynode) || return 1
  remote=$(read_private_node) || return 1
  [[ "$main" =~ ^[0-9]+$ && "$remote" =~ ^[0-9]+$ && "$main" != "$remote" ]] || return 1
  dmr_local_transceive_side "$main" "$remote" OUT && dmr_local_transceive_side "$remote" "$main" IN
}

# Match the configured USRP stream exactly, not an arbitrary channel. A
# missing/duplicate/invalid row fails closed. No PTT packet is synthesized.
dmr_usrp_key_state() {
  local host listen send output
  host=$(read_ini_value native_audio usrp_host "$CFG_FILE") || return 1
  listen=$(dmr_usrp_port) || return 1
  send=$(read_ini_value native_audio usrp_send_port "$CFG_FILE") || return 1
  [[ "$host" == 127.0.0.1 && "$send" =~ ^[0-9]{1,5}$ ]] && ((10#$send >= 1 && 10#$send <= 65535)) || return 1
  output=$(timeout 2 /usr/sbin/asterisk -rx 'usrp show' 2>/dev/null) || return 1
  # Use the literal prefix and strict remaining fields; the driver pads no.
  awk -v stream="$host:$listen:$((10#$send)):" '
    $1=="Channel" && $2==stream {
      n++; line=$0; sub(/^Channel [^ ]+: /,"",line);
      if(line ~ /^Tx keyed no[[:space:]]*, Rx keyed 0, Read [0-9]+, Write [0-9]+[[:space:]]*$/) idle++;
      else if(line ~ /^Tx keyed no[[:space:]]*, Rx keyed [1-9][0-9]*, Read [0-9]+, Write [0-9]+[[:space:]]*$/) rx++;
      else if(line ~ /^Tx keyed yes[[:space:]]*, Rx keyed [0-9]+, Read [0-9]+, Write [0-9]+[[:space:]]*$/) tx++;
    }
    END {if(n!=1) exit 1; if(idle==1) print "idle"; else if(rx==1) print "receive"; else if(tx==1) print "transmit"; else exit 1}' <<< "$output"
}

dmr_private_input_quiet() {
  local node output
  node=$(read_private_node) || return 1
  [[ "$node" =~ ^[0-9]+$ ]] || return 1
  output=$(timeout 2 /usr/sbin/asterisk -rx "rpt stats $node" 2>/dev/null) || return 1
  awk -v n="$node" '
    $0 ~ /^\*+[[:space:]]*NODE [0-9]+ STATISTICS[[:space:]]*\*+[[:space:]]*$/ {h++; if($3==n) good++}
    /^Signal on input[.]+:[[:space:]]*/ {s++; if($NF=="NO") idle++}
    END {exit !(h==1 && good==1 && s==1 && idle==1)}' <<< "$output"
}

dmr_usrp_quiet() {
  # Bounded drain check after the outgoing socket has disappeared. A local
  # transmission or ambiguous observation is never treated as idle.
  local state i
  for i in {1..5}; do
    state=$(dmr_usrp_key_state) || return 1
    case "$state" in
      idle)
        if dmr_private_input_quiet; then
          sleep 0.10
          [[ "$(dmr_usrp_key_state)" == idle ]] && dmr_private_input_quiet && return 0
          return 1
        fi;;
      receive) ;;
      *) return 1;;
    esac
    ((i==5)) || sleep 0.10
  done
  return 1
}

dmr_native_handoff_released() {
  local owner
  dmr_bridges_inactive || return 1
  owner=$(dmr_port_owner) || return 1
  [[ -z "$owner" ]]
}

dmr_native_handoff_idle() {
  local link="${1:-absent}"
  dmr_native_handoff_released || return 1
  if [[ "$link" == retained ]]; then
    dmr_local_transceive && dmr_usrp_quiet
  else
    [[ "$(private_link_state /usr/sbin/asterisk "$(read_mynode)" "$(read_private_node)")" == absent ]]
  fi
}

dmr_other_inactive() {
  local backend="$1" helper running_key observation
  case "$backend" in
    bmtd) helper="$APP_DIR/bmtd/alltune2-bmtd-helper.sh"; running_key=bmtd_running;;
    tgifd) helper="$APP_DIR/tgif/alltune2-tgifd-helper.sh"; running_key=tgif_running;;
    ipsc3d) helper="$APP_DIR/ipsc3/alltune2-ipsc3d-helper.sh"; running_key=ipsc3d_running;;
    m17d)
      observation=$(/usr/bin/python3 "$APP_DIR/bin/alltune2-dmr-process.py" m17-presence) || return 1
      [[ "$observation" == absent ]]; return;;
    *) return 1;;
  esac
  observation=$(env -u BIN_FILE -u CFG_FILE -u BMTD_DIR -u TGIFD_DIR -u IPSC3D_DIR APP_DIR="$APP_DIR" "$helper" status) || return 1
  python3 -c 'import json,sys; x=json.load(sys.stdin); sys.exit(not (x.get("ok") is True and x.get("active") is False and x.get("recovery_pending") is False and x.get(sys.argv[1]) is False))' "$running_key" <<< "$observation" 2>/dev/null
}

# Called only after stop_proc, under the existing lifecycle authority.
# The old DMR stop path could stop the daemon and then refuse all future
# recovery if its private link survived the first unlink attempt.
dmr_retire_stopped_private_link() {
  local source="$1" owner main remote other pid marker_mode
  case "$source" in bmtd|tgifd|ipsc3d) ;; *) return 1;; esac
  [[ "$STATE_FILE" == "/run/alltune2-$source.state" && -f "$STATE_FILE" && ! -L "$STATE_FILE" ]] || return 1
  marker_mode=$(stat -c '%u:%a:%h' -- "$STATE_FILE") || return 1
  [[ "$marker_mode" == 0:600:1 ]] || return 1
  pid=$(find_pid) || return 1
  [[ -z "$pid" ]] || return 1
  for other in bmtd tgifd ipsc3d m17d; do
    [[ "$other" == "$source" ]] && continue
    dmr_other_inactive "$other" || return 1
  done
  dmr_recovery_permitted || return 1
  main=$(read_mynode) || return 1
  remote=$(read_private_node) || return 1
  # No unlink is authorized by a marker when both sides are already absent.
  if [[ "$(private_link_state /usr/sbin/asterisk "$main" "$remote")" == absent &&
        "$(private_link_state /usr/sbin/asterisk "$remote" "$main")" == absent ]] &&
     private_node_idle_verified /usr/sbin/asterisk "$remote"; then
    return 0
  fi
  # A surviving link needs stronger authority than an idle-path recovery.
  # Only the normal active-session marker is sufficient; incomplete transfer
  # records are deliberately not allowed to unlink an existing connection.
  awk 'NR==1{a=($0=="active=true")} NR==2{t=($0~/^target=[0-9]+#?$/)} NR==3{p=($0~/^pid=[1-9][0-9]*$/)} END{exit !(NR==3&&a&&t&&p)}' "$STATE_FILE" || return 1
  dmr_same_private_nodes "$CFG_FILE" "$CFG_FILE" || return 1
  dmr_native_handoff_released || return 1
  private_link_retire_pair /usr/sbin/asterisk "$main" "$remote" || return 1
  dmr_recovery_permitted
}

dmr_resume_allowed() {
  local target="$1" source="$2" pid marker expected
  DMR_HANDOFF_LINK=absent
  case "$source" in bmtd|tgifd|ipsc3d|m17d) ;; *) return 1;; esac
  native_audio_enabled || return 1
  [[ -f "$STATE_FILE" && ! -L "$STATE_FILE" && ! -e "${STATE_FILE%/*}/alltune2-$source.state" && ! -L "${STATE_FILE%/*}/alltune2-$source.state" ]] || return 1
  # Exact marker, not merely a stale stopped-backend state.
  marker=$(cat -- "$STATE_FILE") || return 1
  expected=$(printf 'active=false\ntarget=%s\npid=\nhandoff_from=%s' "$target" "$source")
  if [[ "$source" == m17d ]]; then
    local digest
    digest=$(source "$APP_DIR/bin/alltune2-m17-recovery.sh" &&
      m17_recovery_digest "$APP_DIR/m17d/config/m17d.ini") || return 1
    [[ "$digest" =~ ^[0-9a-f]{64}$ && "$marker" == "$expected"$'\nm17_digest='"$digest"$'\nscope=dmr' ]] || return 1
  else
    [[ "$marker" == "$expected" || "$marker" == "$expected"$'\nhandoff_link=retained' ]] || return 1
  fi
  pid=$(find_pid) || return 1
  [[ -z "$pid" ]] || return 1
  dmr_other_inactive "$source" || return 1
  if [[ "$marker" == "$expected"$'\nhandoff_link=retained' ]]; then DMR_HANDOFF_LINK=retained; fi
  dmr_handoff_resume_audio "$target" "$source"
}

# If keying or link mode changed during the transfer, downgrade to the
# previous verified unlink/relink handoff. Never launch over another owner.
dmr_handoff_resume_audio() {
  local target="$1" source="$2"
  if dmr_native_handoff_idle "$DMR_HANDOFF_LINK"; then return 0; fi
  [[ "$DMR_HANDOFF_LINK" == retained ]] || return 1
  dmr_native_handoff_released || return 1
  disconnect_private_node || return 1
  dmr_native_handoff_idle absent || return 1
  dmr_write_state false "$target" '' "$source" || return 1
  DMR_HANDOFF_LINK=absent
}

dmr_handoff_to() {
  local source="$1" destination="$2" target="$3" other_helper other_cfg other_state other_bin arch runtime pid owner link=absent key_state
  local slot="${4-}" server="${5-}" section host port key
  [[ "$source" != "$destination" ]] || fail_json handoff 'Identical handoff endpoints.'
  case "$source" in
    bmtd) runtime="$TMP_CFG";;
    tgifd|ipsc3d) runtime="$CFG_FILE";;
    *) fail_json handoff 'Unsupported source.';;
  esac
  case "$destination" in
    bmtd)
      [[ "$target" =~ ^[0-9]{1,7}#?$ ]] || fail_json handoff 'Invalid destination target.'
      other_helper="$APP_DIR/bmtd/alltune2-bmtd-helper.sh"
      other_cfg="$APP_DIR/bmtd/config/bmtd.ini";;
    tgifd)
      [[ "$target" =~ ^[0-9]+$ ]] || fail_json handoff 'Invalid destination target.'
      other_helper="$APP_DIR/tgif/alltune2-tgifd-helper.sh"
      other_cfg="$APP_DIR/tgif/config/tgifd.ini";;
    ipsc3d)
      [[ "$target" =~ ^[0-9]{1,8}$ ]] && ((10#$target >= 1 && 10#$target <= 16777215)) || fail_json handoff 'Invalid IPSC3 target.'
      target=$((10#$target))
      [[ "$slot" =~ ^[12]$ ]] || fail_json handoff 'Invalid IPSC3 timeslot.'
      case "$server" in us|vk|nz|freedmr_uk|uk) section="server_$server";; *) fail_json handoff 'Invalid IPSC3 server.';; esac
      other_helper="$APP_DIR/ipsc3/alltune2-ipsc3d-helper.sh"
      other_cfg="$APP_DIR/ipsc3/config/ipsc3d.ini"
      # Validate destination profile before retiring the working source.
      [[ -r "$other_cfg" ]] || dmr_handoff_unavailable
      host=$(read_ini_value "$section" host "$other_cfg") || fail_json handoff 'IPSC3 profile unavailable.'
      port=$(read_ini_value "$section" port "$other_cfg") || fail_json handoff 'IPSC3 profile unavailable.'
      key=$(read_ini_value "$section" security_key "$other_cfg") || fail_json handoff 'IPSC3 profile unavailable.'
      [[ -n "$host" && -n "$key" && "$port" =~ ^[0-9]{1,5}$ ]] && ((10#$port >= 1 && 10#$port <= 65535)) || fail_json handoff 'Invalid IPSC3 profile.';;
    *) fail_json handoff 'Unsupported destination.';;
  esac
  other_state="${STATE_FILE%/*}/alltune2-$destination.state"
  # Fall back to the established full stop/start for non-native or differing
  # configurations, before changing anything.
  [[ -x "$other_helper" && -r "$other_cfg" && -r "$runtime" ]] || dmr_handoff_unavailable
  dmr_same_native_endpoint "$CFG_FILE" "$runtime" && dmr_same_native_endpoint "$runtime" "$other_cfg" || dmr_handoff_unavailable
  dmr_same_private_nodes "$runtime" "$other_cfg" || dmr_handoff_unavailable
  arch=$(dpkg --print-architecture 2>/dev/null || uname -m 2>/dev/null || true)
  case "$destination:$arch" in
    bmtd:amd64|bmtd:x86_64) other_bin="$APP_DIR/bmtd/bin/bmtdamd";;
    bmtd:arm64|bmtd:aarch64) other_bin="$APP_DIR/bmtd/bin/bmtd";;
    tgifd:amd64|tgifd:x86_64) other_bin="$APP_DIR/tgif/bin/tgifdamd";;
    tgifd:arm64|tgifd:aarch64) other_bin="$APP_DIR/tgif/bin/tgifd";;
    ipsc3d:amd64|ipsc3d:x86_64) other_bin="$APP_DIR/ipsc3/bin/ipsc3d-amd64";;
    ipsc3d:arm64|ipsc3d:aarch64) other_bin="$APP_DIR/ipsc3/bin/ipsc3d-arm64";;
    *) fail_json handoff 'Destination architecture unsupported.';;
  esac
  [[ -f "$other_bin" && -x "$other_bin" ]] || fail_json handoff 'Destination executable unavailable.'
  [[ -f "$STATE_FILE" && ! -L "$STATE_FILE" && ! -e "$other_state" && ! -L "$other_state" ]] || fail_json handoff 'Recovery state not suitable for handoff.'
  pid=$(find_pid) || fail_json handoff 'Source process observation failed.'
  [[ -n "$pid" ]] || fail_json handoff 'Source is no longer running.'
  # Require the source's completed startup record, not a partially written
  # or pending recovery marker that happens to have a live process.
  awk -v p="$pid" 'NR==1{a=($0=="active=true")} NR==2{t=($0~/^target=[0-9]+#?$/)} NR==3{i=($0=="pid=" p)} END{exit !(NR==3&&a&&t&&i)}' "$STATE_FILE" || fail_json handoff 'Source active marker does not match running process.'
  local third
  for third in bmtd tgifd ipsc3d; do
    [[ "$third" == "$source" || "$third" == "$destination" ]] && continue
    [[ ! -e "${STATE_FILE%/*}/alltune2-$third.state" && ! -L "${STATE_FILE%/*}/alltune2-$third.state" ]] || fail_json handoff 'Another native recovery obligation exists.'
  done
  [[ ! -e /run/alltune2-m17-recovery.sha256 && ! -L /run/alltune2-m17-recovery.sha256 && ! -e /run/alltune2-m17-retune-handoff && ! -L /run/alltune2-m17-retune-handoff ]] || fail_json handoff 'M17 recovery obligation exists.'
  owner=$(dmr_port_owner) || fail_json handoff 'USRP observation failed.'
  dmr_exact_socket_owner "$owner" "$pid" || fail_json handoff 'Source USRP ownership not exclusive.'
  dmr_bridges_inactive || fail_json handoff 'Legacy services not verified inactive.'
  dmr_other_inactive "$destination" || fail_json handoff 'Destination is not verified inactive.'

  # Prefer retention only when the direct pair and USRP state are observable.
  # Active local transmission or uncertain observations use the known path.
  key_state=$(dmr_usrp_key_state) || key_state=unknown
  if [[ "$key_state" == idle || "$key_state" == receive ]] && dmr_local_transceive; then
    link=retained
  else
    disconnect_private_node || fail_json handoff 'Private link removal unverified.'
  fi
  if ! stop_proc; then
    # If retirement failed, do not start another owner. Remove the private
    # link if retained so this failure cannot leave the audio path connected.
    if [[ "$link" == retained ]]; then disconnect_private_node || :; fi
    fail_json handoff 'Source process termination unverified.'
  fi
  if [[ "$link" == retained ]]; then
    # Forced termination is not evidence of a clean remote audio shutdown.
    # Do not retain a link after SIGKILL, even if the local USRP is now quiet.
    if [[ "$DMR_STOP_FORCED" == true ]] || ! dmr_native_handoff_idle retained; then
      link=absent
    fi
  fi
  if [[ "$link" == absent ]]; then
    disconnect_private_node || fail_json handoff 'Final private link removal unverified.'
    dmr_native_handoff_idle absent || fail_json handoff 'Audio release unverified; recovery pending.'
  fi
  # Existing marker remains with source on any failure before rename. After
  # the atomic rename, destination owns recovery even if exec is interrupted.
  dmr_write_state false "$target" '' "$source" "$link" || dmr_handoff_failure "$link" 'Recovery marker update failed.'
  if [[ "$source" == bmtd ]]; then
    rm -f -- "$TMP_CFG" || dmr_handoff_failure "$link" 'Source runtime cleanup failed.'
  fi
  [[ ! -e "$other_state" && ! -L "$other_state" ]] || dmr_handoff_failure "$link" 'Destination recovery marker appeared.'
  mv -nT -- "$STATE_FILE" "$other_state" || dmr_handoff_failure "$link" 'Recovery transfer failed.'
  [[ ! -e "$STATE_FILE" && -f "$other_state" ]] || dmr_handoff_failure "$link" 'Recovery transfer unverified.'
  exec env -u BIN_FILE -u CFG_FILE -u BMTD_DIR -u TGIFD_DIR -u IPSC3D_DIR APP_DIR="$APP_DIR" "$other_helper" resume-handoff "$target" "$source" "$slot" "$server"
  dmr_handoff_failure "$link" 'Destination helper launch failed.'
}

# Failure after process retirement: remove only the configured private link
# if it was deliberately retained in this operation. Preserve recovery state.
dmr_handoff_failure() {
  if [[ "$1" == retained ]]; then disconnect_private_node || :; fi
  fail_json handoff "$2"
}

# The reverse private link can outlive the main-side unlink briefly.
# Wait only after the source process has stopped, and never accept unknown
# ownership or start another daemon while release remains unverified.
dmr_wait_m17_handoff_idle() {
  local i
  for ((i=0; i<21; i++)); do
    dmr_native_handoff_idle absent && private_node_idle_verified /usr/sbin/asterisk "$(read_private_node)" && return 0
    ((i==20)) || sleep 0.1
  done
  return 1
}

# Native DMR -> M17: validate both endpoints BEFORE retiring the source.
# Keep all legacy services inactive. Transfer exactly one root recovery marker
# by same-directory rename, so interruption never loses the duty to restore.
dmr_handoff_to_m17() {
  local source="$1" target="$2" runtime pid owner other digest preflight
  local m17_cfg="$APP_DIR/m17d/config/m17d.ini" m17_helper="$APP_DIR/m17d/alltune2-m17d-helper.sh"
  local m17_marker="${STATE_FILE%/*}/alltune2-m17-recovery.sha256"
  case "$source" in bmtd) runtime="$TMP_CFG";; tgifd|ipsc3d) runtime="$CFG_FILE";; *) fail_json handoff 'Invalid DMR source.';; esac
  [[ "$target" == M17-M17# || "$target" =~ ^M17-[A-Z0-9-]+[[:space:]][A-Z]$ ]] || fail_json handoff 'Invalid M17 target.'
  [[ -x "$m17_helper" && -r "$m17_cfg" && -r "$runtime" ]] || dmr_handoff_unavailable
  dmr_same_native_endpoint "$CFG_FILE" "$runtime" && dmr_same_native_endpoint "$runtime" "$m17_cfg" &&
    dmr_same_private_nodes "$runtime" "$m17_cfg" || dmr_handoff_unavailable
  local service ast
  service=$(read_ini_value private_node analog_bridge_service "$m17_cfg") || dmr_handoff_unavailable
  ast=$(read_ini_value private_node asterisk_bin "$m17_cfg") || dmr_handoff_unavailable
  [[ "${service:-analog_bridge}" == analog_bridge && "${ast:-/usr/sbin/asterisk}" == /usr/sbin/asterisk ]] || dmr_handoff_unavailable
  preflight=$("$m17_helper" preflight "$target") || fail_json handoff 'M17 destination preflight failed.'
  python3 -c 'import json,sys; x=json.load(sys.stdin); sys.exit(not (x.get("ok") is True and x.get("target")==sys.argv[1]))' "$target" <<< "$preflight" || fail_json handoff 'M17 destination unavailable; current network unchanged.'
  [[ -f "$STATE_FILE" && ! -L "$STATE_FILE" && ! -e "$m17_marker" && ! -L "$m17_marker" ]] || fail_json handoff 'Recovery marker unverified.'
  pid=$(find_pid) || fail_json handoff 'Source process observation failed.'
  [[ -n "$pid" ]] || fail_json handoff 'Source no longer running.'
  awk -v p="$pid" 'NR==1{a=($0=="active=true")} NR==2{t=($0~/^target=[0-9]+#?$/)} NR==3{i=($0=="pid=" p)} END{exit !(NR==3&&a&&t&&i)}' "$STATE_FILE" || fail_json handoff 'Source marker differs from process.'
  for other in bmtd tgifd ipsc3d; do
    [[ "$other" == "$source" ]] && continue
    dmr_other_inactive "$other" || fail_json handoff 'Another native DMR owner or recovery obligation exists.'
  done
  dmr_other_inactive m17d || fail_json handoff 'M17 is not idle.'
  owner=$(dmr_port_owner) || fail_json handoff 'USRP observation failed.'
  dmr_exact_socket_owner "$owner" "$pid" && dmr_bridges_inactive || fail_json handoff 'Native audio ownership unverified.'
  # M17's stricter private-node isolation must be proven before stopping.
  private_link_established /usr/sbin/asterisk "$(read_mynode)" "$(read_private_node)" OUT &&
    private_link_established /usr/sbin/asterisk "$(read_private_node)" "$(read_mynode)" IN || dmr_handoff_unavailable
  source "$APP_DIR/bin/alltune2-m17-recovery.sh" || fail_json handoff 'M17 recovery support unavailable.'
  digest=$(m17_recovery_digest "$m17_cfg") || fail_json handoff 'M17 configuration unreadable.'
  [[ "$digest" =~ ^[0-9a-f]{64}$ ]] || fail_json handoff 'M17 configuration digest invalid.'
  disconnect_private_node || fail_json handoff 'Private link removal unverified.'
  stop_proc || fail_json handoff 'Source process termination unverified.'
  dmr_wait_m17_handoff_idle || fail_json handoff 'Audio release unverified; source recovery pending.'
  # After a forced stop use full ordinary recovery, not a fast handoff. Never
  # authorize the fallback before the old audio path is actually restored.
  if [[ "$DMR_STOP_FORCED" == true ]]; then
    dmr_restore_audio && clear_state || fail_json handoff 'Forced shutdown recovery failed.'
    exec "$m17_helper" start "$target"
    fail_json handoff 'M17 launch failed.'
  fi
  [[ "$(m17_recovery_digest "$m17_cfg")" == "$digest" ]] || fail_json handoff 'M17 configuration changed; source recovery pending.'
  # This record is safe under the old DMR marker name: explicit stop can
  # still restore audio. After rename only the M17 recovery helper owns it.
  native_marker_replace "$STATE_FILE" "$digest" scope=dmr "handoff_from=$source" "target=$target" || fail_json handoff 'Recovery marker preparation failed.'
  rm -f -- "$PID_FILE" || fail_json handoff 'Source PID cleanup failed.'
  if [[ "$source" == bmtd ]]; then rm -f -- "$TMP_CFG" || fail_json handoff 'Source runtime cleanup failed.'; fi
  native_marker_transfer "$STATE_FILE" "$m17_marker" || fail_json handoff 'Atomic recovery transfer failed.'
  exec "$m17_helper" resume-handoff "$target" "$source"
  fail_json handoff 'M17 destination launch failed.'
}
