# Read-only direct-link observation and bounded, targeted unlink. Root helpers
# source this file; it does not change services or other AllStar links.
# `rpt nodes` alone cannot prove absence (Local Monitor is omitted).
# Decode the ASL3 direct table, not the recursive network list. EchoLink
# may print an empty PEER column; its remaining five fields are unambiguous.
# An empty PEER never proves identity of the configured private link.
private_link_table_check(){
  local mode="$1" remote="${2-}" direction="${3-}"
  awk -v mode="$mode" -v p="$remote" -v d="$direction" '
    !NF {next}
    h==0 && NF==8 && $1=="NODE" && $2=="PEER" && $3=="RECONNECTS" && $4=="DIRECTION" && $5=="CONNECT" && $6=="TIME" && $7=="CONNECT" && $8=="STATE" {h=1; next}
    h==1 && r==0 && NF==6 && $1=="----" && $2=="----" && $3=="----------" && $4=="---------" && $5=="------------" && $6=="-------------" {r=1; next}
    h==1 && r==1 {
      if ($1 !~ /^[[:alnum:]_.:-]+$/ || (NF!=6 && (NF!=5 || $1!~/^[0-9]+$/))) {bad++; next}
      if ($(NF-3)!~/^[0-9]+$/ || $(NF-2)!~/^(IN|OUT)$/ || $(NF-1)!~/^[0-9]+:[0-9]+:[0-9]+:[0-9]+$/ || $NF!~/^(ESTABLISHED|CONNECTING|DISCONNECTING|DISCONNECTED)$/) {bad++; next}
      rows++
      if (("x" $1)==("x" p)) {
        n++
        if (NF!=6) {bad++; next}
        if ($2=="127.0.0.1" && $4==d && $6=="ESTABLISHED") good++
      } else if (mode=="established" && d=="IN") bad++
      next
    }
    {bad++}
    END {
      if (mode=="state") {if(h!=1 || r!=1 || bad || n>1) print "unknown"; else if(n==1) print "present"; else print "absent"; exit}
      if (mode=="idle") exit !(h==1 && r==1 && !bad && !rows)
      exit !(h==1 && r==1 && n==1 && good==1 && !bad)
    }'
}

private_link_state() {
  local ast="$1" main="$2" remote="$3" output
  if [[ ! "$main" =~ ^[0-9]+$ || ! "$remote" =~ ^[0-9]+$ || "$main" == "$remote" ]]; then
    printf 'unknown\n'; return 0
  fi
  if ! output=$(timeout 3 "$ast" -rx "rpt lstats $main" 2>/dev/null); then
    printf 'unknown\n'; return 0
  fi
  private_link_table_check state "$remote" <<< "$output"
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
    ((SECONDS < deadline)) || break
    sleep "$interval"
  done
  # Preserve the final verification after the last allowed sleep.
  [[ "$(private_link_state "$ast" "$main" "$remote")" == absent ]]
}

# Verify the configured direct loopback link, not a recursive node-list
# token. The table also works for established Local Monitor links.
private_link_established(){
  local ast="$1" node="$2" remote="$3" direction="$4" table
  [[ "$node" =~ ^[0-9]+$ && "$remote" =~ ^[0-9]+$ && "$node" != "$remote" ]] || return 1
  [[ "$direction" == OUT || "$direction" == IN ]] || return 1
  table=$(timeout 3 "$ast" -rx "rpt lstats $node" 2>/dev/null) || return 1
  private_link_table_check established "$remote" "$direction" <<< "$table"
}
private_node_idle_verified(){
  local ast="$1" node="$2" table
  [[ "$node" =~ ^[0-9]+$ ]] || return 1
  table=$(timeout 3 "$ast" -rx "rpt lstats $node" 2>/dev/null) || return 1
  private_link_table_check idle <<< "$table"
}

# Bounded, exact two-sided retirement. Never act on an ambiguous pair.
private_link_retire_pair(){
  local ast="$1" node="$2" private="$3" sent=false a b i
  local deadline=$((SECONDS+7))
  for ((i=0;i<35;i++)); do
    a=$(private_link_state "$ast" "$node" "$private") || return 1
    b=$(private_link_state "$ast" "$private" "$node") || return 1
    if [[ "$a" == absent && "$b" == absent ]] && private_node_idle_verified "$ast" "$private"; then
      return 0
    fi
    if [[ "$sent" == false && "$a" == present && "$b" == present ]] &&
       private_link_established "$ast" "$node" "$private" OUT &&
       private_link_established "$ast" "$private" "$node" IN; then
      timeout 3 "$ast" -rx "rpt cmd $node ilink 1 $private" >/dev/null 2>&1 || return 1
      sent=true
    fi
    ((SECONDS < deadline)) || break
    sleep 0.2
  done
  return 1
}
