# Shared BMTD/TGIFD/IPSC3D helper primitives. Sourced by root-owned helpers.
# The API transition lock serializes web actions; these observations do not
# reserve ports against independent system administrators or other services.
find_pid() {
  /usr/bin/python3 "$APP_DIR/bin/alltune2-dmr-process.py" find "$BIN_FILE" "$PID_FILE"
}

stop_proc() {
  /usr/bin/python3 "$APP_DIR/bin/alltune2-dmr-process.py" stop "$BIN_FILE" "$DMR_TERM_GRACE_MS" || return 1
  # Keep state until the caller has also verified its recovery obligations.
}

# The BMTD runtime copy is the configuration used by its running daemon.
# Other DMR daemons read their permanent configuration at startup.
dmr_control_rx_port() {
  local config="$1" port
  [[ -r "$config" ]] || return 1
  port=$(read_ini_value control rx_port "$config") || return 1
  if [[ -z "$port" ]]; then
    port=$(read_ini_value tlv rx_port "$config") || return 1
  fi
  port=${port:-31103}
  [[ "$port" =~ ^[0-9]{1,5}$ ]] || return 1
  ((10#$port >= 1 && 10#$port <= 65535)) || return 1
  printf '%d\n' "$((10#$port))"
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
  local active="$1" target="$2" pid="${3-}" staged
  staged=$(mktemp "$STATE_FILE.XXXXXXXX") || return 1
  if ! printf 'active=%s\ntarget=%s\npid=%s\n' "$active" "$target" "$pid" > "$staged" ||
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
}

# Used only by a failed startup. No stale marker authorizes unlinking a
# currently established link. Keep the marker on every uncertain outcome.
dmr_abort_startup() {
  stop_proc || return 1
  if native_audio_enabled; then
    dmr_recovery_permitted || return 1
  fi
  [[ "$(private_link_state /usr/sbin/asterisk "$(read_mynode)" "$(read_private_node)")" == absent ]] || return 1
  if native_audio_enabled; then
    dmr_restore_audio || return 1
  else
    systemctl stop mmdvm_bridge >/dev/null 2>&1 || return 1
  fi
  clear_state || return 1
}

# A pending marker must block even config writes made by start/tune wrappers.
dmr_start_allowed() {
  local pid
  pid=$(find_pid) || return 1
  [[ -n "$pid" || ! -e "$STATE_FILE" ]]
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
