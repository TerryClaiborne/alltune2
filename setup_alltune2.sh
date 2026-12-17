#!/usr/bin/env bash
# AllTune2 native setup and maintenance. Radio lifecycle remains in the
# existing application; this entry point only provisions its platform.
set -euo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
APP=/var/www/html/alltune2
HERE=$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")
fail(){ printf '[ERROR] %s\n' "$*" >&2; exit 1; }
root(){ [[ $EUID == 0 ]] || fail 'Run as root.'; }
installed(){ root; [[ $HERE == "$APP" && ! -L "$APP" && -d "$APP" ]] || fail "Run the installed script in $APP."; }
lock_maintenance(){
  local lock=/run/lock/alltune2-maintenance.lock identity mode dev inode owner links
  if [[ ! -e "$lock" && ! -L "$lock" ]]; then
    (set -o noclobber; : > "$lock") 2>/dev/null || :
  fi
  [[ -f "$lock" && ! -L "$lock" ]] || fail 'Unsafe maintenance lock.'
  identity=$(stat -c '%d:%i:%u:%h:%a' -- "$lock" 2>/dev/null) || fail 'Cannot inspect maintenance lock.'
  IFS=: read -r dev inode owner links mode <<< "$identity"
  [[ $owner == 0 && $links == 1 && $mode =~ ^[0-7]+$ ]] && (( (8#$mode & 8#22) == 0 )) || fail 'Unsafe maintenance lock.'
  exec 7<>"$lock"
  [[ ! -L "$lock" && -f /proc/self/fd/7 && $(stat -Lc '%d:%i:%u:%h:%a' /proc/self/fd/7) == "$identity" && $(stat -c '%d:%i:%u:%h:%a' -- "$lock") == "$identity" ]] || fail 'Maintenance lock changed.'
  flock -n 7 || fail 'Another AllTune2 installation or maintenance task is running. Try again when it finishes.'
}
help_text(){ cat <<'HELP'
AllTune2 setup — first install, repair, or setup after a Git pull:
  sudo /var/www/html/alltune2/setup_alltune2.sh

Traditional update:
  cd /var/www/html/alltune2
  sudo git pull origin main
  sudo ./setup_alltune2.sh

Optional protected Git update (do not run git pull first):
  sudo /var/www/html/alltune2/setup_alltune2.sh --update

Before running setup, disconnect active AllTune2 digital connections.
Setup uses your existing ASL3 private audio endpoint; it does not change
Asterisk configuration or restart Asterisk.

Common options:
  --help                       Show this help.
  --update                     Fetch and apply a protected Git update.
  --set-admin-password         Set or change your dashboard password.
  --disable-auth               Disable dashboard login.
  --update-hostfiles           Refresh reflector lists now.
  --enable-host-updates        Turn on automatic host-list refresh.
  --disable-host-updates       Turn off automatic refresh; retain the lists.
  --uninstall                  Uninstall AllTune2 with protected recovery.

Advanced diagnostics (not needed for normal install/update):
  --plan-native-asterisk        Check your existing ASL3 audio endpoint (read only).
  --plan-native-configs        Preview private network settings.
  --stage-native-configs DIR   Stage private settings without activating them.
  --check-native-payload       Verify the supplied native executables.

Optional custom host-list mirror: see the configuration guide.
For detailed setup errors, set INSTALLER_MODE=verbose.
HELP
}
case "${1:-}" in
  --help|-h) help_text; exit 0;;
  --check-native-payload)
    [[ $# == 1 ]] || fail 'Unexpected payload arguments.'
    exec /usr/bin/python3 -I -B "$HERE/install/native_setup.py" --check-payload;;
  --uninstall)
    installed; [[ $# == 1 ]] || fail 'Unexpected uninstall arguments.'
    exec /usr/bin/python3 -I -B "$APP/install/native_setup.py" --uninstall;;
  --plan-native-asterisk)
    installed; shift
    source "$APP/bin/alltune2-private-link.sh"
    private_audio_plan plan /etc/asterisk/rpt.conf "$@"; exit;;
  --stage-native-configs)
    installed; shift; [[ $# == 1 ]] || fail 'Specify a new private staging directory.'
    exec /usr/bin/python3 -I -B "$APP/bin/alltune2-backend-config-migrate.py" --stage-known-configs "$APP" "$1";;
  --plan-native-configs)
    installed; shift; [[ $# -le 1 ]] || fail 'Unexpected configuration plan arguments.'
    exec /usr/bin/python3 -I -B "$APP/bin/alltune2-backend-config-migrate.py" --batch-plan "$APP" "$@";;
  --set-admin-password|--auth|--disable-auth)
    installed; action=$1; shift; [[ $# == 0 ]] || fail 'Unexpected login arguments.'
    [[ -f "$APP/config.ini" && ! -L "$APP/config.ini" ]] || fail 'Run normal setup before changing login.'
    lock_maintenance
    if [[ $action == --disable-auth ]]; then
      php "$APP/tools/alltune2_set_admin_password.php" disable || fail 'Unable to disable login.'
      echo 'Web login disabled; existing password hash retained.'; exit 0
    fi
    IFS= read -rsp 'New admin password: ' pass1 || fail 'Password input cancelled.'; echo
    IFS= read -rsp 'Confirm admin password: ' pass2 || fail 'Password input cancelled.'; echo
    [[ -n "$pass1" && "$pass1" == "$pass2" ]] || fail 'Passwords empty or did not match; no changes made.'
    printf '%s' "$pass1" | php "$APP/tools/alltune2_set_admin_password.php" set || fail 'Password not changed.'
    unset pass1 pass2; echo 'Web login enabled.'; exit 0;;
  --update-hostfiles|--refresh-hosts)
    installed; shift
    if [[ $# == 0 ]]; then exec /usr/bin/python3 -B "$APP/bin/alltune2-host-lists.py" --force
    elif [[ $# == 2 && $1 == --mirror ]]; then exec /usr/bin/python3 -B "$APP/bin/alltune2-host-lists.py" --force --mirror "$2"
    else fail 'Usage: --update-hostfiles [--mirror HTTPS_BASE]'; fi;;
  --enable-host-updates|--disable-host-updates)
    installed; action=$1; shift
    lock_maintenance
    /usr/bin/python3 -B - "$APP" "$action" "$@" <<'PYHOSTS'
import sys,subprocess,importlib.util,json
from pathlib import Path
app=Path(sys.argv[1]);action=sys.argv[2];args=sys.argv[3:]
sys.path.insert(0,str(app/'bin'))
spec=importlib.util.spec_from_file_location('host_refresh',app/'bin/alltune2-host-lists.py');mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
try:
    if action=='--disable-host-updates':
        if args:raise mod.Invalid('Unexpected arguments')
        mod.schedule_daily(app,disable=True);print('Daily refresh disabled; cached data retained.');raise SystemExit(0)
    if len(args)>1:raise mod.Invalid('Specify at most one authorized HTTPS base.')
    base=mod.mirror_base(args[0]) if args else mod.configured_mirror(app=app)
    if subprocess.run(['/usr/bin/systemctl','is-active','--quiet','cron.service']).returncode:raise mod.Invalid('Cron must be active.')
    result=mod.refresh_application(app,mirror=base);mod.schedule_daily(app,mirror=base)
    print('Daily host updates enabled.');print(json.dumps(result,indent=2,sort_keys=True))
    raise SystemExit(int(any(x['status'] in ('unavailable','retained','commit-unverified') for x in result.values())))
except (mod.Invalid,OSError) as exc:
    raise SystemExit('Host schedule unavailable: '+(str(exc) if type(exc) is mod.Invalid else type(exc).__name__)) from None
PYHOSTS
    exit;;
  ''|--update|--retire-legacy|--host-mirror) ;;
  *) fail 'Unknown option; run --help.';;
esac
# A historical installation can run the selected release's installer from a
# root-protected Git checkout without first overwriting the installed code.
code_root=$APP
recovery_args=()
if [[ ${1:-} == --update && $HERE != "$APP" ]]; then
  root
  [[ $HERE == /var/backups/alltune2/* && -d $HERE/.git && ! -L $HERE/.git ]] || fail 'Use a protected Git checkout under /var/backups/alltune2.'
  directory=$HERE
  while [[ $directory == /var/backups/alltune2 || $directory == /var/backups/alltune2/* ]]; do
    [[ -d $directory && ! -L $directory ]] || fail 'Unsafe protected update checkout.'
    identity=$(stat -c '%u:%a' -- "$directory") || fail 'Cannot inspect protected update checkout.'
    IFS=: read -r owner mode <<< "$identity"
    [[ $owner == 0 && $mode =~ ^[0-7]+$ ]] && (( (8#$mode & 8#22) == 0 )) || fail 'Unsafe protected update checkout.'
    directory=$(dirname -- "$directory")
  done
  code_root=$HERE
  recovery_args=(--update)
else
  installed
fi
[[ $(. /etc/os-release; printf '%s:%s' "${ID:-}" "${VERSION_ID:-}") == debian:13 ]] || fail 'Debian 13 / ASL3 is required.'
[[ -x /usr/sbin/asterisk ]] || fail 'ASL3 Asterisk is required.'
# Validate options before the package manager. No background work or RF actions.
args=("$@")
while [[ $# -gt 0 ]]; do
  case "$1" in
    --update|--retire-legacy) shift;;
    --host-mirror) [[ $# -ge 2 && $2 == https://* ]] || fail 'Specify an authorized HTTPS base.'; shift 2;;
    *) fail 'Unexpected installation option.';;
  esac
done
lock_maintenance
ALLTUNE2_SETUP_LOCK_FD=7 /usr/bin/python3 -I -B "$code_root/install/native_setup.py" --check-recovery "${recovery_args[@]}"
printf '\nPlease wait while AllTune2 installs. This may take some time.\n\n'
packages=(apache2 php libapache2-mod-php php-cli sudo git ca-certificates python3 cron logrotate iproute2 procps util-linux openssl libstdc++6 libcodec2-1.2 zlib1g libzstd1)
missing=()
for p in "${packages[@]}"; do
  if ! dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -qx 'install ok installed'; then missing+=("$p"); fi
done
if (( ${#missing[@]} )); then
  [[ ${ALLTUNE2_SKIP_APT:-0} != 1 ]] || fail 'Missing runtime packages; ALLTUNE2_SKIP_APT is set.'
  ALLTUNE2_SETUP_LOCK_FD=7 /usr/bin/python3 -I -B "$code_root/install/native_setup.py" --preflight-packages "${args[@]}"
  [[ ! -L /var/log/alltune2-setup ]] || fail 'Unsafe installer log directory.'
  install -d -o root -g root -m 0700 /var/log/alltune2-setup
  log=$(mktemp /var/log/alltune2-setup/packages.XXXXXXXX.log)
  if [[ ${INSTALLER_MODE:-quiet} == verbose ]]; then
    DEBIAN_FRONTEND=noninteractive apt-get update 7>&-
    DEBIAN_FRONTEND=noninteractive apt-get install -y "${missing[@]}" 7>&-
  else
    if ! (export DEBIAN_FRONTEND=noninteractive; apt-get update && apt-get install -y "${missing[@]}") 7>&- >"$log" 2>&1; then
      # A single actionable failure line; keep full apt transcript root-only.
      reason=$(grep -E '^(E:|Err:|dpkg: error:|error:|Failed to|Could not)' "$log" | tail -n 1 | cut -c1-220 || true)
      [[ -n "$reason" ]] || reason='package manager reported an error'
      fail "Dependency installation failed: $reason. Protected log: $log"
    fi
  fi
fi
export ALLTUNE2_SETUP_LOCK_FD=7
exec /usr/bin/python3 -I -B "$code_root/install/native_setup.py" "${args[@]}"
