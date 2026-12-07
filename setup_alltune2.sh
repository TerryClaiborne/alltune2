#!/usr/bin/env bash
set -euo pipefail
umask 077

APP_NAME="AllTune2"
APP_DIR="/var/www/html/alltune2"
SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]:-$0}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]:-$0}")"
PUBLIC_DIR="$APP_DIR/public"
ASSETS_DIR="$PUBLIC_DIR/assets"
CSS_DIR="$ASSETS_DIR/css"
JS_DIR="$ASSETS_DIR/js"
API_DIR="$APP_DIR/api"
APP_CODE_DIR="$APP_DIR/app"
BIN_DIR="$APP_DIR/bin"
DATA_DIR="$APP_DIR/data"
DOCS_DIR="$APP_DIR/docs"
LOGS_DIR="$APP_DIR/logs"
RUN_DIR="$APP_DIR/run"
STATUS_CACHE_DIR="$RUN_DIR/status-cache"
STATUS_CACHE_HELPER="$APP_CODE_DIR/Support/StatusHelperCache.php"
STATUS_CACHE_REFRESH="$BIN_DIR/alltune2-status-cache-refresh.php"
STATUS_CACHE_LAUNCH="$STATUS_CACHE_DIR/refresh.launch"
STATUS_CACHE_LOCK="$STATUS_CACHE_DIR/refresh.lock"
BACKEND_CONFIG_MIGRATOR="$BIN_DIR/alltune2-backend-config-migrate.py"
BMTD_DIR="$APP_DIR/bmtd"
BMTD_CONFIG_DIR="$BMTD_DIR/config"
BMTD_DOCS_DIR="$BMTD_DIR/docs"
TGIF_DIR="$APP_DIR/tgif"
TGIF_CONFIG_DIR="$TGIF_DIR/config"
TGIF_DOCS_DIR="$TGIF_DIR/docs"
M17_DIR="$APP_DIR/m17d"
M17_CONFIG_DIR="$M17_DIR/config"
M17_DOCS_DIR="$M17_DIR/docs"
IPSC3_DIR="$APP_DIR/ipsc3"
IPSC3_CONFIG_DIR="$IPSC3_DIR/config"
IPSC3_DOCS_DIR="$IPSC3_DIR/docs"
TOOLS_DIR="$APP_DIR/tools"

CONFIG_FILE="$APP_DIR/config.ini"
CONFIG_EXAMPLE_FILE="$APP_DIR/config.ini.example"
FAVORITES_FILE="$DATA_DIR/favorites.txt"
VERSION_FILE="$APP_DIR/VERSION"

BMTD_HELPER="$BMTD_DIR/alltune2-bmtd-helper.sh"
BMTD_CONFIG_FILE="$BMTD_CONFIG_DIR/bmtd.ini"
BMTD_CONFIG_CREATED_THIS_RUN=0
BMTD_CONFIG_EXAMPLE="$BMTD_CONFIG_DIR/bmtd.ini.example"
BMTD_BINARY_ARM="$BMTD_DIR/bin/bmtd"
BMTD_BINARY_AMD="$BMTD_DIR/bin/bmtdamd"
BMTD_BINARY="${BMTD_BINARY:-$BMTD_BINARY_ARM}"
BMTD_LOG_FILE="$LOGS_DIR/bmtd.log"
BMTD_CONFIG_HAS_PLACEHOLDERS=0

TGIF_HELPER="$TGIF_DIR/alltune2-tgifd-helper.sh"
TGIF_CONFIG_FILE="$TGIF_CONFIG_DIR/tgifd.ini"
TGIF_CONFIG_CREATED_THIS_RUN=0
TGIF_CONFIG_EXAMPLE="$TGIF_CONFIG_DIR/tgifd.ini.example"
TGIF_BINARY_ARM="$TGIF_DIR/bin/tgifd"
TGIF_BINARY_AMD="$TGIF_DIR/bin/tgifdamd"
TGIF_BINARY="${TGIF_BINARY:-$TGIF_BINARY_ARM}"
TGIF_COPYRIGHT_NOTICE="$TGIF_DOCS_DIR/TGIFD-COPYRIGHT-NOTICE.md"
TGIF_LOG_FILE="$LOGS_DIR/tgifd.log"
TGIFD_CONFIG_HAS_PLACEHOLDERS=0

M17_HELPER="$M17_DIR/alltune2-m17d-helper.sh"
M17_RUNNER="$M17_DIR/alltune2-m17d-runner.sh"
M17_CONFIG_FILE="$M17_CONFIG_DIR/m17d.ini"
M17_CONFIG_CREATED_THIS_RUN=0
M17_CONFIG_EXAMPLE="$M17_CONFIG_DIR/m17d.ini.example"
M17_BINARY_ARM="$M17_DIR/bin/m17d-arm64"
# Keep the accepted historical AMD64 filename; do not rename it during this release.
M17_BINARY_AMD="$M17_DIR/bin/m17amd64"
M17_BINARY="${M17_BINARY:-$M17_BINARY_ARM}"
M17_COPYRIGHT_NOTICE="$M17_DOCS_DIR/M17D-COPYRIGHT-NOTICE.md"
M17_LOG_FILE="$LOGS_DIR/m17d.log"
M17_CONFIG_HAS_PLACEHOLDERS=0

IPSC3_HELPER="$IPSC3_DIR/alltune2-ipsc3d-helper.sh"
IPSC3_CONFIG_FILE="$IPSC3_CONFIG_DIR/ipsc3d.ini"
IPSC3_CONFIG_CREATED_THIS_RUN=0
IPSC3_CONFIG_EXAMPLE="$IPSC3_CONFIG_DIR/ipsc3d.ini.example"
IPSC3_BINARY_ARM="$IPSC3_DIR/bin/ipsc3d-arm64"
IPSC3_BINARY_AMD="$IPSC3_DIR/bin/ipsc3d-amd64"
IPSC3_BINARY="${IPSC3_BINARY:-$IPSC3_BINARY_ARM}"
IPSC3_COPYRIGHT_NOTICE="$IPSC3_DOCS_DIR/IPSC3D-COPYRIGHT-NOTICE.md"
IPSC3_LOG_FILE="$LOGS_DIR/ipsc3d.log"
IPSC3_CONFIG_HAS_PLACEHOLDERS=0

SETUP_COMPLETED=0
SKIP_APT="${ALLTUNE2_SKIP_APT:-0}"
BACKUP_ROOT="${ALLTUNE2_BACKUP_ROOT:-/var/backups/alltune2}"

WEB_USER="www-data"
WEB_GROUP="www-data"
INSTALLER_MODE="${INSTALLER_MODE:-quiet}"
QUIET_COMMAND_LOG=""
INSTALLER_LOG_DIR="/var/log/alltune2-setup"
INTEGRATION_SNAPSHOT=""
INTEGRATION_PATHS=()
INTEGRATION_ACTIVE=0
APACHE_CONFIG_ROOT="/etc/apache2"
AUTH_ACTION="normal"

case "${1:-}" in
    --set-admin-password|--auth)
        AUTH_ACTION="set-password"
        shift
        ;;
    --disable-auth)
        AUTH_ACTION="disable-auth"
        shift
        ;;
    --help|-h)
        echo "Usage:"
        echo "  sudo /var/www/html/alltune2/setup_alltune2.sh"
        echo "  sudo /var/www/html/alltune2/setup_alltune2.sh --set-admin-password"
        echo "  sudo /var/www/html/alltune2/setup_alltune2.sh --disable-auth"
        echo
        echo "Normal setup/update preserves existing config.ini and auth settings."
        echo "Normal setup/update preserves existing user/system settings when they are already present."
        echo "Set ALLTUNE2_SKIP_APT=1 to skip automatic apt package installation."
        echo "--set-admin-password changes only the AllTune2 web login password."
        echo "--disable-auth sets ALLTUNE2_AUTH_ENABLED=0 and keeps the saved hash."
        exit 0
        ;;
    "")
        ;;
    *)
        echo "[ERROR] Unknown option: ${1}" >&2
        echo "Run: sudo /var/www/html/alltune2/setup_alltune2.sh --help" >&2
        exit 1
        ;;
esac

ASTERISK_BIN="/usr/sbin/asterisk"
DVSWITCH_SH="/opt/MMDVM_Bridge/dvswitch.sh"
DVSWITCH_INI="/opt/MMDVM_Bridge/DVSwitch.ini"
MMDVM_BRIDGE_INI="/opt/MMDVM_Bridge/MMDVM_Bridge.ini"
ANALOG_BRIDGE_INI="/opt/Analog_Bridge/Analog_Bridge.ini"

ASTERISK_SUDOERS_FILE="/etc/sudoers.d/alltune2-asterisk"
BMTD_HELPER_SUDOERS_FILE="/etc/sudoers.d/alltune2-bmtd"
TGIF_HELPER_SUDOERS_FILE="/etc/sudoers.d/alltune2-tgifd"
M17_HELPER_SUDOERS_FILE="/etc/sudoers.d/alltune2-m17d"
IPSC3_HELPER_SUDOERS_FILE="/etc/sudoers.d/alltune2-ipsc3d"
MMDVM_BRIDGE_SUDOERS_FILE="/etc/sudoers.d/alltune2-mmdvm-bridge"
ASTERISK_SERVICE_SUDOERS_FILE="/etc/sudoers.d/alltune2-asterisk-service"
YSFGATEWAY_SUDOERS_FILE="/etc/sudoers.d/alltune2-ysfgateway"

BMTD_LOGROTATE_FILE="/etc/logrotate.d/alltune2-bmtd"
TGIF_LOGROTATE_FILE="/etc/logrotate.d/alltune2-tgifd"
M17_LOGROTATE_FILE="/etc/logrotate.d/alltune2-m17d"
IPSC3_LOGROTATE_FILE="/etc/logrotate.d/alltune2-ipsc3d"
APACHE_SECURITY_CONF_NAME="alltune2-security"
APACHE_SECURITY_CONF_FILE="/etc/apache2/conf-available/${APACHE_SECURITY_CONF_NAME}.conf"

EXPECTED_ASTERISK_SUDOERS_RULE="${WEB_USER} ALL=(root) NOPASSWD: ${ASTERISK_BIN}"
EXPECTED_BMTD_HELPER_SUDOERS_RULE="${WEB_USER} ALL=(root) NOPASSWD: ${BMTD_HELPER} *"
SYSTEMCTL_BIN="/usr/bin/systemctl"
EXPECTED_TGIF_HELPER_SUDOERS_RULE="${WEB_USER} ALL=(root) NOPASSWD: ${TGIF_HELPER} *"
EXPECTED_M17_HELPER_SUDOERS_RULE="${WEB_USER} ALL=(root) NOPASSWD: ${M17_HELPER} *"
EXPECTED_IPSC3_HELPER_SUDOERS_RULE="${WEB_USER} ALL=(root) NOPASSWD: ${IPSC3_HELPER} *"
EXPECTED_MMDVM_BRIDGE_SUDOERS_RULE="${WEB_USER} ALL=(root) NOPASSWD: ${SYSTEMCTL_BIN} start mmdvm_bridge.service"
EXPECTED_ASTERISK_SERVICE_SUDOERS_RULE="${WEB_USER} ALL=(root) NOPASSWD: ${SYSTEMCTL_BIN} restart asterisk.service"
EXPECTED_YSFGATEWAY_SUDOERS_RULE="${WEB_USER} ALL=(root) NOPASSWD: ${SYSTEMCTL_BIN} start ysfgateway.service, ${SYSTEMCTL_BIN} stop ysfgateway.service"

validate_installer_mode() {
    case "$INSTALLER_MODE" in
        quiet|verbose) ;;
        *)
            fail "INSTALLER_MODE must be 'quiet' or 'verbose'."
            ;;
    esac
}

log() {
    if [[ "$INSTALLER_MODE" == "verbose" ]]; then
        echo "[INFO] $*"
    fi
}

quiet_detail() {
    if [[ "$INSTALLER_MODE" == "verbose" ]]; then
        echo "[INFO] $*"
    else
        printf '[INFO] %s\n' "$*" >> "$QUIET_COMMAND_LOG"
    fi
}

init_quiet_command_log() {
    if [[ "$INSTALLER_MODE" != "verbose" ]]; then
        [[ ! -L "$INSTALLER_LOG_DIR" ]] || fail "Installer log directory must not be a symlink."
        install -d -o root -g root -m 0700 "$INSTALLER_LOG_DIR"
        chmod 00700 "$INSTALLER_LOG_DIR"
        QUIET_COMMAND_LOG="$(mktemp "$INSTALLER_LOG_DIR/setup.XXXXXXXX.log")" || fail "Cannot create private installer log."
    fi
}

step() {
    echo "[STEP] $*"
}

warn() {
    echo "[WARN] $*" >&2
}

fail() {
    echo "[ERROR] $*" >&2
    exit 1
}

run_quiet_command() {
    local label="$1"
    shift

    if [[ "$INSTALLER_MODE" == "verbose" ]]; then
        "$@"
        return
    fi

    {
        echo
        echo "===== ${label} ====="
        printf 'Command:'
        printf ' %q' "$@"
        echo
    } >> "$QUIET_COMMAND_LOG"

    if ! "$@" >> "$QUIET_COMMAND_LOG" 2>&1; then
        warn "${label} failed. Last command output:"
        tail -n 80 "$QUIET_COMMAND_LOG" >&2 || true
        return 1
    fi
}

on_error() {
    local exit_code="$?"
    local line_no="${1:-unknown}"

    trap - ERR

    if [[ "${SETUP_COMPLETED:-0}" == "1" ]]; then
        exit "$exit_code"
    fi

    echo >&2
    echo "[ERROR] AllTune2 setup failed near line ${line_no}." >&2
    echo "[INFO] Review the error before rerunning setup repeatedly." >&2

    exit "$exit_code"
}

trap 'on_error $LINENO' ERR

# Protect system integration, not the application checkout or the operating system.
# The operator must still have the complete pre-update backup and disconnect users.
integration_snapshot_begin() {
    local path site resolved i=0
    local -a paths=(
        "$ASTERISK_SUDOERS_FILE" "$BMTD_HELPER_SUDOERS_FILE" "$TGIF_HELPER_SUDOERS_FILE"
        "$M17_HELPER_SUDOERS_FILE" "$IPSC3_HELPER_SUDOERS_FILE" "$MMDVM_BRIDGE_SUDOERS_FILE"
        "$ASTERISK_SERVICE_SUDOERS_FILE" "$YSFGATEWAY_SUDOERS_FILE"
        "$BMTD_LOGROTATE_FILE" "$TGIF_LOGROTATE_FILE" "$M17_LOGROTATE_FILE" "$IPSC3_LOGROTATE_FILE"
        "$TGIF_CONFIG_FILE" "$APACHE_SECURITY_CONF_FILE"
        "$APACHE_CONFIG_ROOT/conf-available/alltune2-polling.conf"
        "$APACHE_CONFIG_ROOT/conf-enabled/alltune2-security.conf"
        "$APACHE_CONFIG_ROOT/conf-enabled/alltune2-polling.conf"
    )
    # Use the same resolved target set as the site editor; never follow a site
    # symlink into an unrelated directory. Refuse unusual managed file types.
    for site in "$APACHE_CONFIG_ROOT/sites-available/000-default.conf" \
                "$APACHE_CONFIG_ROOT/sites-available/default-ssl.conf" \
                "$APACHE_CONFIG_ROOT"/sites-enabled/*.conf; do
        [[ -e "$site" || -L "$site" ]] || continue
        resolved="$(readlink -f -- "$site")" || fail "Cannot resolve Apache site: $site"
        case "$resolved" in
            "$APACHE_CONFIG_ROOT"/sites-available/*|"$APACHE_CONFIG_ROOT"/sites-enabled/*) ;;
            *) fail "Apache site target outside managed site directories: $site" ;;
        esac
        [[ -f "$resolved" && ! -L "$resolved" ]] || fail "Apache site target is not a regular file: $site"
        paths+=("$resolved")
    done
    for path in "${paths[@]}"; do
        if [[ -L "$path" ]]; then
            case "$path" in
                "$APACHE_CONFIG_ROOT"/conf-enabled/alltune2-security.conf|"$APACHE_CONFIG_ROOT"/conf-enabled/alltune2-polling.conf) ;;
                *) fail "Refusing symbolic link in managed integration file: $path" ;;
            esac
        elif [[ -e "$path" && ! -f "$path" ]]; then
            fail "Managed integration path is not a regular file: $path"
        fi
        [[ "$path" != *$'\n'* && "$path" != *$'\t'* ]] || fail "Invalid integration path."
    done
    [[ ! -L "$BACKUP_ROOT" ]] || fail "Backup root must not be a symbolic link."
    install -d -o root -g root -m 0700 "$BACKUP_ROOT"
    chmod 00700 "$BACKUP_ROOT"
    INTEGRATION_SNAPSHOT="$(mktemp -d "$BACKUP_ROOT/SETUP-INTEGRATION-XXXXXXXX")"
    chmod 00700 "$INTEGRATION_SNAPSHOT"
    INTEGRATION_PATHS=()
    local -A seen=()
    for path in "${paths[@]}"; do
        [[ ! ${seen[$path]+present} ]] || continue
        seen[$path]=1
        INTEGRATION_PATHS+=("$path")
        if [[ -e "$path" || -L "$path" ]]; then
            cp -a -- "$path" "$INTEGRATION_SNAPSHOT/$i"
            printf '%s\t%s\t%s\n' "$i" present "$path" >> "$INTEGRATION_SNAPSHOT/paths.tsv"
        else
            printf '%s\t%s\t%s\n' "$i" absent "$path" >> "$INTEGRATION_SNAPSHOT/paths.tsv"
        fi
        i=$((i + 1))
    done
    INTEGRATION_ACTIVE=1
}

integration_snapshot_restore() {
    local i=0 path failed=0
    for path in "${INTEGRATION_PATHS[@]}"; do
        if ! rm -f -- "$path"; then
            failed=1
        elif [[ -e "$INTEGRATION_SNAPSHOT/$i" || -L "$INTEGRATION_SNAPSHOT/$i" ]]; then
            cp -a -- "$INTEGRATION_SNAPSHOT/$i" "$path" || failed=1
        fi
        i=$((i + 1))
    done
    if ! apache2ctl configtest; then
        failed=1
    elif systemctl is-active --quiet apache2; then
        systemctl reload apache2 || failed=1
    fi
    visudo -c >/dev/null || failed=1
    logrotate -d /etc/logrotate.conf >/dev/null 2>&1 || failed=1
    return "$failed"
}

integration_exit() {
    local rc="$1"
    trap - EXIT ERR
    if [[ "$INTEGRATION_ACTIVE" == 1 ]]; then
        # Any exit before commit is a failed transaction, even explicit exit 0.
        [[ "$rc" != 0 ]] || rc=1
        if integration_snapshot_restore; then
            warn "Previous integration files restored and checked. Backup: $INTEGRATION_SNAPSHOT"
        else
            warn "Integration rollback could not be fully verified. Manual review required. Backup: $INTEGRATION_SNAPSHOT"
        fi
    fi
    exit "$rc"
}

integration_snapshot_commit() {
    [[ "$INTEGRATION_ACTIVE" == 1 && "$INTEGRATION_SNAPSHOT" == "$BACKUP_ROOT"/SETUP-INTEGRATION-* && -d "$INTEGRATION_SNAPSHOT" && ! -L "$INTEGRATION_SNAPSHOT" ]] || fail "Invalid integration snapshot at commit."
    INTEGRATION_ACTIVE=0
    # Successful setup does not need another retained intermediate backup.
    rm -rf -- "$INTEGRATION_SNAPSHOT" || warn "Could not remove completed integration snapshot: $INTEGRATION_SNAPSHOT"
}

check_system_integration_baseline() {
    run_quiet_command "Existing Apache configuration" apache2ctl configtest || fail "Existing Apache configuration is invalid; repair it before setup."
    run_quiet_command "Existing sudoers configuration" visudo -c || fail "Existing sudoers configuration is invalid; repair it before setup."
    run_quiet_command "Existing logrotate configuration" logrotate -d /etc/logrotate.conf || fail "Existing logrotate configuration is invalid; repair it before setup."
}

validate_system_integration() {
    run_quiet_command "Apache configuration validation" apache2ctl configtest || fail "Generated Apache configuration is invalid."
    run_quiet_command "Sudoers configuration validation" visudo -c || fail "Generated sudoers configuration is invalid."
    run_quiet_command "Logrotate configuration validation" logrotate -d /etc/logrotate.conf || fail "Generated logrotate configuration is invalid."
    if systemctl is-active --quiet apache2; then
        run_quiet_command "Apache reload" systemctl reload apache2 || fail "Apache reload failed."
    else
        fail "Apache is not active; setup cannot verify the web service."
    fi
}

require_root() {
    if [[ "${EUID}" -ne 0 ]]; then
        fail "Run this script as root."
    fi
}

require_app_dir() {
    if [[ ! -d "$APP_DIR" ]]; then
        fail "Application directory not found: $APP_DIR"
    fi
}

require_debian_13() {
    [[ -r /etc/os-release ]] || fail "Cannot identify this operating system. AllTune2 requires Debian 13."

    local os_id version_id
    os_id="$(. /etc/os-release; printf '%s' "${ID:-}")"
    version_id="$(. /etc/os-release; printf '%s' "${VERSION_ID:-}")"

    if [[ "$os_id" != "debian" || "$version_id" != "13" ]]; then
        fail "AllTune2 requires Debian 13. The bundled BMTD/TGIFD binaries will not run on Debian 12 (Bookworm). Upgrade to Debian 13, then run setup_alltune2.sh again."
    fi
}

ensure_auth_config_defaults() {
    php "$TOOLS_DIR/alltune2_set_admin_password.php" defaults || fail "Unable to verify authentication settings."
}

run_auth_password_setup() {
    echo
    echo "AllTune2 Web Login Password Setup"
    echo "================================="
    echo
    echo "This changes only the AllTune2 web login password."
    echo "The password hash is created automatically."
    echo "The plain password is not stored."
    echo

    local pass1=""
    local pass2=""

    IFS= read -rsp "New admin password: " pass1 || fail "Password input cancelled."
    echo

    if [[ -z "$pass1" ]]; then
        echo
        echo "[ERROR] No password was entered."
        echo "No changes were made."
        echo
        echo "Next steps:"
        echo "- To try again, run: sudo /var/www/html/alltune2/setup_alltune2.sh --set-admin-password"
        echo "- To turn login off, run: sudo /var/www/html/alltune2/setup_alltune2.sh --disable-auth"
        echo "- To leave things as they are, do nothing."
        exit 1
    fi

    IFS= read -rsp "Confirm admin password: " pass2 || fail "Password confirmation cancelled."
    echo

    if [[ "$pass1" != "$pass2" ]]; then
        echo
        echo "[ERROR] Passwords did not match."
        echo "No changes were made."
        echo
        echo "Next steps:"
        echo "- Run sudo /var/www/html/alltune2/setup_alltune2.sh --set-admin-password and try again."
        echo "- Your old saved password/hash was not changed."
        exit 1
    fi

    # Validate and publish the enabled flag and hash in one atomic replacement.
    # No password is passed as a process argument or logged.
    printf '%s' "$pass1" | php "$TOOLS_DIR/alltune2_set_admin_password.php" set || fail "Password was not changed (maximum 72 bytes)."
    unset pass1 pass2

    echo
    echo "[OK] Web login enabled."
    echo "[OK] Password hash saved to config.ini."
    echo
    echo "Next steps:"
    echo "1. Open /alltune2/public/ in your browser."
    echo "2. Click Login."
    echo "3. Enter the password you just set."
    echo
    echo "Notes:"
    echo "- The plain password was not stored."
    echo "- Running sudo /var/www/html/alltune2/setup_alltune2.sh normally will not change this password."
    echo "- To disable login later, run: sudo /var/www/html/alltune2/setup_alltune2.sh --disable-auth"
}

run_auth_disable() {
    echo
    echo "AllTune2 Web Login Disable"
    echo "=========================="
    echo
    echo "This changes only ALLTUNE2_AUTH_ENABLED."
    echo "The existing password hash will be kept."
    echo

    php "$TOOLS_DIR/alltune2_set_admin_password.php" disable || fail "Unable to disable web login."

    echo "[OK] Web login disabled."
    echo "[OK] Existing password hash was kept."
    echo
    echo "Next steps:"
    echo "1. Open /alltune2/public/ in your browser."
    echo "2. AllTune2 should show No Login/Normal mode and work normally."
    echo
    echo "To re-enable login later:"
    echo "- Set ALLTUNE2_AUTH_ENABLED=1 in config.ini to reuse the saved password, or"
    echo "- Run sudo /var/www/html/alltune2/setup_alltune2.sh --set-admin-password to set a new password."
}

install_minimum_packages_if_possible() {
    log "Ensuring minimum runtime packages are installed when apt is available..."

    if [[ "$SKIP_APT" == "1" ]]; then
        quiet_detail "ALLTUNE2_SKIP_APT=1 set. Skipping automatic package installation; required tools will be checked next."
        return
    fi

    if ! command -v apt-get >/dev/null 2>&1; then
        quiet_detail "apt-get not found. Skipping automatic package installation; required tools will be checked next."
        return
    fi

    local packages=(
        apache2
        php
        libapache2-mod-php
        php-cli
        sudo
        git
        ca-certificates
        python3
        cron
        logrotate
        iproute2
        util-linux
        openssl
        libstdc++6
        libcodec2-1.2
        zlib1g
        libzstd1
    )

    local package
    for package in "${packages[@]}"; do
        if ! dpkg-query -W -f='${Status}' "$package" 2>/dev/null | grep -qx 'install ok installed'; then
            export DEBIAN_FRONTEND=noninteractive
            run_quiet_command "apt package index update" apt-get update
            run_quiet_command "apt package installation" apt-get install -y "${packages[@]}"
            return
        fi
    done
}


check_auth_runtime_tools() {
    log "Checking runtime tools for auth-only action..."
    command -v php >/dev/null 2>&1 || fail "php is not installed or not in PATH."
    command -v sudo >/dev/null 2>&1 || fail "sudo is not installed or not in PATH."
    command -v python3 >/dev/null 2>&1 || fail "python3 is not installed or not in PATH."
}

check_runtime_tools() {
    log "Checking runtime tools..."
    command -v php >/dev/null 2>&1 || fail "php is not installed or not in PATH."
    command -v sudo >/dev/null 2>&1 || fail "sudo is not installed or not in PATH."
    command -v visudo >/dev/null 2>&1 || fail "visudo is not installed or not in PATH."
    command -v python3 >/dev/null 2>&1 || fail "python3 is not installed or not in PATH."
    command -v apache2ctl >/dev/null 2>&1 || fail "apache2ctl is not installed or not in PATH."
    command -v a2enconf >/dev/null 2>&1 || fail "a2enconf is not installed or not in PATH."
    command -v logrotate >/dev/null 2>&1 || fail "logrotate is not installed or not in PATH."
    local tool
    for tool in ss timeout flock ldd sha256sum; do
        command -v "$tool" >/dev/null 2>&1 || fail "Required runtime tool missing: $tool"
    done
}

check_web_user() {
    if id "$WEB_USER" >/dev/null 2>&1; then
        log "Web user exists: $WEB_USER"
    else
        fail "Web user does not exist: $WEB_USER"
    fi
}

detect_system_arch() {
    dpkg --print-architecture 2>/dev/null || uname -m 2>/dev/null || true
}

select_backend_binaries_for_arch() {
    local arch
    arch="$(detect_system_arch)"

    case "$arch" in
        arm64|aarch64)
            BMTD_BINARY="$BMTD_BINARY_ARM"
            TGIF_BINARY="$TGIF_BINARY_ARM"
            M17_BINARY="$M17_BINARY_ARM"
            IPSC3_BINARY="$IPSC3_BINARY_ARM"
            ;;
        amd64|x86_64)
            BMTD_BINARY="$BMTD_BINARY_AMD"
            TGIF_BINARY="$TGIF_BINARY_AMD"
            M17_BINARY="$M17_BINARY_AMD"
            IPSC3_BINARY="$IPSC3_BINARY_AMD"
            ;;
        *)
            fail "Unsupported architecture for AllTune2 native backends: ${arch:-unknown}. Supported: arm64/aarch64 and amd64/x86_64."
            ;;
    esac

    quiet_detail "Selected BMTD binary for ${arch}: $BMTD_BINARY"
    quiet_detail "Selected TGIFD binary for ${arch}: $TGIF_BINARY"
    quiet_detail "Selected M17D binary for ${arch}: $M17_BINARY"
    quiet_detail "Selected IPSC3D binary for ${arch}: $IPSC3_BINARY"
}

make_dirs() {
    log "Ensuring required directories exist..."
    mkdir -p "$PUBLIC_DIR" "$ASSETS_DIR" "$CSS_DIR" "$JS_DIR" "$API_DIR" "$APP_CODE_DIR" "$BIN_DIR"
    mkdir -p "$DATA_DIR" "$DOCS_DIR" "$LOGS_DIR" "$RUN_DIR" "$STATUS_CACHE_DIR" \
        "$BMTD_DIR" "$BMTD_CONFIG_DIR" "$BMTD_DOCS_DIR" \
        "$TGIF_DIR" "$TGIF_CONFIG_DIR" "$TGIF_DOCS_DIR" \
        "$M17_DIR" "$M17_CONFIG_DIR" "$M17_DOCS_DIR" \
        "$IPSC3_DIR" "$IPSC3_CONFIG_DIR" "$IPSC3_DOCS_DIR" "$TOOLS_DIR"
}

create_config_example() {
    [[ -f "$CONFIG_EXAMPLE_FILE" ]] || fail "Required main config example is missing: $CONFIG_EXAMPLE_FILE"
    chmod 0644 "$CONFIG_EXAMPLE_FILE"
    chown root:root "$CONFIG_EXAMPLE_FILE"
}

create_config_if_missing() {
    if [[ -f "$CONFIG_FILE" ]]; then
        log "config.ini already exists. Preserving current values."
    elif [[ -f "$APP_DIR/config.ini.example" ]]; then
        log "Creating starter config.ini from config.ini.example..."
        install -m 0640 -o root -g "$WEB_GROUP" "$APP_DIR/config.ini.example" "$CONFIG_FILE"
        quiet_detail "Created starter config: $CONFIG_FILE"
    else
        fail "Neither $CONFIG_FILE nor $APP_DIR/config.ini.example exists."
    fi

    chmod 0640 "$CONFIG_FILE"
    chown root:"$WEB_GROUP" "$CONFIG_FILE"
}

discover_alltune2_nodes_from_rpt() {
    [[ -r /etc/asterisk/rpt.conf ]] || return 0

    python3 - /etc/asterisk/rpt.conf <<'PYNODES'
import re
import sys

path = sys.argv[1]

sections = {}
section = None

with open(path, encoding="utf-8", errors="replace") as f:
    for raw in f:
        line = raw.split(";", 1)[0].strip()
        if not line:
            continue

        m = re.match(r'^\[([0-9]+)\](?:\(.*\))?$', line)
        if m:
            section = m.group(1)
            sections.setdefault(section, {})
            continue

        if section and "=" in line:
            key, value = [x.strip() for x in line.split("=", 1)]
            sections[section][key.lower()] = value

private_nodes = []
public_nodes = []

for node, values in sections.items():
    rx = values.get("rxchannel", "")
    if re.match(r'^USRP/', rx, re.I):
        private_nodes.append(node)
    elif rx:
        public_nodes.append(node)

if len(private_nodes) != 1:
    raise SystemExit(
        "ERROR: expected exactly one numeric USRP private-node section in rpt.conf; "
        f"found {private_nodes}"
    )

private = private_nodes[0]

# Require a matching local registration for candidates.
registrations = set()
with open(path, encoding="utf-8", errors="replace") as f:
    for raw in f:
        line = raw.split(";", 1)[0].strip()
        m = re.match(
            r'^([0-9]+)\s*=\s*radio@127\.0\.0\.1(?::[0-9]+)?/([0-9]+),NONE$',
            line,
            re.I,
        )
        if m and m.group(1) == m.group(2):
            registrations.add(m.group(1))

public_nodes = [
    n for n in public_nodes
    if n != private and n in registrations
]

if len(public_nodes) != 1:
    raise SystemExit(
        "ERROR: expected exactly one usable public AllStar node section in rpt.conf; "
        f"found {public_nodes}"
    )

print(public_nodes[0] + "\t" + private)
PYNODES
}

sync_new_main_config_from_system_if_safe() {
    local current_node current_private discovered mynode dvswitch_node

    current_node="$(config_value_or_empty MYNODE || true)"
    current_private="$(config_value_or_empty DVSWITCH_NODE || true)"

    # Existing configured installations are never rewritten here.
    if [[ "$current_node" != "YOUR NODE" || "$current_private" != "YOUR DVSWITCH NODE" ]]; then
        return 0
    fi

    discovered="$(discover_alltune2_nodes_from_rpt)" || fail "Unable to discover fresh-install AllStar/DVSwitch nodes from /etc/asterisk/rpt.conf."

    IFS=$'\t' read -r mynode dvswitch_node <<<"$discovered"

    [[ "$mynode" =~ ^[0-9]+$ ]] || fail "Fresh-install public AllStar node discovery failed."
    [[ "$dvswitch_node" =~ ^[0-9]+$ ]] || fail "Fresh-install DVSwitch private-node discovery failed."

    python3 - "$CONFIG_FILE" "$mynode" "$dvswitch_node" <<'PYCONFIG'
from pathlib import Path
import re
import sys

path = Path(sys.argv[1])
mynode = sys.argv[2]
private = sys.argv[3]

text = path.read_text()

text, n1 = re.subn(
    r'(?m)^MYNODE\s*=\s*"YOUR NODE"\s*$',
    f'MYNODE="{mynode}"',
    text,
    count=1,
)

text, n2 = re.subn(
    r'(?m)^DVSWITCH_NODE\s*=\s*"YOUR DVSWITCH NODE"\s*$',
    f'DVSWITCH_NODE="{private}"',
    text,
    count=1,
)

if n1 != 1 or n2 != 1:
    raise SystemExit(
        f"ERROR: expected fresh-install placeholders were not replaced cleanly "
        f"(MYNODE={n1}, DVSWITCH_NODE={n2})"
    )

path.write_text(text)
PYCONFIG

    chmod 0640 "$CONFIG_FILE"
    chown root:"$WEB_GROUP" "$CONFIG_FILE"

    quiet_detail "Discovered fresh-install AllStar node: $mynode"
    quiet_detail "Discovered fresh-install DVSwitch private node: $dvswitch_node"
}

create_favorites_if_missing() {
    if [[ ! -f "$FAVORITES_FILE" ]]; then
        log "Creating shared favorites file..."
        install -m 0664 -o "$WEB_USER" -g "$WEB_GROUP" "$DATA_DIR/favorites.example.txt" "$FAVORITES_FILE"
    else
        log "favorites.txt already exists. Preserving current contents."
    fi

    chmod 0664 "$FAVORITES_FILE"
    chown "$WEB_USER":"$WEB_GROUP" "$FAVORITES_FILE"
}

read_ini_value() {
    local file="$1" key="$2" comments="$3"
    [[ -f "$file" ]] || return 0
    python3 - "$file" "$key" "$comments" <<'PYVALUE'
import sys
from pathlib import Path
file, key, comments = sys.argv[1:]
for line in Path(file).read_text().splitlines():
    left, sep, value = line.partition('=')
    if not sep or left.strip() != key:
        continue
    value = value.strip()
    if value.startswith(('"', "'")):
        quote = value[0]
        escaped = False
        for i, c in enumerate(value[1:], 1):
            if c == quote and not escaped:
                value = value[1:i]
                break
            escaped = c == '\\' and not escaped
    elif comments == '1':
        import re
        value = re.split(r'[;#]', value, maxsplit=1)[0].strip()
    print(value)
    break
PYVALUE
}

config_value_or_empty() { read_ini_value "$CONFIG_FILE" "$1" 0; }
ini_value_any_section() { read_ini_value "$1" "$2" 1; }

is_placeholder_value() {
    local value="$1"
    [[ -z "$value" ]] && return 0
    [[ "$value" =~ YOUR|Your|CHANGE_ME|PLACEHOLDER|YOURCALL|YOUR_DMR_ID|YOUR_HOTSPOT|YOUR_TGIF_SECURITY_KEY|000000000 ]] && return 0
    return 1
}

tgifd_ini_set_if_placeholder_or_missing() {
    local quote=0
    case "$2" in mynode|private_node|security_key) quote=1 ;; esac
    backend_ini_set_if_placeholder_or_missing "$TGIF_CONFIG_FILE" "$1" "$2" "$3" "$quote"
}

create_tgifd_config_example_if_missing() {
    [[ -f "$TGIF_CONFIG_EXAMPLE" ]] || fail "Required TGIFD config example is missing: $TGIF_CONFIG_EXAMPLE"
    chmod 0644 "$TGIF_CONFIG_EXAMPLE"
    chown root:root "$TGIF_CONFIG_EXAMPLE"
}

create_tgifd_config_if_missing() {
    mkdir -p "$TGIF_CONFIG_DIR"
    TGIF_CONFIG_CREATED_THIS_RUN=0

    if [[ -f "$TGIF_CONFIG_FILE" ]]; then
        log "Live tgifd.ini already exists. Preserving current values."
    elif [[ -f "$TGIF_CONFIG_EXAMPLE" ]]; then
        log "Creating starter tgifd.ini from tgifd.ini.example..."
        install -m 0640 -o root -g "$WEB_GROUP" "$TGIF_CONFIG_EXAMPLE" "$TGIF_CONFIG_FILE"
        TGIF_CONFIG_CREATED_THIS_RUN=1
        quiet_detail "Created starter TGIFD config: $TGIF_CONFIG_FILE"
    else
        fail "Neither $TGIF_CONFIG_FILE nor $TGIF_CONFIG_EXAMPLE exists."
    fi

    chmod 0640 "$TGIF_CONFIG_FILE"
    chown root:"$WEB_GROUP" "$TGIF_CONFIG_FILE"
}

sync_tgifd_config_from_system_if_safe() {
    if [[ "${TGIF_CONFIG_CREATED_THIS_RUN:-0}" != "1" ]]; then
        log "Existing tgifd.ini preserved; skipping TGIFD placeholder sync."
        return 0
    fi

    log "Syncing TGIFD config placeholders from existing AllTune2/DVSwitch settings when safe..."

    local mynode=""
    local dvswitch_node=""
    local tgif_key=""
    local gateway_dmr_id=""
    local repeater_id=""
    local hotspot_radio_id=""
    local callsign=""
    local rx_frequency=""
    local tx_frequency=""
    local latitude=""
    local longitude=""
    local height=""
    local location=""
    local description=""

    mynode="$(config_value_or_empty MYNODE || true)"
    dvswitch_node="$(config_value_or_empty DVSWITCH_NODE || true)"
    tgif_key="$(config_value_or_empty TGIF_HotspotSecurityKey || true)"
    gateway_dmr_id="$(ini_value_any_section "$ANALOG_BRIDGE_INI" gatewayDmrId || true)"
    repeater_id="$(ini_value_any_section "$ANALOG_BRIDGE_INI" repeaterID || true)"
    callsign="$(ini_value_any_section "$ANALOG_BRIDGE_INI" gatewayCallsign || true)"
    if [[ -z "$callsign" ]]; then
        callsign="$(ini_value_any_section "$DVSWITCH_INI" gatewayCallsign || true)"
    fi
    if [[ -z "$callsign" ]]; then
        callsign="$(ini_value_any_section "$DVSWITCH_INI" callsign || true)"
    fi
    if [[ -z "$callsign" ]]; then
        callsign="$(ini_value_any_section "$MMDVM_BRIDGE_INI" Callsign || true)"
    fi

    rx_frequency="$(ini_value_any_section "$MMDVM_BRIDGE_INI" RXFrequency || true)"
    tx_frequency="$(ini_value_any_section "$MMDVM_BRIDGE_INI" TXFrequency || true)"
    latitude="$(ini_value_any_section "$MMDVM_BRIDGE_INI" Latitude || true)"
    longitude="$(ini_value_any_section "$MMDVM_BRIDGE_INI" Longitude || true)"
    height="$(ini_value_any_section "$MMDVM_BRIDGE_INI" Height || true)"
    location="$(ini_value_any_section "$MMDVM_BRIDGE_INI" Location || true)"
    description="$(ini_value_any_section "$MMDVM_BRIDGE_INI" Description || true)"

    if [[ "$repeater_id" =~ ^[0-9]+$ ]]; then
        hotspot_radio_id="$((repeater_id + 1))"
    fi

    tgifd_ini_set_if_placeholder_or_missing "identity" "callsign" "$callsign"
    tgifd_ini_set_if_placeholder_or_missing "identity" "dmr_id" "$gateway_dmr_id"
    tgifd_ini_set_if_placeholder_or_missing "identity" "hotspot_radio_id" "$hotspot_radio_id"
    tgifd_ini_set_if_placeholder_or_missing "tgif" "security_key" "$tgif_key"
    tgifd_ini_set_if_placeholder_or_missing "private_node" "mynode" "$mynode"
    tgifd_ini_set_if_placeholder_or_missing "private_node" "private_node" "$dvswitch_node"

    chmod 0640 "$TGIF_CONFIG_FILE"
    chown root:"$WEB_GROUP" "$TGIF_CONFIG_FILE"
}

check_tgifd_config_content() {
    check_ini_example_schema_required "$TGIF_CONFIG_FILE" "$TGIF_CONFIG_EXAMPLE" TGIFD || fail "TGIFD config schema validation failed."
    log "Checking TGIFD config content..."

    local placeholders_regex='YOUR|Your|YOURCALL|CHANGE_ME|PLACEHOLDER|000000000'

    TGIFD_CONFIG_HAS_PLACEHOLDERS=0
    if grep -Eq "$placeholders_regex" "$TGIF_CONFIG_FILE"; then
        TGIFD_CONFIG_HAS_PLACEHOLDERS=1
        quiet_detail "tgifd.ini still contains placeholder values. TGIFD may not work until it is reviewed."
    fi

    if ! grep -qE '^[[:space:]]*hotspot_radio_id[[:space:]]*=' "$TGIF_CONFIG_FILE"; then
        warn "tgifd.ini does not define hotspot_radio_id. TGIFD may not stay connected to TGIF."
    fi

    if ! grep -qE '^[[:space:]]*security_key[[:space:]]*=' "$TGIF_CONFIG_FILE"; then
        warn "tgifd.ini does not define security_key. TGIFD authentication may fail."
    fi


}


create_bmtd_config_example_if_missing() {
    [[ -f "$BMTD_CONFIG_EXAMPLE" ]] || fail "Required BMTD config example is missing: $BMTD_CONFIG_EXAMPLE"
    chmod 0644 "$BMTD_CONFIG_EXAMPLE"
    chown root:root "$BMTD_CONFIG_EXAMPLE"
}

create_bmtd_config_if_missing() {
    mkdir -p "$BMTD_CONFIG_DIR"
    BMTD_CONFIG_CREATED_THIS_RUN=0

    if [[ -f "$BMTD_CONFIG_FILE" ]]; then
        log "Live bmtd.ini already exists. Preserving current values."
    elif [[ -f "$BMTD_CONFIG_EXAMPLE" ]]; then
        log "Creating starter bmtd.ini from bmtd.ini.example..."
        install -m 0640 -o root -g "$WEB_GROUP" "$BMTD_CONFIG_EXAMPLE" "$BMTD_CONFIG_FILE"
        BMTD_CONFIG_CREATED_THIS_RUN=1
        quiet_detail "Created starter BMTD config: $BMTD_CONFIG_FILE"
    else
        fail "Neither $BMTD_CONFIG_FILE nor $BMTD_CONFIG_EXAMPLE exists."
    fi

    chmod 0640 "$BMTD_CONFIG_FILE"
    chown root:"$WEB_GROUP" "$BMTD_CONFIG_FILE"
}

bmtd_ini_set_if_placeholder_or_missing() {
    local quote=0
    case "$2" in mynode|password|private_node) quote=1 ;; esac
    backend_ini_set_if_placeholder_or_missing "$BMTD_CONFIG_FILE" "$1" "$2" "$3" "$quote"
}

sync_bmtd_config_from_system_if_safe() {
    if [[ "${BMTD_CONFIG_CREATED_THIS_RUN:-0}" != "1" ]]; then
        log "Existing bmtd.ini preserved; skipping BMTD placeholder sync."
        return 0
    fi

    log "Syncing BMTD config placeholders from existing AllTune2/Analog_Bridge settings when safe..."

    local mynode=""
    local dvswitch_node=""
    local bm_password=""
    local gateway_dmr_id=""
    local repeater_id=""
    local callsign=""

    mynode="$(config_value_or_empty MYNODE || true)"
    dvswitch_node="$(config_value_or_empty DVSWITCH_NODE || true)"
    bm_password="$(config_value_or_empty BM_SelfcarePassword || true)"
    gateway_dmr_id="$(ini_value_any_section "$ANALOG_BRIDGE_INI" gatewayDmrId || true)"
    repeater_id="$(ini_value_any_section "$ANALOG_BRIDGE_INI" repeaterID || true)"
    if [[ -z "$gateway_dmr_id" ]]; then
        gateway_dmr_id="$repeater_id"
    fi
    callsign="$(discover_callsign || true)"

    bmtd_ini_set_if_placeholder_or_missing "brandmeister" "password" "$bm_password"
    bmtd_ini_set_if_placeholder_or_missing "identity" "dmr_id" "$gateway_dmr_id"
    bmtd_ini_set_if_placeholder_or_missing "identity" "hotspot_radio_id" "$repeater_id"
    bmtd_ini_set_if_placeholder_or_missing "identity" "callsign" "$callsign"
    bmtd_ini_set_if_placeholder_or_missing "private_node" "mynode" "$mynode"
    bmtd_ini_set_if_placeholder_or_missing "private_node" "private_node" "$dvswitch_node"

    chmod 0640 "$BMTD_CONFIG_FILE"
    chown root:"$WEB_GROUP" "$BMTD_CONFIG_FILE"
}

check_bmtd_config_content() {
    check_ini_example_schema_required "$BMTD_CONFIG_FILE" "$BMTD_CONFIG_EXAMPLE" BMTD || fail "BMTD config schema validation failed."
    log "Checking BMTD config content..."

    local placeholders_regex='YOUR|Your|YOURCALL|CHANGE_ME|PLACEHOLDER|000000000'

    BMTD_CONFIG_HAS_PLACEHOLDERS=0
    if grep -Eq "$placeholders_regex" "$BMTD_CONFIG_FILE"; then
        BMTD_CONFIG_HAS_PLACEHOLDERS=1
        quiet_detail "bmtd.ini still contains placeholder values. BMTD may not work until it is reviewed."
    fi

    if ! grep -qE '^[[:space:]]*password[[:space:]]*=' "$BMTD_CONFIG_FILE"; then
        warn "bmtd.ini does not define BrandMeister password. BMTD authentication will fail."
    fi

    if ! grep -qE '^[[:space:]]*dmr_id[[:space:]]*=' "$BMTD_CONFIG_FILE"; then
        warn "bmtd.ini does not define dmr_id. BMTD will not identify correctly."
    fi
}


backend_ini_set_if_placeholder_or_missing() {
    local file="$1"
    local section="$2"
    local key="$3"
    local value="$4"
    local quote_value="${5:-0}"

    [[ -n "$value" ]] || return 0
    is_placeholder_value "$value" && return 0

    python3 - "$file" "$section" "$key" "$value" "$quote_value" <<'PYBACKENDINI'
import pathlib
import sys

path = pathlib.Path(sys.argv[1])
section, key, value, quote_value = sys.argv[2:6]
text = path.read_text() if path.exists() else ""
lines = text.splitlines()

placeholder_tokens = (
    "", "YOUR", "Your", "CHANGE_ME", "PLACEHOLDER", "YOURCALL",
    "YOUR_CALLSIGN", "YOUR_DMR_ID", "YOUR_GATEWAY_DMR_ID", "YOUR_HOTSPOT_ID",
    "YOUR_ALLSTAR_NODE", "YOUR_DVSWITCH_NODE", "000000000"
)

def placeholder(v):
    raw = v.strip().strip('"')
    return raw == "" or any(token in raw for token in placeholder_tokens if token)

def render(v):
    raw = v.strip().strip('"')
    if quote_value == "1":
        raw = raw.replace('\\', '\\\\').replace('"', '\\"')
        return f'"{raw}"'
    return v.strip()

start = None
end = len(lines)
for i, line in enumerate(lines):
    if line.strip().lower() == f"[{section}]".lower():
        start = i
        for j in range(i + 1, len(lines)):
            t = lines[j].strip()
            if t.startswith("[") and t.endswith("]"):
                end = j
                break
        break

changed = False
if start is None:
    if lines and lines[-1].strip():
        lines.append("")
    lines.extend([f"[{section}]", f"{key}={render(value)}"])
    changed = True
else:
    found = None
    for i in range(start + 1, end):
        if "=" not in lines[i] or lines[i].lstrip().startswith(("#", ";")):
            continue
        left, right = lines[i].split("=", 1)
        if left.strip().lower() == key.lower():
            found = i
            if placeholder(right):
                lines[i] = f"{key}={render(value)}"
                changed = True
            break
    if found is None:
        lines.insert(end, f"{key}={render(value)}")
        changed = True

if changed:
    path.write_text("\n".join(lines).rstrip() + "\n")
PYBACKENDINI
}

discover_callsign() {
    local callsign=""
    callsign="$(ini_value_any_section "$ANALOG_BRIDGE_INI" gatewayCallsign || true)"
    [[ -n "$callsign" ]] || callsign="$(ini_value_any_section "$DVSWITCH_INI" gatewayCallsign || true)"
    [[ -n "$callsign" ]] || callsign="$(ini_value_any_section "$DVSWITCH_INI" callsign || true)"
    [[ -n "$callsign" ]] || callsign="$(ini_value_any_section "$MMDVM_BRIDGE_INI" Callsign || true)"
    printf '%s\n' "$callsign"
}

discover_private_usrp_tuple() {
    local private_node="$1"
    [[ "$private_node" =~ ^[0-9]+$ ]] || return 0
    [[ -r /etc/asterisk/rpt.conf ]] || return 0

    python3 - /etc/asterisk/rpt.conf "$private_node" <<'PYUSRP'
import re, sys
path, node = sys.argv[1:3]
section = None
for raw in open(path, encoding="utf-8", errors="replace"):
    line = raw.split(';',1)[0].strip()
    if not line:
        continue
    m = re.match(r'^\[([^]]+)\]$', line)
    if m:
        section = m.group(1).strip()
        continue
    if section != node or '=' not in line:
        continue
    key, value = [x.strip() for x in line.split('=',1)]
    if key.lower() != 'rxchannel':
        continue
    m = re.match(r'^USRP/([^:]+):(\d+):(\d+)$', value, re.I)
    if m:
        print('\t'.join(m.groups()))
        raise SystemExit(0)
PYUSRP
}

create_m17d_config_example_if_missing() {
    [[ -f "$M17_CONFIG_EXAMPLE" ]] || fail "Required M17D config example is missing: $M17_CONFIG_EXAMPLE"
    chmod 0644 "$M17_CONFIG_EXAMPLE"
    chown root:root "$M17_CONFIG_EXAMPLE"
}

create_m17d_config_if_missing() {
    M17_CONFIG_CREATED_THIS_RUN=0
    if [[ -f "$M17_CONFIG_FILE" ]]; then
        log "Live m17d.ini already exists. Preserving current values."
    elif [[ -f "$M17_CONFIG_EXAMPLE" ]]; then
        install -m 0640 -o root -g "$WEB_GROUP" "$M17_CONFIG_EXAMPLE" "$M17_CONFIG_FILE"
        M17_CONFIG_CREATED_THIS_RUN=1
    else
        fail "Neither $M17_CONFIG_FILE nor $M17_CONFIG_EXAMPLE exists."
    fi
    chmod 0640 "$M17_CONFIG_FILE"
    chown root:"$WEB_GROUP" "$M17_CONFIG_FILE"
}

sync_m17d_config_from_system_if_safe() {
    [[ "$M17_CONFIG_CREATED_THIS_RUN" == "1" ]] || return 0
    local mynode dvswitch_node callsign usrp host listen send
    mynode="$(config_value_or_empty MYNODE || true)"
    dvswitch_node="$(config_value_or_empty DVSWITCH_NODE || true)"
    callsign="$(discover_callsign || true)"

    backend_ini_set_if_placeholder_or_missing "$M17_CONFIG_FILE" identity callsign "$callsign"
    backend_ini_set_if_placeholder_or_missing "$M17_CONFIG_FILE" private_node mynode "$mynode"
    backend_ini_set_if_placeholder_or_missing "$M17_CONFIG_FILE" private_node private_node "$dvswitch_node"

    usrp="$(discover_private_usrp_tuple "$dvswitch_node" || true)"
    if [[ -n "$usrp" ]]; then
        IFS=$'\t' read -r host listen send <<<"$usrp"
        backend_ini_set_if_placeholder_or_missing "$M17_CONFIG_FILE" native_audio usrp_host "$host"
        backend_ini_set_if_placeholder_or_missing "$M17_CONFIG_FILE" native_audio usrp_listen_port "$listen"
        backend_ini_set_if_placeholder_or_missing "$M17_CONFIG_FILE" native_audio usrp_send_port "$send"
    fi

    chmod 0640 "$M17_CONFIG_FILE"
    chown root:"$WEB_GROUP" "$M17_CONFIG_FILE"
}

create_ipsc3d_config_example_if_missing() {
    [[ -f "$IPSC3_CONFIG_EXAMPLE" ]] || fail "Required IPSC3D config example is missing: $IPSC3_CONFIG_EXAMPLE"
    chmod 0644 "$IPSC3_CONFIG_EXAMPLE"
    chown root:root "$IPSC3_CONFIG_EXAMPLE"
}

create_ipsc3d_config_if_missing() {
    IPSC3_CONFIG_CREATED_THIS_RUN=0
    if [[ -f "$IPSC3_CONFIG_FILE" ]]; then
        log "Live ipsc3d.ini already exists. Preserving current values."
    elif [[ -f "$IPSC3_CONFIG_EXAMPLE" ]]; then
        install -m 0640 -o root -g "$WEB_GROUP" "$IPSC3_CONFIG_EXAMPLE" "$IPSC3_CONFIG_FILE"
        IPSC3_CONFIG_CREATED_THIS_RUN=1
    else
        fail "Neither $IPSC3_CONFIG_FILE nor $IPSC3_CONFIG_EXAMPLE exists."
    fi
    chmod 0640 "$IPSC3_CONFIG_FILE"
    chown root:"$WEB_GROUP" "$IPSC3_CONFIG_FILE"
}

sync_ipsc3d_config_from_system_if_safe() {
    [[ "$IPSC3_CONFIG_CREATED_THIS_RUN" == "1" ]] || return 0
    local mynode dvswitch_node callsign gateway_dmr_id repeater_id
    mynode="$(config_value_or_empty MYNODE || true)"
    dvswitch_node="$(config_value_or_empty DVSWITCH_NODE || true)"
    callsign="$(discover_callsign || true)"
    gateway_dmr_id="$(ini_value_any_section "$ANALOG_BRIDGE_INI" gatewayDmrId || true)"
    repeater_id="$(ini_value_any_section "$ANALOG_BRIDGE_INI" repeaterID || true)"

    backend_ini_set_if_placeholder_or_missing "$IPSC3_CONFIG_FILE" identity callsign "$callsign"
    backend_ini_set_if_placeholder_or_missing "$IPSC3_CONFIG_FILE" identity dmr_id "$gateway_dmr_id"
    # IPSC3 uses the local repeater/hotspot metadata ID directly. Do NOT apply TGIF's +1 rule here.
    backend_ini_set_if_placeholder_or_missing "$IPSC3_CONFIG_FILE" identity hotspot_radio_id "$repeater_id"
    backend_ini_set_if_placeholder_or_missing "$IPSC3_CONFIG_FILE" private_node mynode "$mynode"
    backend_ini_set_if_placeholder_or_missing "$IPSC3_CONFIG_FILE" private_node private_node "$dvswitch_node"

    chmod 0640 "$IPSC3_CONFIG_FILE"
    chown root:"$WEB_GROUP" "$IPSC3_CONFIG_FILE"
}

check_existing_backend_configs() {
    local spec kind live example
    for spec in "bmtd|$BMTD_CONFIG_FILE|$BMTD_CONFIG_EXAMPLE" \
        "tgifd|$TGIF_CONFIG_FILE|$TGIF_CONFIG_EXAMPLE" \
        "m17d|$M17_CONFIG_FILE|$M17_CONFIG_EXAMPLE" \
        "ipsc3d|$IPSC3_CONFIG_FILE|$IPSC3_CONFIG_EXAMPLE"; do
        IFS='|' read -r kind live example <<<"$spec"
        if [[ -e "$live" ]]; then
            python3 "$BACKEND_CONFIG_MIGRATOR" --check "$live" "$example" "$kind" >/dev/null || \
                fail "Existing $kind configuration failed migration preflight; no backend was stopped."
        fi
    done
}

migrate_backend_configs_if_needed() {
    local specs=(
        "bmtd|$BMTD_CONFIG_FILE|$BMTD_CONFIG_EXAMPLE"
        "tgifd|$TGIF_CONFIG_FILE|$TGIF_CONFIG_EXAMPLE"
        "m17d|$M17_CONFIG_FILE|$M17_CONFIG_EXAMPLE"
        "ipsc3d|$IPSC3_CONFIG_FILE|$IPSC3_CONFIG_EXAMPLE"
    )
    local spec kind live example result needs=0

    [[ -f "$BACKEND_CONFIG_MIGRATOR" ]] || fail "Backend config migrator missing: $BACKEND_CONFIG_MIGRATOR"

    # Dry-run first. A no-op setup creates no migration backup and does not
    # rewrite already-current configs.
    for spec in "${specs[@]}"; do
        IFS='|' read -r kind live example <<<"$spec"
        result="$(python3 "$BACKEND_CONFIG_MIGRATOR" --check "$live" "$example" "$kind")" || \
            fail "Backend config migration preflight failed for $kind."
        [[ "$result" == "NEEDS_MIGRATION" ]] && needs=1
    done

    [[ "$needs" -eq 1 ]] || {
        log "Backend configs already match the current schema."
        return 0
    }

    local stamp backup_root
    stamp="$(date +%Y%m%d-%H%M%S)"
    mkdir -p "$BACKUP_ROOT"
    backup_root="$(mktemp -d "$BACKUP_ROOT/BACKEND-CONFIG-MIGRATION-$stamp-XXXXXXXX")" || fail "Unable to create configuration migration backup."
    chmod 0700 "$backup_root"

    for spec in "${specs[@]}"; do
        IFS='|' read -r kind live example <<<"$spec"
        cp -a "$live" "$backup_root/$(basename "$live").before"
    done

    local failed=0
    for spec in "${specs[@]}"; do
        IFS='|' read -r kind live example <<<"$spec"
        if ! python3 "$BACKEND_CONFIG_MIGRATOR" "$live" "$example" "$kind" >/dev/null; then
            failed=1
            break
        fi
    done

    if [[ "$failed" -ne 0 ]]; then
        for spec in "${specs[@]}"; do
            IFS='|' read -r kind live example <<<"$spec"
            if [[ -f "$backup_root/$(basename "$live").before" ]]; then
                cp -a "$backup_root/$(basename "$live").before" "$live"
            fi
        done
        fail "Backend config migration failed; all four private configs were restored from $backup_root."
    fi

    chmod 0640 "$BMTD_CONFIG_FILE" "$TGIF_CONFIG_FILE" "$M17_CONFIG_FILE" "$IPSC3_CONFIG_FILE"
    chown root:"$WEB_GROUP" "$BMTD_CONFIG_FILE" "$TGIF_CONFIG_FILE" "$M17_CONFIG_FILE" "$IPSC3_CONFIG_FILE"
    quiet_detail "Backend config migration backup: $backup_root"
}

check_ini_example_schema_required() {
    local live="$1" example="$2" label="$3"
    python3 - "$live" "$example" "$label" <<'PYSCHEMA'
import configparser, sys
live, example, label = sys.argv[1:4]
def load(path):
    c=configparser.ConfigParser(interpolation=None)
    with open(path, encoding='utf-8') as f: c.read_file(f)
    return c
l=load(live); e=load(example)
missing=[]
for section in e.sections():
    if not l.has_section(section):
        missing.append(f'[{section}]')
        continue
    for key in e[section].keys():
        if not l.has_option(section,key): missing.append(f'[{section}] {key}')
if missing:
    raise SystemExit(f"{label} live config is missing example schema keys: " + ', '.join(missing))
PYSCHEMA
}

check_m17d_config_content() {
    M17_CONFIG_HAS_PLACEHOLDERS=0
    if grep -Eq 'YOUR|CHANGE_ME|PLACEHOLDER|000000000' "$M17_CONFIG_FILE"; then
        M17_CONFIG_HAS_PLACEHOLDERS=1
        quiet_detail "m17d.ini still contains placeholders. Review before first M17 connect."
    fi
    check_ini_example_schema_required "$M17_CONFIG_FILE" "$M17_CONFIG_EXAMPLE" M17D || fail "M17D config schema validation failed."
}

check_ipsc3d_config_content() {
    IPSC3_CONFIG_HAS_PLACEHOLDERS=0
    if grep -Eq 'YOUR|CHANGE_ME|PLACEHOLDER|000000000' "$IPSC3_CONFIG_FILE"; then
        IPSC3_CONFIG_HAS_PLACEHOLDERS=1
        quiet_detail "ipsc3d.ini still contains placeholders. Review before first IPSC3 connect."
    fi
    check_ini_example_schema_required "$IPSC3_CONFIG_FILE" "$IPSC3_CONFIG_EXAMPLE" IPSC3D || fail "IPSC3D config schema validation failed."
}

validate_release_binary() {
    local binary="$1" machine="$2"
    python3 - "$binary" "$machine" <<'PYELF'
import sys, struct
from pathlib import Path
p = Path(sys.argv[1])
try:
    with p.open('rb') as f: h = f.read(64)
    assert len(h) == 64 and h[:6] == b'\x7fELF\x02\x01'
    typ, machine = struct.unpack_from('<HH', h, 16)
    assert typ in (2, 3) and machine == int(sys.argv[2])
except (OSError, AssertionError, ValueError, struct.error):
    raise SystemExit('Missing or invalid architecture ELF binary: ' + str(p)) from None
PYELF
}

validate_release_binaries() {
    local binary
    for binary in "$BMTD_BINARY_ARM" "$TGIF_BINARY_ARM" "$M17_BINARY_ARM" "$IPSC3_BINARY_ARM"; do
        validate_release_binary "$binary" 183 || fail "ARM64 payload validation failed."
    done
    for binary in "$BMTD_BINARY_AMD" "$TGIF_BINARY_AMD" "$M17_BINARY_AMD" "$IPSC3_BINARY_AMD"; do
        validate_release_binary "$binary" 62 || fail "AMD64 payload validation failed."
    done
}

prepare_native_binary() {
    local label="$1" helper="$2" binary="$3"
    [[ -f "$helper" ]] || fail "$label helper not found: $helper"
    [[ -f "$binary" ]] || fail "$label binary not found: $binary"
    chmod 0755 "$binary"
    chown root:root "$binary"
    [[ -x "$binary" ]] || fail "$label binary is not executable: $binary"
    local dependencies
    dependencies="$(ldd "$binary" 2>&1)" || fail "$label runtime library inspection failed."
    if [[ "$dependencies" == *"not found"* ]]; then
        fail "$label binary has missing runtime libraries."
    fi
}

prepare_m17d_binary() { prepare_native_binary M17D "$M17_HELPER" "$M17_BINARY"; }
prepare_ipsc3d_binary() { prepare_native_binary IPSC3D "$IPSC3_HELPER" "$IPSC3_BINARY"; }

backend_process_running() {
    local binary="$1" link exe
    for link in /proc/[0-9]*/exe; do
        exe="$(readlink "$link" 2>/dev/null)" || continue
        if [[ "$exe" == "$binary" || "$exe" == "$binary (deleted)" ]]; then return 0; fi
    done
    return 1
}

require_idle_native_backends() {
    local binary marker state
    for binary in "$BMTD_BINARY_ARM" "$BMTD_BINARY_AMD" "$TGIF_BINARY_ARM" "$TGIF_BINARY_AMD" "$IPSC3_BINARY_ARM" "$IPSC3_BINARY_AMD" "$M17_BINARY_ARM" "$M17_BINARY_AMD"; do
        if backend_process_running "$binary"; then
            fail "Native backend still running. Disconnect DVSwitch and verify recovery before updating."
        fi
    done
    if [[ -e "$RUN_DIR/alltune2-bmtd.state" || -L "$RUN_DIR/alltune2-bmtd.state" ||
          -e "$RUN_DIR/alltune2-tgifd.state" || -L "$RUN_DIR/alltune2-tgifd.state" ||
          -e "$RUN_DIR/alltune2-ipsc3d.state" || -L "$RUN_DIR/alltune2-ipsc3d.state" ]]; then
        /usr/bin/python3 "$BIN_DIR/alltune2-dmr-process.py" check-legacy-markers "$APP_DIR" || fail "Previous-release recovery marker remains. Complete recovery before setup."
    fi
    for marker in /run/alltune2-bmtd.state /run/alltune2-tgifd.state /run/alltune2-ipsc3d.state /run/alltune2-m17-recovery.sha256 /run/alltune2-m17-retune-handoff; do
        [[ ! -e "$marker" && ! -L "$marker" ]] || fail "Backend recovery record remains. Complete recovery before setup."
    done
    # A failed legacy tune can leave a route even when the private link is absent.
    # Never discard the shared cleanup obligation during maintenance.
    if [[ -e "$RUN_DIR/alltune2-legacy-route.json" || -L "$RUN_DIR/alltune2-legacy-route.json" ]]; then
        [[ -f "$RUN_DIR/alltune2-legacy-route.json" && ! -L "$RUN_DIR/alltune2-legacy-route.json" ]] || fail "Invalid shared legacy route record."
        python3 - "$RUN_DIR/alltune2-legacy-route.json" <<'PY_LEGACY_IDLE' || fail "Legacy route cleanup pending or record invalid; complete Disconnect DVSwitch before setup."
import json, sys
with open(sys.argv[1], 'rb') as f:
    data = f.read(2049)
if len(data) > 2048: raise SystemExit(1)
s = json.loads(data)
if not isinstance(s, dict) or s != {'phase':'idle','mode':'','target':'','grace_until':0} or type(s['grace_until']) not in (int,float): raise SystemExit(1)
PY_LEGACY_IDLE
    fi
    # list-units succeeds with no rows for a fresh installation with no transient unit.
    state=$(systemctl list-units --all --full --plain --no-legend alltune2-m17d.service) || fail "Cannot observe M17 service state."
    if [[ -n "$state" ]]; then
        local unit load active sub remainder
        [[ "$state" != *$'\n'* ]] || fail "Ambiguous M17 service state."
        read -r unit load active sub remainder <<< "$state"
        [[ "$unit" == alltune2-m17d.service && ( "$active" == inactive || "$active" == failed ) ]] || fail "M17 service active, transitioning or unknown; complete recovery before setup."
    fi
    # Existing configured private link must be absent, including Local Monitor.
    [[ ! -L "$CONFIG_FILE" ]] || fail "Unexpected config.ini symlink."
    if [[ -f "$CONFIG_FILE" ]]; then
        local main private
        local nodes
        nodes=$(python3 - "$CONFIG_FILE" <<'PYNODEPAIR'
import re, sys
values = {}
for line in open(sys.argv[1]):
    m = re.match(r'^[ \t]*(MYNODE|DVSWITCH_NODE)[ \t]*=', line)
    if not m: continue
    key = m[1]
    if key in values: raise SystemExit(1)
    value = re.fullmatch(r'\s*(?:"([^"\r\n]*)"|([0-9]+))\s*(?:[;#].*)?', line[m.end():])
    if not value: raise SystemExit(1)
    values[key] = value[1] if value[1] is not None else value[2]
if set(values) != {'MYNODE', 'DVSWITCH_NODE'}: raise SystemExit(1)
print(values['MYNODE'] + '\t' + values['DVSWITCH_NODE'])
PYNODEPAIR
) || fail "Cannot read unique main/private node settings."
        IFS=$'\t' read -r main private <<< "$nodes"
        if [[ "$main" =~ ^[0-9]+$ && "$private" =~ ^[0-9]+$ ]]; then
            source "$BIN_DIR/alltune2-private-link.sh"
            [[ $(private_link_state "$ASTERISK_BIN" "$main" "$private") == absent && $(private_link_state "$ASTERISK_BIN" "$private" "$main") == absent ]] || fail "Private link present or unverified; disconnect DVSwitch first."
        elif [[ "$main" != 'YOUR NODE' || "$private" != 'YOUR DVSWITCH NODE' ]]; then
            fail "Cannot verify private link with incomplete node settings; review config.ini before setup."
        fi
    fi
}

prepare_bmtd_binary() { prepare_native_binary BMTD "$BMTD_HELPER" "$BMTD_BINARY"; }

check_bmtd_binary() {
    [[ -x "$BMTD_BINARY" ]] || fail "BMTD binary missing or not executable: $BMTD_BINARY"
    log "BMTD binary exists: $BMTD_BINARY"
}


prepare_tgifd_binary() { prepare_native_binary TGIFD "$TGIF_HELPER" "$TGIF_BINARY"; }

check_tgifd_binary() {
    [[ -x "$TGIF_BINARY" ]] || fail "TGIFD binary missing or not executable: $TGIF_BINARY"
    log "TGIFD binary exists: $TGIF_BINARY"
}




check_required_repo_files() {
    log "Checking required repo files..."

    local required_files=(
        "$APP_DIR/README.md"
        "$APP_DIR/alltune2uninstallhowto.txt"
        "$APP_DIR/VERSION"
        "$APP_DIR/.gitignore"
        "$APP_DIR/setup_alltune2.sh"
        "$BMTD_HELPER"
        "$BMTD_BINARY_ARM"
        "$BMTD_BINARY_AMD"
        "$BMTD_CONFIG_EXAMPLE"
        "$APP_DIR/app/Support/Config.php"
        "$APP_DIR/app/Support/AppSession.php"
        "$APP_DIR/app/Support/AppAuth.php"
        "$APP_DIR/app/Support/AppCsrf.php"
        "$APP_DIR/app/Support/ApiAuthGuard.php"
        "$APP_DIR/app/Support/FavoritesStore.php"
        "$APP_DIR/app/Support/LifecycleAuthority.php"
        "$STATUS_CACHE_HELPER"
        "$STATUS_CACHE_REFRESH"
        "$BACKEND_CONFIG_MIGRATOR"
        "$BIN_DIR/alltune2-native-config-check.py"
        "$BIN_DIR/alltune2-native-control.py"
        "$BIN_DIR/alltune2-dmr-lifecycle.sh"
        "$BIN_DIR/alltune2-dmr-process.py"
        "$BIN_DIR/alltune2-private-link.sh"
        "$BIN_DIR/alltune2-m17-recovery.sh"
        "$DATA_DIR/favorites.example.txt"
        "$APP_DIR/LICENSE"
        "$BMTD_DOCS_DIR/BMTD-COPYRIGHT-NOTICE.md"
        "$JS_DIR/theme.js"
        "$APP_DIR/api/connect.php"
        "$APP_DIR/api/status.php"
        "$APP_DIR/api/direct_link.php"
        "$APP_DIR/api/favorites.php"
        "$APP_DIR/public/index.php"
        "$APP_DIR/public/login.php"
        "$APP_DIR/public/logout.php"
        "$APP_DIR/tools/alltune2_set_admin_password.php"
        "$APP_DIR/public/favorites.php"
        "$APP_DIR/public/alltune2_ribbon_bar.php"
        "$APP_DIR/public/assets/js/app.js"
        "$APP_DIR/public/assets/css/style.css"
        "$CONFIG_EXAMPLE_FILE"
        "$TGIF_HELPER"
        "$TGIF_BINARY_ARM"
        "$TGIF_BINARY_AMD"
        "$TGIF_CONFIG_EXAMPLE"
        "$TGIF_COPYRIGHT_NOTICE"
        "$M17_HELPER"
        "$M17_RUNNER"
        "$M17_BINARY_ARM"
        "$M17_BINARY_AMD"
        "$M17_CONFIG_EXAMPLE"
        "$M17_COPYRIGHT_NOTICE"
        "$IPSC3_HELPER"
        "$IPSC3_BINARY_ARM"
        "$IPSC3_BINARY_AMD"
        "$IPSC3_CONFIG_EXAMPLE"
        "$IPSC3_COPYRIGHT_NOTICE"
    )

    local missing=0
    local file

    for file in "${required_files[@]}"; do
        if [[ ! -f "$file" || -L "$file" ]]; then
            warn "Missing required file: $file (or unexpected symlink)"
            missing=1
        fi
    done

    if [[ "$missing" -ne 0 ]]; then
        fail "Required AllTune2 repo files are missing."
    fi

    if [[ -e "$APP_DIR/.git" ]]; then
        command -v git >/dev/null 2>&1 || fail "Git is required to verify a Git checkout."
        local relative_files=() missing_tracked
        for file in "${required_files[@]}"; do
            relative_files+=("${file#"$APP_DIR/"}")
        done
        # A local untracked replacement must not conceal an incomplete release.
        git -C "$APP_DIR" ls-files --error-unmatch -- "${relative_files[@]}" >/dev/null || \
            fail "Required release files are not tracked in Git."
        missing_tracked="$(git -C "$APP_DIR" ls-files --deleted)" || fail "Unable to inspect tracked release files."
        [[ -z "$missing_tracked" ]] || fail "Tracked release files are missing from checkout: $missing_tracked"
    fi

    log "Required repo files and tracked checkout look present."
}

check_dvswitch_dependencies() {
    log "Checking DVSwitch/Analog_Bridge system dependency hints..."

    if [[ ! -x "$DVSWITCH_SH" ]]; then
        quiet_detail "DVSwitch helper not found or not executable: $DVSWITCH_SH. MMDVM-backed modes may need manual configuration."
    fi
    if [[ ! -f "$DVSWITCH_INI" ]]; then
        quiet_detail "DVSwitch.ini not found: $DVSWITCH_INI. Starter configs will keep placeholders where needed."
    fi
    if [[ ! -f "$MMDVM_BRIDGE_INI" ]]; then
        quiet_detail "MMDVM_Bridge.ini not found: $MMDVM_BRIDGE_INI. MMDVM-backed modes may need manual configuration."
    fi
    if [[ ! -f "$ANALOG_BRIDGE_INI" ]]; then
        quiet_detail "Analog_Bridge.ini not found: $ANALOG_BRIDGE_INI. BMTD/TGIFD identity placeholders may need manual editing."
    fi

    log "DVSwitch/Analog_Bridge dependency hints checked."
}

check_bmtd_helper_local_paths() {
    log "Checking BMTD helper local path..."

    if grep -qE 'build/bmtd' "$BMTD_HELPER"; then
        fail "BMTD helper still references build/bmtd instead of bmtd/bin/bmtd."
    fi

    if ! grep -q 'bmtd/bin/bmtd' "$BMTD_HELPER" && ! grep -q '\$BMTD_DIR/bin/bmtd' "$BMTD_HELPER"; then
        quiet_detail "BMTD helper does not visibly reference bmtd/bin/bmtd. Verify BIN_FILE before release."
    fi

    log "BMTD helper path check completed."
}

set_tree_mode_and_owner() {
    local base_dir="$1"
    local dir_mode="$2"
    local file_mode="$3"
    local owner="$4"
    local group="$5"
    local exclude_dir="${6:-}"

    [[ -d "$base_dir" ]] || return 0

    if [[ -n "$exclude_dir" && -d "$exclude_dir" ]]; then
        find "$base_dir" -path "$exclude_dir" -prune -o -type d -exec chmod "$dir_mode" {} +
        find "$base_dir" -path "$exclude_dir" -prune -o -type f -exec chmod "$file_mode" {} +
        find "$base_dir" -path "$exclude_dir" -prune -o -exec chown "$owner:$group" {} +
    else
        find "$base_dir" -type d -exec chmod "$dir_mode" {} +
        find "$base_dir" -type f -exec chmod "$file_mode" {} +
        chown -R "$owner:$group" "$base_dir"
    fi
}

set_permissions() {
    log "Setting ownership and permissions..."

    chown root:root "$APP_DIR"
    chmod 00755 "$APP_DIR"

    local readonly_dirs=(
        "$APP_CODE_DIR"
        "$BIN_DIR"
        "$API_DIR"
        "$PUBLIC_DIR"
        "$DOCS_DIR"
        "$TOOLS_DIR"
        "$BMTD_DIR"
        "$M17_DIR"
        "$IPSC3_DIR"
    )
    local dir
    for dir in "${readonly_dirs[@]}"; do
        set_tree_mode_and_owner "$dir" 0755 0644 root root "$dir/config"
    done

    if [[ -d "$TGIF_DIR" ]]; then
        set_tree_mode_and_owner "$TGIF_DIR" 0755 0644 root root "$TGIF_CONFIG_DIR"
    fi

    local top_level_files=(
        "$APP_DIR/README.md"
        "$APP_DIR/alltune2uninstallhowto.txt"
        "$APP_DIR/VERSION"
        "$APP_DIR/.gitignore"
        "$APP_DIR/tree.txt"
        "$APP_DIR/screenshot.png"
    )
    local file
    for file in "${top_level_files[@]}"; do
        if [[ -f "$file" ]]; then
            chmod 0644 "$file"
            chown root:root "$file"
        fi
    done

    chmod 0755 "$SCRIPT_PATH"
    chown root:root "$SCRIPT_PATH"

    chmod 0755 "$BMTD_HELPER"
    chown root:root "$BMTD_HELPER"

    for file in "$BMTD_BINARY_ARM" "$BMTD_BINARY_AMD"; do
        if [[ -f "$file" ]]; then
            chmod 0755 "$file"
            chown root:root "$file"
        fi
    done

    chmod 0755 "$TGIF_HELPER"
    chown root:root "$TGIF_HELPER"

    chmod 0755 "$M17_HELPER" "$M17_RUNNER"
    chown root:root "$M17_HELPER" "$M17_RUNNER"

    chmod 0755 "$IPSC3_HELPER"
    chown root:root "$IPSC3_HELPER"

    for file in "$TGIF_BINARY_ARM" "$TGIF_BINARY_AMD" "$M17_BINARY_ARM" "$M17_BINARY_AMD" "$IPSC3_BINARY_ARM" "$IPSC3_BINARY_AMD"; do
        if [[ -f "$file" ]]; then
            chmod 0755 "$file"
            chown root:root "$file"
        fi
    done

    if [[ -f "$TOOLS_DIR/alltune2_set_admin_password.php" ]]; then
        chmod 0750 "$TOOLS_DIR/alltune2_set_admin_password.php"
        chown root:root "$TOOLS_DIR/alltune2_set_admin_password.php"
    fi

    chmod 0775 "$DATA_DIR"
    chown "$WEB_USER":"$WEB_GROUP" "$DATA_DIR"

    chmod 0775 "$LOGS_DIR"
    chown "$WEB_USER":"$WEB_GROUP" "$LOGS_DIR"

    chmod 0775 "$RUN_DIR"
    chown "$WEB_USER":"$WEB_GROUP" "$RUN_DIR"

    chown "$WEB_USER":"$WEB_GROUP" "$STATUS_CACHE_DIR"
    chmod 0775 "$STATUS_CACHE_DIR"

    # These files are written by api/status.php and the background refresh worker.
    # Normal setup runs as root, so create/repair them explicitly for the web user
    # before any status endpoint self-check can schedule a refresh.
    touch "$STATUS_CACHE_LAUNCH" "$STATUS_CACHE_LOCK"
    chmod 0664 "$STATUS_CACHE_LAUNCH" "$STATUS_CACHE_LOCK"
    chown "$WEB_USER":"$WEB_GROUP" "$STATUS_CACHE_LAUNCH" "$STATUS_CACHE_LOCK"

    # Preserve healthy cache contents while repairing ownership/mode left by any
    # older installer, manual diagnostic, or interrupted update.
    find "$STATUS_CACHE_DIR" -maxdepth 1 -type f -name '*.json' -exec chmod 0664 {} +
    find "$STATUS_CACHE_DIR" -maxdepth 1 -type f -name '*.json' -exec chown "$WEB_USER:$WEB_GROUP" {} +

    chmod 0644 "$STATUS_CACHE_REFRESH"
    chown root:root "$STATUS_CACHE_REFRESH"

    chmod 0755 "$BACKEND_CONFIG_MIGRATOR"
    chown root:root "$BACKEND_CONFIG_MIGRATOR"
    chmod 0755 "$BIN_DIR/alltune2-native-config-check.py"
    chown root:root "$BIN_DIR/alltune2-native-config-check.py"
    chmod 0755 "$BIN_DIR/alltune2-native-control.py"
    chown root:root "$BIN_DIR/alltune2-native-control.py"

    chmod 0664 "$FAVORITES_FILE"
    chown "$WEB_USER":"$WEB_GROUP" "$FAVORITES_FILE"

    chmod 0640 "$CONFIG_FILE"
    chown root:"$WEB_GROUP" "$CONFIG_FILE"

    chmod 0644 "$CONFIG_EXAMPLE_FILE"
    chown root:root "$CONFIG_EXAMPLE_FILE"

    chmod 0755 "$BMTD_CONFIG_DIR"
    chown root:"$WEB_GROUP" "$BMTD_CONFIG_DIR"

    chmod 0640 "$BMTD_CONFIG_FILE"
    chown root:"$WEB_GROUP" "$BMTD_CONFIG_FILE"

    chmod 0644 "$BMTD_CONFIG_EXAMPLE"
    chown root:root "$BMTD_CONFIG_EXAMPLE"

    chmod 0755 "$TGIF_CONFIG_DIR"
    chown root:"$WEB_GROUP" "$TGIF_CONFIG_DIR"

    chmod 0640 "$TGIF_CONFIG_FILE"
    chown root:"$WEB_GROUP" "$TGIF_CONFIG_FILE"

    chmod 0644 "$TGIF_CONFIG_EXAMPLE"
    chown root:root "$TGIF_CONFIG_EXAMPLE"

    if [[ -f "$TGIF_COPYRIGHT_NOTICE" ]]; then
        chmod 0644 "$TGIF_COPYRIGHT_NOTICE"
        chown root:root "$TGIF_COPYRIGHT_NOTICE"
    fi

    for dir in "$M17_CONFIG_DIR" "$IPSC3_CONFIG_DIR"; do
        chmod 0755 "$dir"
        chown root:"$WEB_GROUP" "$dir"
    done
    chmod 0640 "$M17_CONFIG_FILE" "$IPSC3_CONFIG_FILE"
    chown root:"$WEB_GROUP" "$M17_CONFIG_FILE" "$IPSC3_CONFIG_FILE"
    chmod 0644 "$M17_CONFIG_EXAMPLE" "$IPSC3_CONFIG_EXAMPLE"
    chown root:root "$M17_CONFIG_EXAMPLE" "$IPSC3_CONFIG_EXAMPLE"

    for file in "$M17_COPYRIGHT_NOTICE" "$IPSC3_COPYRIGHT_NOTICE"; do
        if [[ -f "$file" ]]; then chmod 0644 "$file"; chown root:root "$file"; fi
    done
}

install_validated_sudoers_file() {
    local target_file="$1"
    local rule_line="$2"
    local temp_file

    temp_file="$(mktemp)"
    printf '%s\n' "$rule_line" > "$temp_file"
    chmod 0440 "$temp_file"

    visudo -cf "$temp_file" >/dev/null || {
        rm -f "$temp_file"
        fail "visudo validation failed for generated sudoers file: $target_file"
    }

    if [[ -f "$target_file" ]] && cmp -s "$temp_file" "$target_file"; then
        chown root:root "$target_file"
        chmod 0440 "$target_file"
        rm -f "$temp_file"
        log "Sudoers file already up to date: $target_file"
        return
    fi

    install -o root -g root -m 0440 "$temp_file" "$target_file"
    rm -f "$temp_file"
    log "Installed sudoers file: $target_file"
}

create_or_update_sudoers_files() {
    log "Ensuring required sudoers rules exist..."

    [[ -x "$ASTERISK_BIN" ]] || fail "Asterisk binary not found at $ASTERISK_BIN"
    [[ -x "$BMTD_HELPER" ]] || fail "BMTD helper is not executable: $BMTD_HELPER"
    [[ -x "$TGIF_HELPER" ]] || fail "TGIF helper is not executable: $TGIF_HELPER"
    [[ -x "$M17_HELPER" ]] || fail "M17D helper is not executable: $M17_HELPER"
    [[ -x "$IPSC3_HELPER" ]] || fail "IPSC3D helper is not executable: $IPSC3_HELPER"
    [[ -x "$SYSTEMCTL_BIN" ]] || fail "systemctl not found at $SYSTEMCTL_BIN"

    install_validated_sudoers_file "$ASTERISK_SUDOERS_FILE" "$EXPECTED_ASTERISK_SUDOERS_RULE"
    install_validated_sudoers_file "$BMTD_HELPER_SUDOERS_FILE" "$EXPECTED_BMTD_HELPER_SUDOERS_RULE"
    install_validated_sudoers_file "$TGIF_HELPER_SUDOERS_FILE" "$EXPECTED_TGIF_HELPER_SUDOERS_RULE"
    install_validated_sudoers_file "$M17_HELPER_SUDOERS_FILE" "$EXPECTED_M17_HELPER_SUDOERS_RULE"
    install_validated_sudoers_file "$IPSC3_HELPER_SUDOERS_FILE" "$EXPECTED_IPSC3_HELPER_SUDOERS_RULE"
    install_validated_sudoers_file "$MMDVM_BRIDGE_SUDOERS_FILE" "$EXPECTED_MMDVM_BRIDGE_SUDOERS_RULE"
    install_validated_sudoers_file "$ASTERISK_SERVICE_SUDOERS_FILE" "$EXPECTED_ASTERISK_SERVICE_SUDOERS_RULE"
    install_validated_sudoers_file "$YSFGATEWAY_SUDOERS_FILE" "$EXPECTED_YSFGATEWAY_SUDOERS_RULE"

}

check_php_syntax() {
    log "Running PHP syntax checks..."

    local file
    while IFS= read -r -d '' file; do
        php -l "$file" >/dev/null || fail "PHP syntax check failed: $file"
    done < <(find "$APP_DIR" -type f -name '*.php' -not -path "$APP_DIR/.git/*" -print0)

    log "PHP syntax checks passed for all PHP files."
}

check_shell_syntax() {
    log "Running shell syntax checks..."

    bash -n "$SCRIPT_PATH" || fail "Shell syntax check failed: $SCRIPT_PATH"
    bash -n "$BMTD_HELPER" || fail "Shell syntax check failed: $BMTD_HELPER"
    bash -n "$TGIF_HELPER" || fail "Shell syntax check failed: $TGIF_HELPER"
    bash -n "$M17_HELPER" || fail "Shell syntax check failed: $M17_HELPER"
    bash -n "$M17_RUNNER" || fail "Shell syntax check failed: $M17_RUNNER"
    bash -n "$IPSC3_HELPER" || fail "Shell syntax check failed: $IPSC3_HELPER"

    local library
    for library in alltune2-dmr-lifecycle.sh alltune2-private-link.sh alltune2-m17-recovery.sh; do
        bash -n "$BIN_DIR/$library" || fail "Shell syntax check failed: $BIN_DIR/$library"
    done
    python3 - "$BACKEND_CONFIG_MIGRATOR" "$BIN_DIR/alltune2-dmr-process.py" "$BIN_DIR/alltune2-native-config-check.py" "$BIN_DIR/alltune2-native-control.py" <<'PYSYNTAX' || fail "Python helper syntax check failed."
import sys
from pathlib import Path
for name in sys.argv[1:]:
    compile(Path(name).read_bytes(), name, 'exec')
PYSYNTAX
    log "Shell and Python syntax checks passed."
}

check_native_audio_configs_as_web_user() {
    local spec kind live
    local checker="$BIN_DIR/alltune2-native-config-check.py"
    for spec in "bmtd|$BMTD_CONFIG_FILE" "tgifd|$TGIF_CONFIG_FILE" \
        "m17d|$M17_CONFIG_FILE" "ipsc3d|$IPSC3_CONFIG_FILE"; do
        IFS='|' read -r kind live <<<"$spec"
        [[ -f "$live" && ! -L "$live" ]] || fail "Invalid $kind configuration path."
        runuser -u "$WEB_USER" -- test -r "$live" || fail "$kind configuration unreadable by $WEB_USER. Check file ownership and directory access."
        run_quiet_command "$kind audio configuration" runuser -u "$WEB_USER" -- /usr/bin/python3 "$checker" "$kind" "$live" || fail "$kind audio configuration validation failed."
    done
}

check_status_cache_runtime() {
    log "Checking status-cache runtime files..."

    [[ -f "$STATUS_CACHE_HELPER" ]] || fail "Missing status-cache helper: $STATUS_CACHE_HELPER"
    [[ -f "$STATUS_CACHE_REFRESH" ]] || fail "Missing status-cache refresh worker: $STATUS_CACHE_REFRESH"
    [[ -d "$STATUS_CACHE_DIR" ]] || fail "Missing status-cache runtime directory: $STATUS_CACHE_DIR"
    [[ -f "$STATUS_CACHE_LAUNCH" ]] || fail "Missing status-cache launch control: $STATUS_CACHE_LAUNCH"
    [[ -f "$STATUS_CACHE_LOCK" ]] || fail "Missing status-cache lock control: $STATUS_CACHE_LOCK"

    local path owner mode

    owner="$(stat -c '%U:%G' "$STATUS_CACHE_DIR" 2>/dev/null || true)"
    mode="$(stat -c '%a' "$STATUS_CACHE_DIR" 2>/dev/null || true)"
    [[ "$owner" == "$WEB_USER:$WEB_GROUP" ]] || fail "Unexpected status-cache directory owner: ${owner:-unknown}"
    [[ "${mode: -3}" == "775" ]] || fail "Unexpected status-cache directory mode: ${mode:-unknown}"

    for path in "$STATUS_CACHE_LAUNCH" "$STATUS_CACHE_LOCK"; do
        owner="$(stat -c '%U:%G' "$path" 2>/dev/null || true)"
        mode="$(stat -c '%a' "$path" 2>/dev/null || true)"
        [[ "$owner" == "$WEB_USER:$WEB_GROUP" ]] || fail "Unexpected status-cache control owner: $path (${owner:-unknown})"
        [[ "$mode" == "664" ]] || fail "Unexpected status-cache control mode: $path (${mode:-unknown})"
        sudo -u "$WEB_USER" test -w "$path" || fail "Status-cache control is not writable by $WEB_USER: $path"
    done

    sudo -u "$WEB_USER" test -w "$STATUS_CACHE_DIR" || fail "Status-cache directory is not writable by $WEB_USER: $STATUS_CACHE_DIR"

    while IFS= read -r -d '' path; do
        owner="$(stat -c '%U:%G' "$path" 2>/dev/null || true)"
        mode="$(stat -c '%a' "$path" 2>/dev/null || true)"
        [[ "$owner" == "$WEB_USER:$WEB_GROUP" ]] || fail "Unexpected status-cache JSON owner: $path (${owner:-unknown})"
        [[ "$mode" == "664" ]] || fail "Unexpected status-cache JSON mode: $path (${mode:-unknown})"
        sudo -u "$WEB_USER" test -w "$path" || fail "Status-cache JSON is not writable by $WEB_USER: $path"
    done < <(find "$STATUS_CACHE_DIR" -maxdepth 1 -type f -name '*.json' -print0)

    log "Status-cache runtime ownership and write access look correct."
}

prime_status_cache_runtime() {
    log "Priming status-cache helper records synchronously as $WEB_USER..."

    local key helper path output cached_at age
    for key in bm tgif m17 ipsc3; do
        case "$key" in
            bm)    helper="$APP_DIR/bmtd/alltune2-bmtd-helper.sh" ;;
            tgif)  helper="$APP_DIR/tgif/alltune2-tgifd-helper.sh" ;;
            m17)   helper="$APP_DIR/m17d/alltune2-m17d-helper.sh" ;;
            ipsc3) helper="$APP_DIR/ipsc3/alltune2-ipsc3d-helper.sh" ;;
        esac

        [[ -x "$helper" ]] || fail "Status-cache helper missing or not executable for $key: $helper"

        if ! output="$(sudo -u "$WEB_USER" sudo -n "$helper" status 2>&1)"; then
            fail "Status-cache helper failed for $key (private output omitted)."
        fi

        if ! printf '%s\n' "$output" | sudo -u "$WEB_USER" /usr/bin/php -r '
            require $argv[1];
            $key = $argv[2];
            $raw = stream_get_contents(STDIN);
            $decoded = json_decode(trim((string)$raw), true);
            if (!is_array($decoded) || ($decoded["ok"] ?? null) !== true
                || ($decoded["action"] ?? null) !== "status" || ($decoded["active"] ?? null) !== false
                || !is_bool($decoded["recovery_pending"] ?? null) || $decoded["recovery_pending"] === true) {
                fwrite(STDERR, "invalid helper status or pending recovery\n");
                exit(2);
            }
            exit(\App\Support\StatusHelperCache::put($key, $decoded) ? 0 : 3);
        ' "$STATUS_CACHE_HELPER" "$key"; then
            fail "Status-cache prime could not validate/write fresh cache for $key."
        fi

        path="$STATUS_CACHE_DIR/$key.json"
        [[ -f "$path" ]] || fail "Status-cache prime did not create $path"

        cached_at="$(/usr/bin/php -r '
            $v=json_decode((string)@file_get_contents($argv[1]), true);
            echo is_array($v) ? (int)($v["cached_at"] ?? 0) : 0;
        ' "$path")"
        age=$(( $(date +%s) - cached_at ))
        (( cached_at > 0 && age >= 0 && age <= 30 )) || fail "Status-cache prime is stale or invalid for $key (age=${age}s)."

        chown "$WEB_USER:$WEB_GROUP" "$path"
        chmod 0664 "$path"
    done

    check_status_cache_runtime
    log "All four status-cache helper records were primed synchronously and successfully."
}

check_tgifd_runtime_files() {
    log "Checking TGIFD runtime files..."

    [[ -x "$TGIF_BINARY" ]] || fail "TGIFD binary missing or not executable: $TGIF_BINARY"
    [[ -f "$TGIF_HELPER" ]] || fail "Missing TGIFD helper: $TGIF_HELPER"
    [[ -f "$TGIF_CONFIG_EXAMPLE" ]] || fail "Missing TGIFD config example: $TGIF_CONFIG_EXAMPLE"
    [[ -f "$TGIF_COPYRIGHT_NOTICE" ]] || fail "Missing TGIFD copyright notice: $TGIF_COPYRIGHT_NOTICE"

    log "TGIFD runtime checks passed."
}


check_bmtd_runtime_files() {
    log "Checking BMTD runtime files..."

    [[ -x "$BMTD_BINARY" ]] || fail "BMTD binary missing or not executable: $BMTD_BINARY"
    [[ -f "$BMTD_HELPER" ]] || fail "Missing BMTD helper: $BMTD_HELPER"
    [[ -f "$BMTD_CONFIG_EXAMPLE" ]] || fail "Missing BMTD config example: $BMTD_CONFIG_EXAMPLE"

    log "BMTD runtime checks passed."
}


check_m17d_runtime_files() {
    [[ -x "$M17_BINARY" ]] || fail "M17D binary missing or not executable: $M17_BINARY"
    [[ -x "$M17_HELPER" ]] || fail "Missing/executable M17D helper: $M17_HELPER"
    [[ -x "$M17_RUNNER" ]] || fail "Missing/executable M17D runner: $M17_RUNNER"
    [[ -f "$M17_CONFIG_EXAMPLE" ]] || fail "Missing M17D config example: $M17_CONFIG_EXAMPLE"
    [[ -f "$M17_COPYRIGHT_NOTICE" ]] || fail "Missing M17D copyright notice: $M17_COPYRIGHT_NOTICE"
}

check_ipsc3d_runtime_files() {
    [[ -x "$IPSC3_BINARY" ]] || fail "IPSC3D binary missing or not executable: $IPSC3_BINARY"
    [[ -x "$IPSC3_HELPER" ]] || fail "Missing/executable IPSC3D helper: $IPSC3_HELPER"
    [[ -f "$IPSC3_CONFIG_EXAMPLE" ]] || fail "Missing IPSC3D config example: $IPSC3_CONFIG_EXAMPLE"
    [[ -f "$IPSC3_COPYRIGHT_NOTICE" ]] || fail "Missing IPSC3D copyright notice: $IPSC3_COPYRIGHT_NOTICE"
}

check_config_content() {
    log "Checking config.ini keys..."

    local required_keys=(
        "MYNODE"
        "DVSWITCH_NODE"
        "BM_SelfcarePassword"
        "TGIF_HotspotSecurityKey"
    )

    local missing=0
    local key

    for key in "${required_keys[@]}"; do
        if ! grep -qE "^[[:space:]]*${key}[[:space:]]*=" "$CONFIG_FILE"; then
            warn "Missing config key in $CONFIG_FILE: $key"
            missing=1
        fi
    done

    if [[ "$missing" -eq 0 ]]; then
        log "Required config keys appear present."
    else
        fail "config.ini is missing one or more required keys."
    fi
}

warn_if_placeholder_values_remain() {
    log "Checking for placeholder values..."

    local placeholders_regex='YOUR NODE|YOUR DVSWITCH NODE|CHANGE_ME|YOUR_REAL_PASSWORD|YOUR_REAL_KEY|YOUR PASSWORD|YOUR KEY'

    if grep -Eq "$placeholders_regex" "$CONFIG_FILE"; then
        quiet_detail "config.ini still contains placeholder values. Review before first use."
    fi

    if grep -Eq "$placeholders_regex" "$TGIF_CONFIG_FILE"; then
        quiet_detail "tgifd.ini still contains placeholder values. TGIFD may not work until it is reviewed."
    fi

    if grep -Eq "$placeholders_regex" "$BMTD_CONFIG_FILE"; then
        quiet_detail "bmtd.ini still contains placeholder values. BMTD may not work until it is reviewed."
    fi

    if grep -Eq 'YOUR|CHANGE_ME|PLACEHOLDER|000000000' "$M17_CONFIG_FILE"; then
        quiet_detail "m17d.ini still contains placeholder values. M17D will need review before first use."
    fi

    if grep -Eq 'YOUR|CHANGE_ME|PLACEHOLDER|000000000' "$IPSC3_CONFIG_FILE"; then
        quiet_detail "ipsc3d.ini still contains placeholder values. IPSC3D will need review before first use."
    fi

    if ! grep -Eq 'MYNODE[[:space:]]*=' "$CONFIG_FILE"; then
        warn "config.ini does not define MYNODE."
    fi

    if ! grep -Eq 'DVSWITCH_NODE[[:space:]]*=' "$CONFIG_FILE"; then
        warn "config.ini does not define DVSWITCH_NODE."
    fi
}

check_external_config_hints() {
    log "Checking external system config hints..."

    if ! grep -qE '^[[:space:]]*gatewayDmrId[[:space:]]*=' "$ANALOG_BRIDGE_INI"; then
        quiet_detail "Analog_Bridge.ini does not contain gatewayDmrId. Local TG generation may fail."
    fi

    if ! grep -qE '^[[:space:]]*txTg[[:space:]]*=' "$ANALOG_BRIDGE_INI"; then
        quiet_detail "Analog_Bridge.ini does not contain txTg. Local TG fallback may fail."
    fi

    if ! grep -qE '^[[:space:]]*BMPassword[[:space:]]*=' "$DVSWITCH_INI"; then
        quiet_detail "DVSwitch.ini does not contain BMPassword. BM receive mode may not work."
    fi

    quiet_detail "TGIFD reminder: if TGIF does not connect, review $TGIF_CONFIG_FILE and the configured native control/USRP settings."
}


logrotate_external_owners() {
    local target_file="$1"
    local log_path="$2"
    local owner=""
    local target_real=""
    local owner_real=""

    target_real="$(readlink -f "$target_file" 2>/dev/null || printf '%s' "$target_file")"

    while IFS= read -r owner; do
        [[ -n "$owner" ]] || continue
        owner_real="$(readlink -f "$owner" 2>/dev/null || printf '%s' "$owner")"
        if [[ "$owner_real" != "$target_real" ]]; then
            printf '%s\n' "$owner"
        fi
    done < <(grep -RIlF -- "$log_path" /etc/logrotate.conf /etc/logrotate.d 2>/dev/null || true)
}

ensure_log_file_if_missing() {
    local file="$1"

    if [[ ! -e "$file" ]]; then
        touch "$file"
        quiet_detail "Created missing log file: $file"
    else
        quiet_detail "Existing log file preserved: $file"
    fi

    chmod 0664 "$file"
    chown "$WEB_USER":"$WEB_GROUP" "$file"
    quiet_detail "Runtime log file permissions ready: $file"
}

install_logrotate_rule_without_duplicates() {
    local target_file="$1"
    local rule_body="$2"
    shift 2

    local requested_paths=("$@")
    local managed_paths=()
    local log_path=""
    local owners=""
    local conflict=0

    for log_path in "${requested_paths[@]}"; do
        owners="$(logrotate_external_owners "$target_file" "$log_path" || true)"
        if [[ -n "$owners" ]]; then
            conflict=1
            quiet_detail "Existing logrotate rule already manages $log_path. Preserving existing owner(s): $(echo "$owners" | paste -sd ',' -)"
        else
            managed_paths+=("$log_path")
        fi
    done

    # If another/manual rule owns some paths, AllTune2 must not duplicate them.
    # If no paths remain for this AllTune2 file, remove only the AllTune2-owned file.
    if [[ "$conflict" -eq 1 ]]; then
        if [[ "${#managed_paths[@]}" -eq 0 ]]; then
            if [[ -f "$target_file" ]]; then
                rm -f -- "$target_file"
                quiet_detail "Removed AllTune2 logrotate file to avoid duplicate log ownership: $target_file"
            fi
            return 0
        fi

        {
            printf '%s {\n' "${managed_paths[*]}"
            printf '%s\n' "$rule_body"
            printf '}\n'
        } > "$target_file"

        chmod 0644 "$target_file"
        chown root:root "$target_file"
        quiet_detail "Adjusted AllTune2 logrotate file to avoid duplicate log ownership: $target_file"
        return 0
    fi

    # If AllTune2 already owns the file and no external duplicate exists,
    # preserve it. Users may have changed policy values such as rotate/compress.
    if [[ -f "$target_file" ]]; then
        chmod 0644 "$target_file"
        chown root:root "$target_file"
        quiet_detail "Existing AllTune2 logrotate file preserved: $target_file"
        return 0
    fi

    {
        printf '%s {\n' "${requested_paths[*]}"
        printf '%s\n' "$rule_body"
        printf '}\n'
    } > "$target_file"

    chmod 0644 "$target_file"
    chown root:root "$target_file"
    quiet_detail "Installed new AllTune2 logrotate file: $target_file"
}



normalize_tgifd_log_path() {
    local current_tgifd_log_path=""

    mkdir -p "$LOGS_DIR"

    # Keep TGIFD on the current AllTune2 log path for fresh installs and updates.
    if [[ -f "$TGIF_CONFIG_FILE" ]]; then
        current_tgifd_log_path="$(grep -E '^[[:space:]]*log_file[[:space:]]*=' "$TGIF_CONFIG_FILE" 2>/dev/null | tail -n 1 | sed -E 's/^[^=]+=//; s/^[[:space:]]*//; s/[[:space:]]*$//; s/^"//; s/"$//' || true)"
        if [[ "$current_tgifd_log_path" == "./tgifd.log" || "$current_tgifd_log_path" == "$TGIF_DIR/tgifd.log" || "$current_tgifd_log_path" == "/var/www/html/alltune2/tgif/tgifd.log" ]]; then
            sed -i "s|^[[:space:]]*log_file[[:space:]]*=.*|log_file=$TGIF_LOG_FILE|" "$TGIF_CONFIG_FILE"
        fi
    fi

    # If an older AllTune2 logrotate rule points at old TGIFD paths, remove only
    # the stale rule. The normal logrotate installer below recreates the current rule.
    if [[ -f "$TGIF_LOGROTATE_FILE" ]] && grep -Eq 'tgifd-helper\.log|/var/www/html/alltune2/tgif/tgifd\.log' "$TGIF_LOGROTATE_FILE"; then
        rm -f "$TGIF_LOGROTATE_FILE" >/dev/null 2>&1 || true
    fi
}

create_or_update_logrotate_files() {
    log "Ensuring AllTune2 log rotation exists without overwriting existing user rules..."

    [[ "$INTEGRATION_ACTIVE" == 1 ]] || fail "Logrotate changes require a protected integration snapshot."

    mkdir -p "$LOGS_DIR" "$TGIF_DIR"

    # Current logs are $LOGS_DIR/bmtd.log and $LOGS_DIR/tgifd.log.

    ensure_log_file_if_missing "$BMTD_LOG_FILE"
    ensure_log_file_if_missing "$TGIF_LOG_FILE"
    ensure_log_file_if_missing "$M17_LOG_FILE"
    ensure_log_file_if_missing "$IPSC3_LOG_FILE"
    normalize_tgifd_log_path

    local default_one_day_rule
    default_one_day_rule='    daily
    rotate 1
    maxage 1
    missingok
    notifempty
    nocompress
    copytruncate
    su root root'

    install_logrotate_rule_without_duplicates "$BMTD_LOGROTATE_FILE" "$default_one_day_rule" \
        "$BMTD_LOG_FILE"

    install_logrotate_rule_without_duplicates "$TGIF_LOGROTATE_FILE" "$default_one_day_rule" \
        "$TGIF_LOG_FILE"

    install_logrotate_rule_without_duplicates "$M17_LOGROTATE_FILE" "$default_one_day_rule" \
        "$M17_LOG_FILE"

    install_logrotate_rule_without_duplicates "$IPSC3_LOGROTATE_FILE" "$default_one_day_rule" \
        "$IPSC3_LOG_FILE"

    log "AllTune2 logrotate checks completed. Existing user/system rules were preserved."
}


create_or_update_apache_security_conf() {
    log "Ensuring Apache security hardening exists..."

    [[ "$INTEGRATION_ACTIVE" == 1 ]] || fail "Apache changes require a protected integration snapshot."

    mkdir -p "$APACHE_CONFIG_ROOT/conf-available"

    cat > "$APACHE_SECURITY_CONF_FILE" <<EOF
# AllTune2 security hardening
# Blocks direct web access to local config, runtime, helper, git, log, and data files.
# PHP can still read these files locally from the filesystem.

<Directory "$APP_DIR">
    Options -Indexes

    <FilesMatch "(^\.|^VERSION$|^README\.md$|^tree\.txt$|\.ini(\.example)?$|\.cfg(\.example)?$|\.json$|\.log$|\.bak$|\.pid$|\.state$|\.out$|\.lock$|\.db$|\.sqlite$|\.env$|\.yml$|\.yaml$|\.sh$|\.py$|composer\.(json|lock)$)">
        Require all denied
    </FilesMatch>
</Directory>

<DirectoryMatch "^$APP_DIR/(\.git|app|bin|data|docs|logs|run|tools|tgif|bmtd|m17d|ipsc3)(/|$)">
    Require all denied
</DirectoryMatch>
EOF

    chmod 0644 "$APACHE_SECURITY_CONF_FILE"
    chown root:root "$APACHE_SECURITY_CONF_FILE"

    a2enconf "$APACHE_SECURITY_CONF_NAME" >/dev/null || fail "Failed to enable Apache security conf: $APACHE_SECURITY_CONF_NAME"
    [[ "$(readlink -f -- "$APACHE_CONFIG_ROOT/conf-enabled/$APACHE_SECURITY_CONF_NAME.conf")" == "$APACHE_SECURITY_CONF_FILE" ]] || fail "Apache security configuration enablement mismatch."

    log "Installed Apache security conf: $APACHE_SECURITY_CONF_FILE"
}

create_or_update_apache_accesslog_filter() {
    log "Ensuring Apache access log filter exists for AllTune2 polling URLs..."

    [[ "$INTEGRATION_ACTIVE" == 1 ]] || fail "Apache changes require a protected integration snapshot."
    [[ -d "$APACHE_CONFIG_ROOT/sites-available" && -d "$APACHE_CONFIG_ROOT/sites-enabled" ]] || fail "Apache site directories are missing."

    local polling_conf_name="alltune2-polling"
    local polling_conf_file="$APACHE_CONFIG_ROOT/conf-available/${polling_conf_name}.conf"

    mkdir -p "$APACHE_CONFIG_ROOT/conf-available"

    cat > "$polling_conf_file" <<'EOF'
# AllTune2 polling marker for Apache access-log suppression.
# Requests are still served normally; this only marks high-frequency polling requests.
SetEnvIf Request_URI "^/alltune2/(api/status\.php|public/alltune2_ribbon_bar\.php)$" dontlog_app_polling=1
EOF

    chmod 0644 "$polling_conf_file"
    chown root:root "$polling_conf_file"

    a2enconf "$polling_conf_name" >/dev/null || fail "Failed to enable Apache polling conf: $polling_conf_name"
    [[ "$(readlink -f -- "$APACHE_CONFIG_ROOT/conf-enabled/$polling_conf_name.conf")" == "$polling_conf_file" ]] || fail "Apache polling configuration enablement mismatch."
    local patch_output
    if ! patch_output="$(python3 - "$APACHE_CONFIG_ROOT" <<'PYAPACHE'
import pathlib
import re
import sys

config_root = pathlib.Path(sys.argv[1])

# Each application marks only its own polling requests in conf-enabled.
# This shared CustomLog hook suppresses normal polling, and can also preserve
# HTTP error logging for applications that use dontlog_app_polling_200.
generic_expr_line = 'CustomLog ${APACHE_LOG_DIR}/access.log combined "expr=!(reqenv(\'dontlog_app_polling\') == \'1\' || (reqenv(\'dontlog_app_polling_200\') == \'1\' && %{REQUEST_STATUS} == 200))"'

# Exact legacy AllTune2-only expression used by earlier installers.
old_expr_line = 'CustomLog ${APACHE_LOG_DIR}/access.log combined "expr=!(%{REQUEST_URI} =~ m#^/alltune2/(api/status\\.php|public/alltune2_ribbon_bar\\.php)#)"'

plain_customlog_re = re.compile(r'^(\s*)CustomLog\s+\$\{APACHE_LOG_DIR\}/access\.log\s+combined\s*$')
old_env_customlog_re = re.compile(r'^(\s*)CustomLog\s+\$\{APACHE_LOG_DIR\}/access\.log\s+combined\s+env=!dontlog_alltune2_polling\s*$')

def replacement_for_line(line: str):
    raw = line.rstrip('\r\n')
    stripped = raw.strip()
    indent = raw[:len(raw) - len(raw.lstrip())]

    if stripped == generic_expr_line:
        return None

    if stripped == old_expr_line:
        return indent + generic_expr_line

    old_env_match = old_env_customlog_re.match(raw)
    if old_env_match:
        return old_env_match.group(1) + generic_expr_line

    plain_match = plain_customlog_re.match(raw)
    if plain_match:
        return plain_match.group(1) + generic_expr_line

    return None

site_available = config_root / 'sites-available'
site_enabled = config_root / 'sites-enabled'

candidate_paths = [
    site_available / '000-default.conf',
    site_available / 'default-ssl.conf',
]

if site_enabled.exists():
    for item in site_enabled.glob('*.conf'):
        try:
            candidate_paths.append(item.resolve())
        except Exception:
            continue

seen = set()
paths = []
for path in candidate_paths:
    if not path.exists():
        continue
    path = path.resolve(strict=True)
    if path.parent not in (site_available, site_enabled):
        raise RuntimeError(f'Unexpected Apache site target: {path}')
    key = str(path)
    if key in seen:
        continue
    seen.add(key)
    if path.exists() and path.is_file():
        paths.append(path)

changed = []
skipped = []

for path in paths:
    try:
        text = path.read_text()
    except Exception as exc:
        raise RuntimeError(f'Could not read Apache site: {path}') from exc

    lines = text.splitlines(keepends=True)
    new_lines = []
    file_changed = False

    for line in lines:
        if 'CustomLog' in line and 'access.log' in line:
            if line.rstrip('\r\n').strip() == generic_expr_line:
                new_lines.append(line)
                continue

            replacement = replacement_for_line(line)
            if replacement is not None:
                ending = '\n' if line.endswith('\n') else ''
                new_lines.append(replacement + ending)
                file_changed = True
                continue

            if 'expr=' in line or ' env=' in line:
                skipped.append(f'{path}: existing custom/combined CustomLog preserved')
            else:
                skipped.append(f'{path}: CustomLog access.log format not recognized; left unchanged')

        new_lines.append(line)

    if not file_changed:
        continue

    path.write_text(''.join(new_lines))
    changed.append(str(path))

for item in skipped:
    print(f'SKIPPED {item}')
for item in changed:
    print(f'CHANGED {item}')
if not changed:
    print('NO_CHANGES')
PYAPACHE
)"; then
        fail "Apache access log filter helper failed."
    fi
    while IFS= read -r line; do
        quiet_detail "$line"
    done <<< "$patch_output"
    log "Installed AllTune2 polling marker; recognized access log rules updated."
}


check_web_user_sudo_command() {
    local description="$1"
    shift

    if sudo -u "$WEB_USER" sudo -n "$@" >/dev/null 2>&1; then
        log "Web-user sudo check passed: $description"
    else
        fail "Web-user sudo check failed for $description. Command: sudo -u $WEB_USER sudo -n $*"
    fi
}

check_web_user_sudo_allowed() {
    local description="$1"
    shift

    if sudo -u "$WEB_USER" sudo -n -l "$@" >/dev/null 2>&1; then
        log "Web-user sudo permission check passed: $description"
    else
        fail "Web-user sudo permission check failed for $description. Command: sudo -u $WEB_USER sudo -n -l $*"
    fi
}

check_sudoers_requirement() {
    log "Checking installed sudoers files..."

    grep -qF "$EXPECTED_ASTERISK_SUDOERS_RULE" "$ASTERISK_SUDOERS_FILE"         || fail "Expected Asterisk sudoers rule not found in $ASTERISK_SUDOERS_FILE"

    grep -qF "$EXPECTED_BMTD_HELPER_SUDOERS_RULE" "$BMTD_HELPER_SUDOERS_FILE"         || fail "Expected BMTD sudoers rule not found in $BMTD_HELPER_SUDOERS_FILE"

    grep -qF "$EXPECTED_TGIF_HELPER_SUDOERS_RULE" "$TGIF_HELPER_SUDOERS_FILE"         || fail "Expected TGIF helper sudoers rule not found in $TGIF_HELPER_SUDOERS_FILE"
    grep -qF "$EXPECTED_M17_HELPER_SUDOERS_RULE" "$M17_HELPER_SUDOERS_FILE"           || fail "Expected M17D helper sudoers rule not found in $M17_HELPER_SUDOERS_FILE"
    grep -qF "$EXPECTED_IPSC3_HELPER_SUDOERS_RULE" "$IPSC3_HELPER_SUDOERS_FILE"       || fail "Expected IPSC3D helper sudoers rule not found in $IPSC3_HELPER_SUDOERS_FILE"

    grep -qF "$EXPECTED_MMDVM_BRIDGE_SUDOERS_RULE" "$MMDVM_BRIDGE_SUDOERS_FILE"         || fail "Expected MMDVM_Bridge sudoers rule not found in $MMDVM_BRIDGE_SUDOERS_FILE"

    grep -qF "$EXPECTED_ASTERISK_SERVICE_SUDOERS_RULE" "$ASTERISK_SERVICE_SUDOERS_FILE"         || fail "Expected Asterisk service sudoers rule not found in $ASTERISK_SERVICE_SUDOERS_FILE"

    grep -qF "$EXPECTED_YSFGATEWAY_SUDOERS_RULE" "$YSFGATEWAY_SUDOERS_FILE"         || fail "Expected YSFGateway sudoers rule not found in $YSFGATEWAY_SUDOERS_FILE"

    visudo -cf "$ASTERISK_SUDOERS_FILE" >/dev/null || fail "Sudoers file failed validation: $ASTERISK_SUDOERS_FILE"
    visudo -cf "$BMTD_HELPER_SUDOERS_FILE" >/dev/null || fail "Sudoers file failed validation: $BMTD_HELPER_SUDOERS_FILE"
    visudo -cf "$TGIF_HELPER_SUDOERS_FILE" >/dev/null || fail "Sudoers file failed validation: $TGIF_HELPER_SUDOERS_FILE"
    visudo -cf "$M17_HELPER_SUDOERS_FILE" >/dev/null || fail "Sudoers file failed validation: $M17_HELPER_SUDOERS_FILE"
    visudo -cf "$IPSC3_HELPER_SUDOERS_FILE" >/dev/null || fail "Sudoers file failed validation: $IPSC3_HELPER_SUDOERS_FILE"
    visudo -cf "$MMDVM_BRIDGE_SUDOERS_FILE" >/dev/null || fail "Sudoers file failed validation: $MMDVM_BRIDGE_SUDOERS_FILE"
    visudo -cf "$ASTERISK_SERVICE_SUDOERS_FILE" >/dev/null || fail "Sudoers file failed validation: $ASTERISK_SERVICE_SUDOERS_FILE"
    visudo -cf "$YSFGATEWAY_SUDOERS_FILE" >/dev/null || fail "Sudoers file failed validation: $YSFGATEWAY_SUDOERS_FILE"

    check_web_user_sudo_allowed "Asterisk CLI permission" "$ASTERISK_BIN"
    check_web_user_sudo_allowed "BMTD helper permission" "$BMTD_HELPER"
    check_web_user_sudo_allowed "TGIFD helper permission" "$TGIF_HELPER"
    check_web_user_sudo_allowed "M17D helper permission" "$M17_HELPER"
    check_web_user_sudo_allowed "IPSC3D helper permission" "$IPSC3_HELPER"
    check_web_user_sudo_allowed "MMDVM_Bridge start" "$SYSTEMCTL_BIN" start mmdvm_bridge.service
    check_web_user_sudo_allowed "YSFGateway start" "$SYSTEMCTL_BIN" start ysfgateway.service
    check_web_user_sudo_allowed "YSFGateway stop" "$SYSTEMCTL_BIN" stop ysfgateway.service
    check_web_user_sudo_allowed "Asterisk service restart permission" "$SYSTEMCTL_BIN" restart asterisk.service


    log "Installed sudoers files look correct, MMDVM_Bridge/YSFGateway control is available, and web-user sudo checks passed."
}

check_status_endpoint_cli() {
    log "Checking status endpoint through CLI as $WEB_USER..."

    local output_file
    output_file="$(mktemp)" || fail "Unable to create temporary status-endpoint validation file."

    if ! sudo -u "$WEB_USER" /usr/bin/php "$APP_DIR/api/status.php" >"$output_file" 2>/dev/null; then
        rm -f "$output_file"
        fail "api/status.php returned a non-zero status as $WEB_USER."
    fi

    if ! /usr/bin/php -r '
        $raw = file_get_contents($argv[1]);
        $v = json_decode($raw, true);
        exit(is_array($v) && ($v["ok"] ?? null) === true && is_array($v["system"] ?? null) ? 0 : 1);
    ' "$output_file"; then
        rm -f "$output_file"
        fail "api/status.php did not return a successful status response as $WEB_USER."
    fi

    rm -f "$output_file"
    log "CLI execution of api/status.php as $WEB_USER returned valid JSON."
}

helper_status_output_has_action_status() {
    local output="${1:-}"
    [[ "$output" =~ \"action\"[[:space:]]*:[[:space:]]*\"status\" ]]
}

check_tgif_helper_cli() {
    log "Checking TGIFD helper through CLI as root and web user..."

    local output
    if output="$(sudo "$TGIF_HELPER" status 2>&1)"; then
        if helper_status_output_has_action_status "$output"; then
            log "TGIFD helper root CLI status check returned JSON."
        else
            quiet_detail "TGIFD helper root CLI status check returned unexpected output."
            quiet_detail "Helper response omitted to protect private settings."
        fi
    else
        quiet_detail "TGIFD helper root CLI status check returned a non-zero status."
        quiet_detail "Helper response omitted to protect private settings."
    fi

    if output="$(sudo -u "$WEB_USER" sudo -n "$TGIF_HELPER" status 2>&1)"; then
        if helper_status_output_has_action_status "$output"; then
            log "TGIFD helper web-user sudo status check returned JSON."
        else
            fail "TGIFD helper web-user sudo check returned unexpected output (private content omitted)."
        fi
    else
        fail "TGIFD helper web-user sudo check failed. Verify $TGIF_HELPER_SUDOERS_FILE. Output omitted to protect private settings."
    fi
}


check_bmtd_helper_cli() {
    log "Checking BMTD helper through CLI as root and web user..."

    local output
    if output="$(sudo "$BMTD_HELPER" status 2>&1)"; then
        if helper_status_output_has_action_status "$output"; then
            log "BMTD helper root CLI status check returned JSON."
        else
            quiet_detail "BMTD helper root CLI status check returned unexpected output."
            quiet_detail "Helper response omitted to protect private settings."
        fi
    else
        quiet_detail "BMTD helper root CLI status check returned a non-zero status."
        quiet_detail "Helper response omitted to protect private settings."
    fi

    if output="$(sudo -u "$WEB_USER" sudo -n "$BMTD_HELPER" status 2>&1)"; then
        if helper_status_output_has_action_status "$output"; then
            log "BMTD helper web-user sudo status check returned JSON."
        else
            fail "BMTD helper web-user sudo check returned unexpected output (private content omitted)."
        fi
    else
        fail "BMTD helper web-user sudo check failed. Verify $BMTD_HELPER_SUDOERS_FILE. Output omitted to protect private settings."
    fi
}


check_native_helper_cli() {
    local label="$1" helper="$2" sudoers_file="$3" placeholders="$4"
    local output=""
    if [[ "$placeholders" == "1" ]]; then
        quiet_detail "$label helper runtime status check skipped because its new private config still contains placeholders."
        return 0
    fi
    if output="$(sudo "$helper" status 2>&1)"; then
        helper_status_output_has_action_status "$output" || quiet_detail "$label root helper status returned non-standard output (private content omitted)."
    else
        quiet_detail "$label root helper status returned non-zero (private content omitted)."
    fi
    if output="$(sudo -u "$WEB_USER" sudo -n "$helper" status 2>&1)"; then
        helper_status_output_has_action_status "$output" || fail "$label helper web-user sudo check returned unexpected output (private content omitted)."
    else
        fail "$label helper web-user sudo check failed. Verify $sudoers_file. Output omitted to protect private settings."
    fi
}

check_m17_helper_cli() { check_native_helper_cli M17D "$M17_HELPER" "$M17_HELPER_SUDOERS_FILE" "$M17_CONFIG_HAS_PLACEHOLDERS"; }
check_ipsc3_helper_cli() { check_native_helper_cli IPSC3D "$IPSC3_HELPER" "$IPSC3_HELPER_SUDOERS_FILE" "$IPSC3_CONFIG_HAS_PLACEHOLDERS"; }

detect_lan_ip() {
    local ip=""
    if command -v ip >/dev/null 2>&1; then
        ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}' || true)"
    fi
    if [[ -z "$ip" ]]; then
        ip="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
    fi
    printf '%s\n' "$ip"
}

show_summary() {
    local version="unknown"
    local web_login="Disabled"
    local apache_security="Not installed"
    local auth_enabled=""
    local auth_hash=""
    local lan_ip=""

    if [[ -f "$VERSION_FILE" ]]; then
        version="$(tr -d '
' < "$VERSION_FILE")"
    fi

    if [[ -f "$CONFIG_FILE" ]]; then
        auth_enabled="$(grep -E '^[[:space:]]*ALLTUNE2_AUTH_ENABLED[[:space:]]*=' "$CONFIG_FILE" 2>/dev/null | tail -n 1 | sed -E 's/^[^=]+=//; s/[[:space:]]//g; s/"//g' || true)"
        auth_hash="$(grep -E '^[[:space:]]*ALLTUNE2_ADMIN_PASSWORD_HASH[[:space:]]*=' "$CONFIG_FILE" 2>/dev/null | tail -n 1 | sed -E 's/^[^=]+=//; s/^[[:space:]]*//; s/[[:space:]]*$//; s/^"//; s/"$//' || true)"

        if [[ "$auth_enabled" == "1" && -n "$auth_hash" ]]; then
            web_login="Enabled"
        fi
    fi

    if [[ -f "$APACHE_SECURITY_CONF_FILE" ]]; then
        apache_security="Installed"
    fi

    echo
    echo "========================================"
    echo "[OK] $APP_NAME setup completed successfully."
    echo "========================================"
    echo "Version:         ${version}"
    echo "Dashboard:       /alltune2/public/"
    echo "Install path:    $APP_DIR"
    echo "Config:          $CONFIG_FILE"
    echo "Favorites:       $FAVORITES_FILE"
    echo "Web login:       $web_login"
    echo "Apache security: $apache_security"
    echo "BM backend:      BMTD"
    echo "TGIF backend:    TGIFD"
    echo "M17 backend:     M17D"
    echo "IPSC3 backend:   IPSC3D"
    if [[ "$INSTALLER_MODE" != "verbose" ]]; then
        echo "Installer log:   $QUIET_COMMAND_LOG"
    fi
    if [[ "${BMTD_CONFIG_HAS_PLACEHOLDERS:-0}" == "1" ]]; then
        echo "BMTD config:     Review before first BM connect ($BMTD_CONFIG_FILE)"
    else
        echo "BMTD config:     Checked"
    fi
    if [[ "${TGIFD_CONFIG_HAS_PLACEHOLDERS:-0}" == "1" ]]; then
        echo "TGIFD config:    Review before first TGIF connect ($TGIF_CONFIG_FILE)"
    else
        echo "TGIFD config:    Checked"
    fi
    if [[ "${M17_CONFIG_HAS_PLACEHOLDERS:-0}" == "1" ]]; then
        echo "M17D config:     Review before first M17 connect ($M17_CONFIG_FILE)"
    else
        echo "M17D config:     Checked"
    fi
    if [[ "${IPSC3_CONFIG_HAS_PLACEHOLDERS:-0}" == "1" ]]; then
        echo "IPSC3D config:   Review before first IPSC3 connect ($IPSC3_CONFIG_FILE)"
    else
        echo "IPSC3D config:   Checked"
    fi
    echo

    echo "Notes:"
    echo "- Existing config.ini, favorites.txt, and web login settings are preserved."
    echo "- New installs should review config files if placeholders are shown above."
    lan_ip="$(detect_lan_ip)"
    if [[ -n "$lan_ip" ]]; then
        echo "Open in your browser: http://${lan_ip}/alltune2/public/"
    else
        echo "Open in your browser: /alltune2/public/"
    fi
    echo "Set or change the AllTune2 web password with:"
    echo "sudo /var/www/html/alltune2/setup_alltune2.sh --set-admin-password"
    echo
}

main() {
    require_root
    require_app_dir
    [[ ! -L /run/lock/alltune2-maintenance.lock ]] || fail "Unexpected maintenance lock symlink."
    exec 7>>/run/lock/alltune2-maintenance.lock
    flock -n 7 || fail "Another AllTune2 setup or uninstall is running."
    validate_installer_mode
    init_quiet_command_log

    if [[ "$AUTH_ACTION" != "normal" ]]; then
        check_auth_runtime_tools
        check_web_user
        [[ -f "$CONFIG_FILE" && ! -L "$CONFIG_FILE" ]] || fail "Run normal setup before changing web login settings."
        [[ -f "$TOOLS_DIR/alltune2_set_admin_password.php" && ! -L "$TOOLS_DIR/alltune2_set_admin_password.php" ]] || fail "Password utility missing."
        if [[ "$AUTH_ACTION" == "set-password" ]]; then
            run_auth_password_setup
        else
            run_auth_disable
        fi
        exit 0
    fi

    require_debian_13

    echo
    echo "Please wait while AllTune2 installs. This may take some time."
    echo

    step "Checking release checkout before system changes..."
    check_required_repo_files

    step "Verifying idle native backends before setup..."
    require_idle_native_backends

    step "Installing/checking minimum runtime prerequisites..."
    install_minimum_packages_if_possible
    check_runtime_tools
    check_web_user
    select_backend_binaries_for_arch

    step "Checking repo and system dependencies..."
    check_dvswitch_dependencies
    check_bmtd_helper_local_paths

    step "Checking native backend binaries..."
    validate_release_binaries
    check_php_syntax
    check_shell_syntax
    check_existing_backend_configs
    check_system_integration_baseline
    prepare_bmtd_binary
    prepare_tgifd_binary
    prepare_m17d_binary
    prepare_ipsc3d_binary

    require_idle_native_backends
    step "Preparing application files..."
    make_dirs
    create_config_example
    create_config_if_missing
    sync_new_main_config_from_system_if_safe
    require_idle_native_backends
    ensure_auth_config_defaults
    create_favorites_if_missing

    step "Preparing BMTD configuration..."
    create_bmtd_config_example_if_missing
    create_bmtd_config_if_missing
    sync_bmtd_config_from_system_if_safe

    step "Preparing TGIFD configuration..."
    create_tgifd_config_example_if_missing
    create_tgifd_config_if_missing
    sync_tgifd_config_from_system_if_safe

    step "Preparing M17D/IPSC3D configuration..."
    create_m17d_config_example_if_missing
    create_m17d_config_if_missing
    sync_m17d_config_from_system_if_safe
    create_ipsc3d_config_example_if_missing
    create_ipsc3d_config_if_missing
    sync_ipsc3d_config_from_system_if_safe

    require_idle_native_backends

    step "Migrating native backend configs when required..."
    migrate_backend_configs_if_needed

    step "Applying permissions and sudoers..."
    set_permissions
    check_native_audio_configs_as_web_user
    # Initialize a new record only under the existing API authority, after
    # disconnected-state checks. Preserve existing verified idle records.
    require_idle_native_backends
    runuser -u "$WEB_USER" -- php -r '
        require $argv[1];
        $c = "App\\Support\\LifecycleAuthority";
        if (!$c::acquire(0.0, $argv[2])) exit(1);
        try {
            $route = $c::legacyRoute();
            if ($route === null && !$c::writeLegacyRoute("idle")) exit(1);
            if ($route !== null && $route["phase"] !== "idle") exit(1);
        } finally { $c::release(); }
    ' "$APP_CODE_DIR/Support/LifecycleAuthority.php" "$RUN_DIR" || fail "Cannot initialize verified idle legacy route state."
    integration_snapshot_begin
    trap 'integration_exit $?' EXIT
    create_or_update_sudoers_files
    create_or_update_logrotate_files
    create_or_update_apache_security_conf
    create_or_update_apache_accesslog_filter
    validate_system_integration

    step "Running installer self-checks..."
    check_php_syntax
    check_shell_syntax
    check_status_cache_runtime
    check_bmtd_runtime_files
    check_bmtd_binary
    check_tgifd_runtime_files
    check_tgifd_binary
    check_m17d_runtime_files
    check_ipsc3d_runtime_files
    check_config_content
    check_bmtd_config_content
    check_tgifd_config_content
    check_m17d_config_content
    check_ipsc3d_config_content
    warn_if_placeholder_values_remain
    check_external_config_hints
    check_sudoers_requirement
    prime_status_cache_runtime
    check_status_endpoint_cli
    check_bmtd_helper_cli
    check_tgif_helper_cli
    check_m17_helper_cli
    check_ipsc3_helper_cli

    integration_snapshot_commit
    SETUP_COMPLETED=1
    show_summary
}

main "$@"
