#!/usr/bin/env python3
"""Private helper for exact executable discovery and PID-safe retirement."""
import os
import configparser
import json
import stat
import re
import secrets
import subprocess
from pathlib import Path
import select
import signal
import sys


def matches(pid, executable):
    try:
        return os.readlink(f'/proc/{pid}/exe').removesuffix(' (deleted)') == executable
    except (FileNotFoundError, ProcessLookupError):
        return False
    except PermissionError:
        # These helpers launch the daemons as their own UID (root in ASL3).
        # A different UID can be hidden by ptrace policy; an unobservable
        # process of our own UID must fail the observation.
        try:
            if os.stat(f'/proc/{pid}').st_uid != os.geteuid():
                return False
        except FileNotFoundError:
            return False
        raise


def matching_pids(executable):
    return sorted(int(p) for p in os.listdir('/proc')
                  if p.isdecimal() and matches(int(p), executable))


# Read-only transition inventory. One /proc pass replaces four full helper
# status calls on idle backends. Include both architecture names; an alternate
# or duplicate executable is an ambiguous owner, not verified idle.
BACKENDS = {
    "BM": ("bmtd", "bmtd", "bmtdamd", "bmtd_running"),
    "TGIF": ("tgif", "tgifd", "tgifdamd", "tgif_running"),
    "IPSC3": ("ipsc3", "ipsc3d-arm64", "ipsc3d-amd64", "ipsc3d_running"),
    "M17": ("m17d", "m17d-arm64", "m17amd64", "running"),
}
STATE_NAMES = {"BM": "bmtd", "TGIF": "tgifd", "IPSC3": "ipsc3d", "M17": "m17d"}
SERVICE_RUNNING = {"active", "activating", "deactivating", "reloading", "refreshing"}


def recovery_marker(path):
    try:
        meta = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(meta.st_mode):
        raise ValueError("Nonregular native recovery marker")
    return True


def process_paths():
    for entry in os.listdir('/proc'):
        if not entry.isdecimal():
            continue
        try:
            executable = os.readlink(f'/proc/{entry}/exe').removesuffix(' (deleted)')
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError:
            try:
                if os.stat(f'/proc/{entry}').st_uid != os.geteuid():
                    continue
            except FileNotFoundError:
                continue
            raise
        yield int(entry), executable


def parse_m17_unit_state(output):
    rows = [line.split() for line in output.splitlines() if line.strip()]
    if not rows:
        return 'inactive'  # no transient unit, not an observation error
    if len(rows) != 1 or len(rows[0]) < 4 or rows[0][0] != 'alltune2-m17d.service':
        raise ValueError('Ambiguous M17 service observation')
    state = rows[0][2]
    if state not in SERVICE_RUNNING | {'inactive', 'failed'}:
        raise ValueError('M17 service observation unverified')
    return state


def m17_service_state():
    result = subprocess.run(['/usr/bin/systemctl', 'list-units', '--all', '--full', '--plain', '--no-legend',
                             'alltune2-m17d.service'], capture_output=True,
                            text=True, timeout=3, check=True)
    return parse_m17_unit_state(result.stdout)


def native_inventory(app, machine, processes, m17_state, m17_recovery, m17_retune=None, dmr_state_root=None):
    app = Path(app)
    dmr_state_root = Path(dmr_state_root) if dmr_state_root is not None else app / 'run'
    if dmr_state_root != app / 'run':
        reject_legacy_dmr_markers(app)
    if machine in ('aarch64', 'arm64'):
        index = 1
    elif machine in ('x86_64', 'amd64'):
        index = 2
    else:
        raise ValueError('Unsupported architecture')
    if m17_state not in SERVICE_RUNNING | {'inactive', 'failed'}:
        raise ValueError('M17 service observation unverified')
    paths, owners = {}, {key: [] for key in BACKENDS}
    for key, spec in BACKENDS.items():
        folder, arm, amd, running_key = spec
        cfg = app / folder / 'config' / (STATE_NAMES[key] + '.ini')
        selected = app / folder / 'bin' / spec[index]
        helper = app / folder / ('alltune2-' + STATE_NAMES[key] + '-helper.sh')
        if not (cfg.is_file() and os.access(cfg, os.R_OK) and selected.is_file()
                and os.access(selected, os.X_OK) and helper.is_file() and os.access(helper, os.X_OK)):
            raise ValueError('Native backend installation incomplete')
        for name in (arm, amd):
            path = os.path.realpath(app / folder / 'bin' / name)
            if path in paths:
                raise ValueError('Ambiguous executable identity')
            paths[path] = (key, name == spec[index])
    # M17's full status helper rejects malformed/missing local-node config.
    # Preserve that gate even when no daemon is active.
    cfg = configparser.ConfigParser(interpolation=None)
    with (app / 'm17d/config/m17d.ini').open(encoding='utf-8') as fh:
        cfg.read_file(fh)
    main = cfg.get('private_node', 'mynode', fallback='').strip()
    private = cfg.get('private_node', 'private_node', fallback='').strip()
    if not (main.isascii() and main.isdecimal() and private.isascii() and private.isdecimal()
            and main != private):
        raise ValueError('M17 node configuration unverified')
    ast = cfg.get('private_node', 'asterisk_bin', fallback='/usr/sbin/asterisk').strip() or '/usr/sbin/asterisk'
    if not os.access(ast, os.X_OK):
        raise ValueError('M17 Asterisk binary unavailable')
    port = cfg.get('native_audio', 'usrp_listen_port', fallback=cfg.get('usrp', 'listen_port', fallback='')).strip()
    if not (port.isascii() and port.isdecimal() and 1 <= int(port) <= 65535):
        raise ValueError('M17 USRP port unverified')
    for pid, path in processes:
        if path in paths:
            key, selected = paths[path]
            if not selected or owners[key]:
                raise ValueError('Duplicate or unexpected native executable')
            owners[key].append(pid)
    result = {}
    for key, spec in BACKENDS.items():
        running = bool(owners[key]) or (key == 'M17' and m17_state in SERVICE_RUNNING)
        marker = recovery_marker(m17_recovery if key == 'M17' else dmr_state_root / ('alltune2-' + STATE_NAMES[key] + '.state'))
        if key == "M17" and m17_retune is not None:
            request = recovery_marker(m17_retune)
            marker = marker or request
        # These are only ownership observations, never positive audio/link
        # readiness. The API fetches detailed status for running/pending owners.
        result[key] = {"ok": True, "active": False, spec[3]: running,
                       "recovery_pending": marker and not running}
    return result


def retire(pid, executable, grace):
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        return True, "absent"
    try:
        # The pidfd pins the process identity across signal delivery.
        if not matches(pid, executable):
            return True, "absent"
        poller = select.poll()
        poller.register(fd, select.POLLIN)
        for sig, wait_ms in ((signal.SIGTERM, grace), (signal.SIGKILL, 1000)):
            try:
                signal.pidfd_send_signal(fd, sig)
            except ProcessLookupError:
                return True, "forced" if sig == signal.SIGKILL else "graceful"
            if poller.poll(wait_ms):
                return True, "forced" if sig == signal.SIGKILL else "graceful"
        return False, "forced"
    finally:
        os.close(fd)


# Compatibility with Cockpit <= 1.2.17. These are public observations,
# NEVER recovery obligations. Actual lifecycle authority is exclusively /run.
OBSERVATION_RE = re.compile(rb"format=alltune2-observation-v1\nactive=true\ntarget=[0-9]{1,8}#?\npid=[1-9][0-9]{0,9}\n")
DMR_NAMES = ('bmtd', 'tgifd', 'ipsc3d')


def observation_exists(dirfd, name):
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dirfd)
    except FileNotFoundError:
        return False
    with os.fdopen(fd, 'rb') as f:
        meta = os.fstat(f.fileno())
        if not (stat.S_ISREG(meta.st_mode) and meta.st_uid == 0 and
                stat.S_IMODE(meta.st_mode) == 0o644 and meta.st_nlink == 1 and
                meta.st_size <= 128 and OBSERVATION_RE.fullmatch(f.read(129))):
            raise ValueError('Previous-release or invalid observation marker; complete recovery before updating')
    return True


def open_observation_dir(app):
    return os.open(Path(app) / 'run', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)


def reject_legacy_dmr_markers(app):
    try:
        dirfd = open_observation_dir(app)
    except FileNotFoundError:
        return
    try:
        for backend in DMR_NAMES:
            observation_exists(dirfd, 'alltune2-' + backend + '.state')
    finally:
        os.close(dirfd)


def publish_observation(app, backend, active, target='', pid=''):
    if backend not in DMR_NAMES or active not in ('true','false') or os.geteuid() != 0:
        raise ValueError('Invalid observation request')
    name = 'alltune2-' + backend + '.state'
    dirfd = open_observation_dir(app)
    temporary = None
    try:
        exists = observation_exists(dirfd, name)
        if active == 'false':
            if exists:
                os.unlink(name, dir_fd=dirfd)
            return
        payload = f'format=alltune2-observation-v1\nactive=true\ntarget={target}\npid={pid}\n'.encode('ascii')
        if not OBSERVATION_RE.fullmatch(payload):
            raise ValueError('Invalid observation payload')
        temporary = '.observation-' + secrets.token_hex(12)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=dirfd)
        with os.fdopen(fd, 'wb') as f:
            f.write(payload)
            f.flush()
            os.fchmod(f.fileno(), 0o644)
        os.replace(temporary, name, src_dir_fd=dirfd, dst_dir_fd=dirfd)
        temporary = None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary, dir_fd=dirfd)
            except FileNotFoundError:
                pass
        os.close(dirfd)


# Native USRP idle contract: a single live Asterisk peer on a usable IPv4
# address and no listener on the backend port. An observation error is not idle.
def native_audio_ports(config):
    c = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=(';', '#'))
    with Path(config).open(encoding='utf-8') as f:
        c.read_file(f)
    s = c['native_audio']
    if s['usrp_host'].strip() != '127.0.0.1':
        raise ValueError('Native audio must use loopback')
    values = tuple(s[k].strip() for k in ('usrp_listen_port', 'usrp_send_port'))
    if not all(re.fullmatch(r'[0-9]{1,5}', v) for v in values):
        raise ValueError('Invalid native audio port syntax')
    ports = tuple(map(int, values))
    if not all(1 <= p <= 65535 for p in ports) or ports[0] == ports[1]:
        raise ValueError('Invalid native audio ports')
    return ports


def udp_rows(output, port):
    rows = []
    for line in output.splitlines():
        fields = line.split(None, 5)
        if len(fields) < 5 or ':' not in fields[3]:
            raise ValueError('Malformed UDP observation')
        address, sep, number = fields[3].rpartition(':')
        # ss can display wildcard local ports for unrelated UDP sockets.
        # A wildcard is not a bound numeric audio port; keep all numeric
        # IPv4/IPv6 bindings in the ownership observation.
        if not address or (number != '*' and (not number.isascii() or not number.isdecimal() or not 0 <= int(number) <= 65535)):
            raise ValueError('Malformed UDP port')
        if number != '*' and int(number) == port:
            rows.append((address, fields[0], fields[4], fields[5].strip() if len(fields) == 6 else ''))
    return rows


def verify_native_audio(output, listen, peer, executable, read_exe, require_idle=True):
    if require_idle and udp_rows(output, listen):
        raise ValueError('Native audio receive port occupied')
    rows = udp_rows(output, peer)
    if len(rows) != 1:
        raise ValueError('Asterisk peer absent or ambiguous')
    address, state, remote, owners = rows[0]
    # A connected UDP socket can reject the backend's packets; require the
    # existing unconnected Asterisk listener, with explicit process identity.
    if address not in ('127.0.0.1', '0.0.0.0') or state != 'UNCONN' or remote not in ('0.0.0.0:*', '*:*'):
        raise ValueError('Asterisk peer not an IPv4 listener')
    m = re.fullmatch(r'users:\(\("asterisk",pid=([1-9][0-9]*),fd=[0-9]+\)\)', owners)
    if not m or read_exe(int(m[1])) != os.path.realpath(executable):
        raise ValueError('Asterisk peer executable unverified')


def check_native_audio(config, require_idle=True):
    if os.geteuid() != 0:
        raise ValueError('Native audio verification requires root')
    listen, peer = native_audio_ports(config)
    output = subprocess.run(['/usr/bin/ss', '-H', '-u', '-a', '-n', '-p'],
                            text=True, capture_output=True, timeout=2, check=True).stdout
    verify_native_audio(output, listen, peer, '/usr/sbin/asterisk',
                        lambda pid: os.readlink(f'/proc/{pid}/exe'), require_idle)


def reflector_presence(app, processes):
    names = ('p25d', 'nxdnd', 'ysfd', 'dstard')
    paths = {os.path.realpath(app / name / 'bin' / f'{name}-{arch}')
             for name in names for arch in ('arm64', 'amd64')}
    running = any(path in paths for _, path in processes)
    pending = any(recovery_marker(app / 'run' / marker)
                  for name in names for marker in (f'{name}-recovery.json', f'{name}-effective.ini',
                                                  f'{name}-audio.ini', f'alltune2-{name}.state'))
    return running or pending


def main():
    if len(sys.argv) == 4 and sys.argv[1] == 'verify-native-audio' and sys.argv[3] in ('idle', 'peer'):
        app = Path(__file__).resolve().parent.parent
        if reflector_presence(app, process_paths()):
            raise ValueError('Other native reflector owner or recovery obligation present')
        check_native_audio(sys.argv[2], sys.argv[3] == 'idle')
        return 0
    if sys.argv[1:2] == ['check-reflector-idle'] and len(sys.argv) == 3:
        app = Path(sys.argv[2])
        # Controllers can run while idle; their radio subprocesses and recovery
        # records must be absent before any setup operation.
        run = app / 'run'
        if run.is_symlink() or (run.exists() and not run.is_dir()):
            raise ValueError('Unsafe native runtime directory')
        return 1 if reflector_presence(app, process_paths()) else 0
    if sys.argv[1:2] == ['check-legacy-markers'] and len(sys.argv) == 3:
        reject_legacy_dmr_markers(Path(sys.argv[2]))
        return 0
    if sys.argv[1:2] == ['publish-observation'] and len(sys.argv) == 7:
        publish_observation(Path(sys.argv[2]), *sys.argv[3:])
        return 0
    if sys.argv[1:] == ['dmr-presence']:
        app = Path(__file__).resolve().parent.parent
        paths = {os.path.realpath(app / spec[0] / 'bin' / name)
                 for key, spec in BACKENDS.items() if key != 'M17' for name in spec[1:3]}
        running = any(path in paths for _, path in process_paths())
        reject_legacy_dmr_markers(app)
        pending = any(recovery_marker(Path('/run') / ('alltune2-' + STATE_NAMES[key] + '.state'))
                      for key in BACKENDS if key != 'M17')
        print('present' if running or pending else 'absent')
        return 0
    if sys.argv[1:] == ['m17-presence']:
        app = Path(__file__).resolve().parent.parent
        paths = {os.path.realpath(app / 'm17d/bin' / name) for name in ('m17d-arm64', 'm17amd64')}
        running = m17_service_state() in SERVICE_RUNNING or any(path in paths for _, path in process_paths())
        pending = any(recovery_marker(Path('/run') / name) for name in
                      ('alltune2-m17-recovery.sha256', 'alltune2-m17-retune-handoff'))
        print('present' if running or pending else 'absent')
        return 0
    if sys.argv[1:] == ['inventory']:
        app = Path(__file__).resolve().parent.parent
        print(json.dumps(native_inventory(app, os.uname().machine, process_paths(),
                                          m17_service_state(), Path('/run/alltune2-m17-recovery.sha256'),
                                          Path('/run/alltune2-m17-retune-handoff'), Path('/run'))))
        return 0
    action, path, arg = sys.argv[1:]
    executable = os.path.realpath(path)
    if action == 'find':
        # A matching PID hint cannot rule out a second live instance.
        pids = matching_pids(executable)
        if len(pids) > 1:
            return 1
        if pids:
            print(pids[0])
        return 0
    if action in ('stop', 'stop-report'):
        pids = matching_pids(executable)
        if len(pids) > 1:
            # A duplicate daemon is an ambiguous owner, not a normal stop.
            return 1
        status = "absent"
        if pids:
            retired, status = retire(pids[0], executable, int(arg))
            if not retired:
                return 1
        if matching_pids(executable):
            return 1
        if action == 'stop-report':
            print(status)
        return 0
    return 2


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, AttributeError, configparser.Error, subprocess.SubprocessError):
        sys.exit(1)
