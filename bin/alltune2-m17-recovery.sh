# Boot-scoped recovery obligation. Root-owned /run; never use a web-writable
# state file as authority to unlink another session. The runner holds the
# M17 launcher lock throughout handoff and cleanup.
M17_RECOVERY_FILE=/run/alltune2-m17-recovery.sha256
m17_recovery_exists(){ [[ -e "$M17_RECOVERY_FILE" || -L "$M17_RECOVERY_FILE" ]]; }
m17_recovery_digest(){ sha256sum -- "$1" | awk '{print $1}'; }
m17_recovery_begin(){
  local digest
  digest=$(m17_recovery_digest "$1") || return 1
  [[ "$digest" =~ ^[0-9a-f]{64}$ ]] || return 1
  (umask 077; set -o noclobber; printf '%s\n' "$digest" > "$M17_RECOVERY_FILE")
}
m17_recovery_matches(){
  local recorded current
  [[ -f "$M17_RECOVERY_FILE" && ! -L "$M17_RECOVERY_FILE" ]] || return 1
  read -r recorded < "$M17_RECOVERY_FILE" || return 1
  current=$(m17_recovery_digest "$1") || return 1
  [[ "$recorded" =~ ^[0-9a-f]{64}$ && "$recorded" == "$current" ]]
}
m17_recovery_finish(){
  m17_recovery_matches "$1" && rm -- "$M17_RECOVERY_FILE"
}
