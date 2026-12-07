# Boot-scoped recovery obligation. Root-owned /run; never use a web-writable
# state file as authority to unlink another session. The runner holds the
# M17 launcher lock throughout handoff and cleanup.
M17_RECOVERY_FILE=/run/alltune2-m17-recovery.sha256
m17_recovery_exists(){ [[ -e "$M17_RECOVERY_FILE" || -L "$M17_RECOVERY_FILE" ]]; }
# Recovery authorization protects identity, topology, endpoint and service
# settings. User-adjustable DSP values have no bearing on audio ownership.
# Hash every other byte, including unknown settings: do not silently weaken
# checks for changes to private nodes, ports, runtime paths or future options.
# This format is introduced only from an idle maintenance installation.
m17_recovery_digest(){
  /usr/bin/python3 - "$1" <<'M17_RECOVERY_DIGEST_PY'
import hashlib, pathlib, re, sys
adjustable = {b"rx_gain", b"tx_gain", b"limiter", b"agc_enabled",
              b"agc_target_rms", b"agc_min_gain", b"agc_max_gain",
              b"agc_attack_ms", b"agc_release_ms", b"agc_noise_gate_rms",
              b"agc_peak_limit"}
legacy = {b"rx_gain", b"tx_gain", b"agc_enabled"}
section = b""
retained = []
for raw in pathlib.Path(sys.argv[1]).read_bytes().splitlines(keepends=True):
    line = raw.strip()
    header = re.fullmatch(rb"\[([^\[\]\r\n]+)\]", line)
    if header:
        section = header.group(1).strip()
    elif b"=" in line and not line.startswith((b"#", b";")):
        key = line.split(b"=", 1)[0].strip()
        if (section == b"native_audio" and key in adjustable or
                section == b"audio" and key in legacy):
            continue
    retained.append(raw)
print(hashlib.sha256(b"".join(retained)).hexdigest())
M17_RECOVERY_DIGEST_PY
}
m17_recovery_begin(){
  local digest scope="${2:-m17}"
  [[ "$scope" == m17 || "$scope" == dmr ]] || return 1
  digest=$(m17_recovery_digest "$1") || return 1
  [[ "$digest" =~ ^[0-9a-f]{64}$ ]] || return 1
  (umask 077; set -o noclobber; if [[ "$scope" == dmr ]]; then
    printf '%s\nscope=dmr\n' "$digest" > "$M17_RECOVERY_FILE"
  else
    printf '%s\n' "$digest" > "$M17_RECOVERY_FILE"
  fi)
}
# A single recovery marker is moved atomically between root-owned files in
# /run. The prepared record must remain recoverable under the old name too.
# Plain digest = ordinary M17. Extended records cover both transfer directions.
m17_recovery_scope(){
  local config="$1" current record digest
  [[ -f "$M17_RECOVERY_FILE" && ! -L "$M17_RECOVERY_FILE" ]] || return 1
  current=$(m17_recovery_digest "$config") || return 1
  [[ "$current" =~ ^[0-9a-f]{64}$ ]] || return 1
  record=$(cat -- "$M17_RECOVERY_FILE") || return 1
  if [[ "$record" == "$current" ]]; then echo m17; return 0; fi
  local -a lines
  mapfile -t lines <<< "$record"
  if [[ ${#lines[@]} -eq 2 && "${lines[0]}" == "$current" && "${lines[1]}" == scope=dmr ]]; then
    echo dmr; return 0
  fi
  if [[ ${#lines[@]} -eq 4 && "${lines[0]}" == "$current" && "${lines[1]}" == scope=dmr &&
        "${lines[2]}" =~ ^handoff_from=(bmtd|tgifd|ipsc3d)$ &&
        "${lines[3]}" =~ ^target=(M17-M17\#|M17-[A-Z0-9-]+[[:space:]][A-Z])$ ]]; then
    echo dmr; return 0
  fi
  if [[ ${#lines[@]} -eq 6 && "${lines[0]}" == active=false &&
        "${lines[1]}" =~ ^target=[0-9]{1,8}\#?$ && "${lines[2]}" == pid= &&
        "${lines[3]}" == handoff_from=m17d && "${lines[4]}" == "m17_digest=$current" &&
        "${lines[5]}" == scope=dmr ]]; then
    echo dmr; return 0
  fi
  return 1
}
m17_recovery_matches(){ m17_recovery_scope "$1" >/dev/null; }
# Replace a prepared source marker atomically; no interval without a record.
native_marker_replace(){
  local path="$1" staged; shift
  [[ -f "$path" && ! -L "$path" ]] || return 1
  staged=$(mktemp "$path.prepare.XXXXXXXX") || return 1
  if ! printf '%s\n' "$@" > "$staged" || ! mv -fT -- "$staged" "$path"; then
    rm -f -- "$staged"; return 1
  fi
}
# Both names MUST reside in the same directory. No copy/unlink fallback.
# GNU mv -n may succeed without renaming; verify the actual resulting names.
native_marker_transfer(){
  local source="$1" destination="$2"
  [[ "${source%/*}" == "${destination%/*}" && "$source" != "$destination" &&
     -f "$source" && ! -L "$source" && ! -e "$destination" && ! -L "$destination" ]] || return 1
  mv -nT -- "$source" "$destination" || return 1
  [[ ! -e "$source" && ! -L "$source" && -f "$destination" && ! -L "$destination" ]]
}
m17_incoming_handoff_matches(){
  local config="$1" target="$2" source="$3" digest actual
  [[ "$source" =~ ^(bmtd|tgifd|ipsc3d)$ ]] || return 1
  m17_recovery_matches "$config" || return 1
  digest=$(m17_recovery_digest "$config") || return 1
  actual=$(cat -- "$M17_RECOVERY_FILE") || return 1
  [[ "$actual" == "$(printf '%s\nscope=dmr\nhandoff_from=%s\ntarget=%s' "$digest" "$source" "$target")" ]]
}
m17_recovery_finish(){
  m17_recovery_matches "$1" && rm -- "$M17_RECOVERY_FILE"
}

# Read a complete configuration snapshot in one process. Missing fields are
# empty, and an alternate is used only when the primary key is absent.
# NUL delimiters preserve empty values and spaces without eval or shell code.
m17_read_config_fields(){
  /usr/bin/python3 - "$@" <<'M17_FIELDS_PY'
import configparser, sys
path, *fields = sys.argv[1:]
cfg = configparser.ConfigParser(interpolation=None)
with open(path, encoding="utf-8") as fh:
    cfg.read_file(fh)
values = []
for spec in fields:
    value = ""
    for candidate in spec.split("|"):
        section, key = candidate.split(".", 1)
        if cfg.has_option(section, key):
            value = cfg.get(section, key).strip()
            break
    if "\0" in value:
        raise ValueError("Invalid NUL in M17 configuration")
    values.append(value.encode("utf-8") + b"\0")
sys.stdout.buffer.write(b"".join(values))
M17_FIELDS_PY
}

# The runner may defer bridge recovery only for an explicit retune of its
# own verified child. No web-writable file can authorize the fast path.
M17_RETUNE_HANDOFF_FILE=/run/alltune2-m17-retune-handoff
m17_retune_request(){
  local config="$1" pid="$2" digest
  [[ "$pid" =~ ^[1-9][0-9]*$ ]] && m17_recovery_matches "$config" || return 1
  digest=$(m17_recovery_digest "$config") || return 1
  (umask 077; set -o noclobber; printf '%s\n%s\n' "$digest" "$pid" > "$M17_RETUNE_HANDOFF_FILE")
}
m17_retune_requested(){
  local config="$1" pid="$2" digest actual
  [[ "$pid" =~ ^[1-9][0-9]*$ && -f "$M17_RETUNE_HANDOFF_FILE" && ! -L "$M17_RETUNE_HANDOFF_FILE" ]] || return 1
  m17_recovery_matches "$config" || return 1
  digest=$(m17_recovery_digest "$config") || return 1
  actual=$(cat -- "$M17_RETUNE_HANDOFF_FILE") || return 1
  [[ "$actual" == "$digest"$'\n'"$pid" ]]
}
m17_retune_exists(){ [[ -e "$M17_RETUNE_HANDOFF_FILE" || -L "$M17_RETUNE_HANDOFF_FILE" ]]; }
m17_retune_clear(){
  # A stale request can be cleared only under the launcher lock or by the
  # runner holding it, never merely by an informational status operation.
  if m17_retune_exists; then
    [[ -f "$M17_RETUNE_HANDOFF_FILE" && ! -L "$M17_RETUNE_HANDOFF_FILE" ]] || return 1
    rm -- "$M17_RETUNE_HANDOFF_FILE"
  fi
}

# Standard ASL3 native M17 uses the same idle legacy service contract as DMR.
# Custom Analog_Bridge service layouts keep their pre-existing behavior.
# Record the recovery duty BEFORE this operation, even if a stop fails.
m17_release_legacy_services(){
  local config="$1" service="$2" scope unit state
  scope=$(m17_recovery_scope "$config") || return 1
  if [[ "$scope" == m17 ]]; then
    systemctl stop "$service" || return 1
    return 0
  fi
  [[ "$service" == analog_bridge ]] || return 1
  for unit in mmdvm_bridge "$service" md380-emu; do
    state=$(systemctl is-active "$unit" 2>/dev/null) || :
    case "$state" in
      active|activating|deactivating|reloading|failed)
        systemctl stop "$unit" || return 1;;
      inactive) :;;
      *) return 1;;
    esac
    state=$(systemctl is-active "$unit" 2>/dev/null) || :
    [[ "$state" == inactive ]] || return 1
  done
}

# Shared bounded bridge recovery. Callers prove ownership of the original
# recovery obligation, launcher lock and private-link absence separately.
# Never start the bridge over an unknown/foreign USRP owner.
m17_restore_audio_path(){
  local service="$1" config="${2:-}" owner deadline scope=m17 state
  if [[ -n "$config" ]]; then
    scope=$(m17_recovery_scope "$config") || return 1
  fi
  owner=$(port_owner) || return 1
  if [[ -n "$owner" ]]; then
    single_socket_owner "$owner" '"Analog_Bridge"' || return 1
    systemctl is-active --quiet "$service" || return 1
  fi
  if [[ "$scope" == dmr ]]; then
    [[ "$service" == analog_bridge ]] || return 1
    state=$(systemctl is-active mmdvm_bridge 2>/dev/null) || :
    if [[ "$state" != inactive ]]; then
      # Ordinary native M17 may have failed partway through legacy release.
      # A transferred record, by contrast, must never have an active MMDVM.
      [[ "$(cat -- "$M17_RECOVERY_FILE")" == "$(printf '%s\nscope=dmr' "$(m17_recovery_digest "$config")")" ]] || return 1
      case "$state" in active|activating|deactivating|reloading|failed) :;; *) return 1;; esac
      systemctl stop mmdvm_bridge || return 1
      state=$(systemctl is-active mmdvm_bridge 2>/dev/null) || :
      [[ "$state" == inactive ]] || return 1
    fi
    systemctl start md380-emu || return 1
    systemctl is-active --quiet md380-emu || return 1
  fi
  if [[ -z "$owner" ]]; then
    owner=$(port_owner) || return 1
    [[ -z "$owner" ]] || return 1
    systemctl start "$service" || return 1
  fi
  deadline=$((SECONDS+15))
  while ((SECONDS < deadline)); do
    owner=$(port_owner) || return 1
    if single_socket_owner "$owner" '"Analog_Bridge"' && systemctl is-active --quiet "$service"; then return 0; fi
    [[ -z "$owner" ]] || single_socket_owner "$owner" '"Analog_Bridge"' || return 1
    sleep 0.25
  done
  return 1
}

m17_bridge_released(){
  local service="$1" owner state
  state=$(systemctl is-active "$service" 2>/dev/null) || :
  [[ "$state" == inactive ]] || return 1
  owner=$(port_owner) || return 1
  [[ -z "$owner" ]]
}

# A request without a matching recovery record is not authorization, but
# must still block an unrelated native start until explicit idle cleanup.
m17_recovery_pending(){ m17_recovery_exists || m17_retune_exists; }

# The child READY record certifies reflector ACK and its USRP socket only.
# The launcher publishes this separate root-only certificate AFTER the
# initial transceive pair is verified. No mode switch may precede it.
M17_LINK_READY_FILE=/run/alltune2-m17-link-ready
m17_link_ready_clear(){
  if [[ -e "$M17_LINK_READY_FILE" || -L "$M17_LINK_READY_FILE" ]]; then
    [[ -f "$M17_LINK_READY_FILE" && ! -L "$M17_LINK_READY_FILE" ]] || return 1
    rm -- "$M17_LINK_READY_FILE"
  fi
}
m17_link_ready_publish(){
  local pid="$1" staged
  [[ "$pid" =~ ^[1-9][0-9]*$ ]] || return 1
  [[ ! -e "$M17_LINK_READY_FILE" && ! -L "$M17_LINK_READY_FILE" ]] || return 1
  staged=$(mktemp "$M17_LINK_READY_FILE.prepare.XXXXXXXX") || return 1
  if ! printf '%s\n' "$pid" > "$staged" || ! mv -nT -- "$staged" "$M17_LINK_READY_FILE" || [[ -e "$staged" ]]; then
    rm -f -- "$staged"; return 1
  fi
}
m17_link_ready_matches(){
  local pid="$1" record
  [[ "$pid" =~ ^[1-9][0-9]*$ && -f "$M17_LINK_READY_FILE" && ! -L "$M17_LINK_READY_FILE" ]] || return 1
  [[ $(stat -c '%u:%a' -- "$M17_LINK_READY_FILE") == 0:600 ]] || return 1
  record=$(cat -- "$M17_LINK_READY_FILE") || return 1
  [[ "$record" == "$pid" ]]
}
# Retire only the exact configured loopback pair. Caller holds the launcher
# lock, has a matching recovery obligation and has retired the audio child.
# A transient duplicate/partial table is not absence or permission to act.
# Observe until a valid pair or two-sided absence, issue at most one unlink,
# then verify two-sided absence and an empty private-node table.
m17_private_link_retire(){
  private_link_retire_pair "$@"
}
