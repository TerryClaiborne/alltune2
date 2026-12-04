# Read-only direct-link observation and bounded, targeted unlink. Root helpers
# source this file; it does not change services or other AllStar links.
# `rpt nodes` alone cannot prove absence (Local Monitor is omitted).
private_link_state() {
  local ast="$1" main="$2" remote="$3" output
  if [[ ! "$main" =~ ^[0-9]+$ || ! "$remote" =~ ^[0-9]+$ || "$main" == "$remote" ]]; then
    printf 'unknown\n'; return 0
  fi
  if ! output=$(timeout 3 "$ast" -rx "rpt lstats $main" 2>/dev/null); then
    printf 'unknown\n'; return 0
  fi
  # Match the direct-table header and the first field exactly. A malformed
  # or unrecognized row cannot establish absence. Never parse a network list.
  awk -v remote="$remote" '
    /CONNECT[[:space:]]+STATE/ && ($1 == "NODE" || $1 == "CONNECT") {
      header++;
      # ASL3 prints a six-column rule directly below its full header, even
      # when there are no links. Require it before trusting an empty table.
      full = (NF == 8 && $1 == "NODE" && $2 == "PEER" && $3 == "RECONNECTS" && $4 == "DIRECTION" && $5 == "CONNECT" && $6 == "TIME" && $7 == "CONNECT" && $8 == "STATE");
      need_rule = full;
      next
    }
    !NF {next}
    !header {next}
    need_rule {
      need_rule=0;
      if (NF == 6 && $1 == "----" && $2 == "----" && $3 == "----------" && $4 == "---------" && $5 == "------------" && $6 == "-------------") next;
      bad=1;
    }
    ("x" $1) == ("x" remote) {present=1; next}
    $1 ~ /^[[:alnum:]_.:-]+$/ && $NF ~ /^(ESTABLISHED|CONNECTING|DISCONNECTING|DISCONNECTED)$/ {next}
    {bad=1}
    END {
      if (header != 1) print "unknown";
      else if (present) print "present";
      else if (bad || need_rule) print "unknown";
      else print "absent";
    }' <<< "$output"
}

private_link_disconnect_verified() {
  local ast="$1" main="$2" remote="$3" state
  local attempts="${4:-20}" interval="${5:-0.25}" budget="${6:-5}" i
  [[ "$attempts" =~ ^[1-9][0-9]*$ && "$interval" =~ ^0\.[0-9]+$ && "$budget" =~ ^[1-9][0-9]*$ ]] || return 1
  state=$(private_link_state "$ast" "$main" "$remote") || return 1
  case "$state" in
    absent) return 0;;
    present) ;;
    *) return 1;;
  esac
  timeout 3 "$ast" -rx "rpt cmd $main ilink 1 $remote" >/dev/null 2>&1 || return 1
  local deadline=$((SECONDS+budget))
  for ((i=0; i<attempts; i++)); do
    state=$(private_link_state "$ast" "$main" "$remote") || return 1
    [[ "$state" == absent ]] && return 0
    [[ "$state" == present ]] || return 1
    ((SECONDS < deadline)) || break
    sleep "$interval"
  done
  # Preserve the final verification after the last allowed sleep.
  [[ "$(private_link_state "$ast" "$main" "$remote")" == absent ]]
}
