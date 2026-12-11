#!/usr/bin/env python3
"""Independent reflector-list refresh for the native reflector resolvers.
No radio control, private identity, service or third-party installed software needed.
Managed lists live in each native backend hostfiles directory, never in config.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
import urllib.request
import urllib.parse
import ysf_target
import dstar_target

BASE = 'https://www.pistar.uk/downloads/'
FCS_SEED = 'https://raw.githubusercontent.com/g4klx/YSFClients/master/YSFGateway/FCSRooms.txt'
# Explicit upstream selection required; do not enable mass automatic requests
# until upstream acceptable-use/refresh policy has been confirmed.
FEEDS = {
    'P25Hosts.txt': ('P25_Hosts.txt', 'p25'),
    'NXDNHosts.txt': ('NXDN_Hosts.txt', 'nxdn'),
    'YSFHosts.txt': ('YSF_Hosts.txt', 'ysf'),
    'FCSRooms.txt': ('FCS_Hosts.txt', 'fcs'),
    'DPlus_Hosts.txt': ('DPlus_Hosts.txt', 'dplus'),
    'DExtra_Hosts.txt': ('DExtra_Hosts.txt', 'dextra'),
    'DCS_Hosts.txt': ('DCS_Hosts.txt', 'dcs'),
}
# Optional operator-selected DroidStar feed. Do not silently enable it for
# all installations: upstream permission for scheduled third-party use has
# not been confirmed. Ordinary mirrors retain the canonical file names.
DROIDSTAR_BASE = 'https://www.dudetronics.com/ar-dns/'
DROIDSTAR_NAMES = {
    'FCSRooms.txt': 'FCSHosts.txt',
    'DPlus_Hosts.txt': 'dplus.txt',
    'DExtra_Hosts.txt': 'dextra.txt',
    'DCS_Hosts.txt': 'dcs.txt',
}

def mirror_url(base, name):
    return base + (DROIDSTAR_NAMES.get(name, name) if base == DROIDSTAR_BASE else name)

LIMIT = 4 * 1024 * 1024
APP_ROOT = Path(__file__).resolve().parents[1]
DVSWITCH_HOSTS = Path('/var/lib/mmdvm')
BACKENDS = {'p25':'p25d', 'nxdn':'nxdnd', 'ysf':'ysfd', 'fcs':'ysfd',
            'dplus':'dstard', 'dextra':'dstard', 'dcs':'dstard'}

class Invalid(ValueError): pass

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise Invalid('redirect refused; review source endpoint')


def fetch(url, *, allowed=None):
    if url not in (allowed if allowed is not None else {BASE + remote for remote, _ in FEEDS.values()}):
        raise Invalid('unapproved source')
    req = urllib.request.Request(url, headers={'User-Agent': 'AllTune2-host-list-refresh/1.0', 'Accept': 'text/plain'})
    opener = urllib.request.build_opener(NoRedirect())
    start = time.monotonic()
    out = bytearray()
    with opener.open(req, timeout=10) as r:
        if r.status != 200 or r.headers.get_content_type() not in ('text/plain', 'application/octet-stream'):
            raise Invalid('unexpected response')
        while True:
            if time.monotonic() - start > 25: raise Invalid('response timeout')
            block = r.read1(min(65536, LIMIT + 1 - len(out)))
            if not block: break
            out.extend(block)
            if len(out) > LIMIT: raise Invalid('response too large')
    return bytes(out)


def mirror_base(raw):
    # An operator-authorized HTTPS distribution server. No credentials, query,
    # fragment, shell metacharacters or redirect to a different server.
    u = urllib.parse.urlsplit(raw)
    if (u.scheme != 'https' or not u.hostname or u.username or u.password or
            u.query or u.fragment or not re.fullmatch(r'https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?(?:/[A-Za-z0-9._/-]*)?', raw)
            or any(x in ('.','..') for x in u.path.split('/'))):
        raise Invalid('invalid HTTPS mirror base')
    try:
        if u.port is not None and not 1 <= u.port <= 65535: raise ValueError()
    except ValueError: raise Invalid('invalid mirror port') from None
    if u.hostname.lower() in {'www.pistar.uk','pistar.uk','hostfiles.refcheck.radio','dvref.com','www.dvref.com'}:
        raise Invalid('use an authorized distribution mirror, not a shared upstream server')
    return raw.rstrip('/') + '/'


HOST_SCHEDULE = Path('/etc/cron.d/alltune2-hosts')
HOST_SCHEDULE_MARKER = '# AllTune2 managed host-list refresh'


def read_schedule(schedule=HOST_SCHEDULE, app=APP_ROOT):
    """Read the existing installer-managed schedule; never execute its text.

    Manual refresh uses the same root-authorized source as daily refresh.
    Reject modified, unsafe or unrecognized schedules instead of guessing a URL.
    """
    try:
        fd = os.open(schedule, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, 'rb') as stream:
        before = os.fstat(stream.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != 0 or
                before.st_nlink != 1 or before.st_mode & 0o022 or before.st_size > 4096):
            raise Invalid('unsafe host update schedule')
        raw = stream.read(4097)
        after = os.fstat(stream.fileno())
        if len(raw) > 4096 or (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise Invalid('host update schedule changed during read')
    try:
        lines = raw.decode('ascii').splitlines()
    except UnicodeDecodeError:
        raise Invalid('unrecognized host update schedule') from None
    if len(lines) != 2 or lines[0] != HOST_SCHEDULE_MARKER:
        raise Invalid('unrecognized host update schedule')
    command = re.escape(str(app / 'bin/alltune2-host-lists.py'))
    match = re.fullmatch(r'([0-9]{1,2}) ([0-9]{1,2}) \* \* \* root /usr/bin/python3 -B ' + command + r'(?: --mirror (\S+))? --quiet', lines[1])
    if not match or int(match[1]) > 59 or int(match[2]) > 23:
        raise Invalid('unrecognized host update schedule')
    return int(match[1]), int(match[2]), mirror_base(match[3]) if match[3] else None


def configured_mirror(schedule=HOST_SCHEDULE, app=APP_ROOT):
    current = read_schedule(schedule, app)
    return current[2] if current is not None else None


def schedule_daily(app=APP_ROOT, schedule=HOST_SCHEDULE, *, mirror=None, disable=False):
    """One existing cron job; local-only is valid, no remote source guessed.
    Preserve the previous schedule time and authorization on repeated setup.
    Validate the complete existing command before changing or removing it.
    """
    import secrets
    trusted_dir(schedule.parent)
    current = read_schedule(schedule, app)
    if disable:
        if current is not None:
            schedule.unlink()
        return None
    if mirror is not None:
        mirror = mirror_base(mirror)
    elif current is not None:
        mirror = current[2]
    minute, hour = current[:2] if current is not None else (secrets.randbelow(60), secrets.randbelow(24))
    if current == (minute, hour, mirror):
        return mirror
    # Cron's command syntax is not a shell quoting boundary. The installer
    # uses a fixed public path; also reject unsafe paths in isolated callers.
    if not re.fullmatch(r'/[A-Za-z0-9._/-]+', str(app)):
        raise Invalid('unsafe scheduled application path')
    suffix = ' --mirror ' + mirror if mirror else ''
    line = f'{minute} {hour} * * * root /usr/bin/python3 -B {app}/bin/alltune2-host-lists.py{suffix} --quiet'
    atomic(schedule, (HOST_SCHEDULE_MARKER + '\n' + line + '\n').encode('ascii'))
    return mirror


def prepare_cache(app=APP_ROOT):
    if os.geteuid() != 0: raise Invalid('managed refresh requires root')
    trusted_dir(app)
    for backend in set(BACKENDS.values()):
        parent = trusted_dir(app / backend)
        path = parent / 'hostfiles'
        path.mkdir(mode=0o755, exist_ok=True)
        trusted_dir(path)
    return app


def local_feed(directory, name, remote, kind):
    """Read existing local data; retain its observed modification time.

    Select the newest valid alias, not whichever name happens to come first.
    A changing file is not a complete source generation.
    """
    candidates = []
    for filename in dict.fromkeys((name, remote)):
        try:
            path = directory / filename
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            with os.fdopen(fd, 'rb') as source:
                before = os.fstat(source.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_size > LIMIT:
                    continue
                data = source.read(LIMIT + 1)
                after = os.fstat(source.fileno())
                if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                    continue
            parse(data, kind)
            candidates.append((data, before.st_mtime_ns))
        except (OSError, Invalid):
            continue
    return max(candidates, key=lambda item: item[1], default=None)


def parse(data, kind):
    """Validate numeric and alphanumeric supported records; preserve source bytes.
    Conflicting supported endpoints are rejected.
    """
    if not data or len(data) > LIMIT or b'\0' in data:
        raise Invalid('invalid list size or NUL byte')
    try: text = data.decode('utf-8-sig')
    except UnicodeError: raise Invalid('invalid UTF-8') from None
    if any(ord(ch) < 32 and ch not in '\r\n\t' for ch in text):
        raise Invalid('invalid control character')
    rows, unsupported = {}, 0
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'): continue
        try:
            if kind in ('p25','nxdn'):
                fields = line.split('#',1)[0].split()
                if len(fields) != 3 or not re.fullmatch(r'[0-9]+', fields[0]): raise ValueError()
                k = int(fields[0]); maximum = 0xffffff if kind == 'p25' else 65535
                if not 1 <= k <= maximum: raise ValueError()
                v = (ysf_target._host(fields[1]), ysf_target._port(fields[2]))
            elif kind == 'ysf':
                fields = [v.strip() for v in line.split(';')]
                if len(fields) < 5 or not re.fullmatch(r'[0-9]{1,5}',fields[0]) or not fields[1]: raise ValueError()
                k = fields[0].zfill(5); v = (fields[1], ysf_target._host(fields[3]), ysf_target._port(fields[4]))
            elif kind == 'fcs':
                fields = [v.strip() for v in line.split(';')]
                if len(fields) < 2 or not re.fullmatch(r'FCS[0-9]{5}',fields[0],re.I): raise ValueError()
                # Room code determines both the FCS server and wire destination.
                # Descriptions are aliases, not endpoints. Preserve source bytes
                # and count each room once; the resolver still refuses a name
                # shared by multiple room codes.
                k = fields[0].upper()
                room = ysf_target._fcs(k)
                v = (room.host, room.port, room.target)
            else:
                fields = line.split('#',1)[0].split()
                if len(fields) not in (2,3) or (len(fields)==3 and fields[2].upper()!='L'): raise ValueError()
                k = fields[0].upper()
                if not re.fullmatch(r'(REF|XRF|DCS|XLX)[0-9A-Z]{3}',k):
                    # DPlus distribution lists also carry repeater/gateway
                    # identifiers. Validate their endpoint and optional flag,
                    # preserve source bytes, but do not count or resolve them
                    # as native reflectors. Malformed reflector identifiers
                    # and unsupported records in other feeds remain errors.
                    if (kind == 'dplus' and re.fullmatch(r'[A-Z0-9]{3,8}', k)
                            and not k.startswith(('REF', 'XRF', 'DCS', 'XLX'))):
                        dstar_target.host(fields[1])
                        unsupported += 1
                        continue
                    raise ValueError()
                if k[:3] != 'XLX' and dstar_target.PREFIX[k[:3]] != kind: raise ValueError()
                v = (dstar_target.host(fields[1]), len(fields)==3)
        except (ValueError, OverflowError):
            raise Invalid('unrecognized or invalid record') from None
        if k in rows and rows[k] != v: raise Invalid('conflicting duplicate designator')
        rows[k] = v
    if not rows: raise Invalid('no usable records')
    return len(rows), unsupported


def trusted_dir(path):
    path = Path(path)
    if not path.is_absolute() or path.resolve() != path: raise Invalid('cache path must be absolute and contain no symlinks')
    # Never create or replace application config directories. Cache root is a
    # separate installer-created directory, restricted to its owning account.
    m = path.stat()
    if not stat.S_ISDIR(m.st_mode) or m.st_uid != os.geteuid() or m.st_mode & 0o022:
        raise Invalid('cache must be owned by current account and not group/world writable')
    return path


def read_existing(path):
    if not path.exists() and not path.is_symlink(): return None
    m = path.lstat()
    if not stat.S_ISREG(m.st_mode) or m.st_nlink != 1 or m.st_uid != os.geteuid() or m.st_mode & 0o022 or m.st_size > LIMIT:
        raise Invalid('unsafe existing cache file')
    return path.read_bytes()


def atomic(path, data, *, mtime_ns=None):
    fd, temp = tempfile.mkstemp(prefix='.refresh-', dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            os.fchmod(f.fileno(), 0o644)
            f.write(data); f.flush()
            if mtime_ns is not None: os.utime(f.fileno(), ns=(mtime_ns,mtime_ns))
            os.fsync(f.fileno())
        os.replace(temp, path)
        dirfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try: os.fsync(dirfd)
        finally: os.close(dirfd)
    finally:
        if os.path.exists(temp): os.unlink(temp)


def refresh(cache, *, downloader=fetch, min_age=86400, now=None, mirror=None, feeds=None):
    """Refresh each feed independently. Never edit INIs or local overrides.
    Last good bytes remain usable on download/validation failure. No new jobs
    or services. A caller handles policy and scheduling outside connect path.
    """
    cache = trusted_dir(cache)
    now = time.time() if now is None else now
    lockpath = cache / '.refresh.lock'
    lock = os.open(lockpath, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    results = {}
    try:
        m=os.fstat(lock)
        if not stat.S_ISREG(m.st_mode) or m.st_nlink != 1 or m.st_uid != os.geteuid() or m.st_mode & 0o022:
            raise Invalid('unsafe cache lock')
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for name,(remote,kind) in (FEEDS if feeds is None else feeds).items():
            dest = cache / name
            old = None; valid_old = False; publish_attempted = False; safe_destination = False
            try:
                old = read_existing(dest)
                safe_destination = True
                if old is not None:
                    try: previous_count,_ = parse(old,kind); valid_old = True
                    except Invalid: previous_count = 0
                    if valid_old and 0 <= now-dest.stat().st_mtime < min_age:
                        results[name] = {'status':'fresh','records':previous_count}; continue
                incoming = downloader((mirror + name) if mirror else (BASE + remote))
                data, source_mtime = incoming if isinstance(incoming, tuple) else (incoming, None)
                count, unsupported = parse(data,kind)
                if source_mtime is not None:
                    if not isinstance(source_mtime,int) or not 0 <= source_mtime <= int((now+300)*1e9):
                        raise Invalid('local source timestamp invalid')
                    if valid_old and source_mtime < dest.stat().st_mtime_ns:
                        raise Invalid('local source older than existing list')
                    if valid_old and data == old and source_mtime == dest.stat().st_mtime_ns:
                        results[name] = {'status':'unchanged','records':count,'source_mtime':source_mtime//10**9}
                        continue
                if valid_old and count * 2 < previous_count:
                    raise Invalid('unexpected loss of more than half of existing records')
                # Preserve previous known-good generation in a bounded single slot.
                # Validate backup destination too; never follow symlink.
                if old is not None and old != data and valid_old:
                    prev = cache / (name + '.previous')
                    read_existing(prev)
                    atomic(prev,old)
                publish_attempted = True
                if source_mtime is None: atomic(dest,data)
                else: atomic(dest,data,mtime_ns=source_mtime)
                results[name] = {'status':'updated','records':count,'unsupported':unsupported,
                                 'sha256':hashlib.sha256(data).hexdigest()}
                if source_mtime is not None: results[name]['source_mtime'] = source_mtime//10**9
            except (Invalid,OSError,TimeoutError,ValueError) as e:
                # A directory fsync failure may occur after a successful rename.
                # Report retained only when the exact previously validated bytes
                # are still present; otherwise the commit outcome is unverified.
                status = 'unavailable'
                if valid_old:
                    try: status = 'retained' if read_existing(dest) == old else 'commit-unverified'
                    except (Invalid,OSError): status = 'commit-unverified'
                elif publish_attempted and dest.is_file() and not dest.is_symlink():
                    status = 'commit-unverified'
                recovered = None
                # A damaged or missing current list is not a reason to discard
                # the validated previous generation. Only recover a safely
                # inspected destination, never a symlink or another unsafe file.
                # Do not mask an uncertain earlier publication.
                if status == 'unavailable' and safe_destination and not publish_attempted:
                    try:
                        previous = read_existing(cache / (name + '.previous'))
                        if previous is not None:
                            count, unsupported = parse(previous, kind)
                            if read_existing(dest) != old:
                                raise Invalid('current list changed during recovery')
                            try:
                                # The prior generation's upstream age is unknown.
                                # Keep it usable but allow the next refresh to retry.
                                atomic(dest, previous, mtime_ns=0)
                            except OSError:
                                status = 'commit-unverified'
                            else:
                                status = 'retained'
                                recovered = {'recovered_previous': True, 'records': count,
                                             'unsupported': unsupported}
                    except (Invalid, OSError, ValueError):
                        pass
                results[name] = {'status':status,
                                 'reason':str(e) if type(e) is Invalid else type(e).__name__}
                if recovered is not None:
                    results[name].update(recovered)
        return results
    finally:
        os.close(lock)


def import_local_override(app, local, backend, name, remote, kind):
    """Seed a private override once; an existing AllTune2 override always wins.

    Never merge private entries into a downloadable public list. Do not
    replace an override, even if another source is newer. No source is deleted.
    """
    override = Path(name).stem + 'Local.txt'
    dest = app / backend / 'hostfiles' / override
    if read_existing(dest) is not None:
        return 'preserved'
    # Existing AllTune2 customizations take precedence over optional imports.
    # DVSwitch documents private_ files for numeric and YSF destinations.
    candidate = local_feed(app / backend / 'config', override, override, kind)
    if candidate is None and kind in ('p25', 'nxdn', 'ysf'):
        candidate = local_feed(local, 'private_' + name, 'private_' + remote, kind)
    if candidate is None:
        return None
    data, timestamp = candidate
    fd, tmp = tempfile.mkstemp(prefix='.override-', dir=dest.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(stream.fileno(), 0o644)
            stream.write(data); stream.flush()
            os.utime(stream.fileno(), ns=(timestamp, timestamp))
            os.fsync(stream.fileno())
        try:
            # Publish without clobbering a concurrently created private file.
            os.link(tmp, dest, follow_symlinks=False)
        except FileExistsError:
            return 'preserved'
        os.unlink(tmp)
        dirfd = os.open(dest.parent, os.O_RDONLY | os.O_DIRECTORY)
        try: os.fsync(dirfd)
        finally: os.close(dirfd)
        return 'imported'
    finally:
        if os.path.lexists(tmp): os.unlink(tmp)


def refresh_application(app=APP_ROOT, *, local=DVSWITCH_HOSTS, mirror=None,
                        legacy_cache=Path('/var/lib/alltune2/hosts'), downloader=fetch, force=False):
    """Use valid local data first, then an authorized mirror if needed.
    Legacy lists remain readable during migration; no shared upstream is
    impersonated. A failed refresh always preserves the last good list.
    """
    prepare_cache(app)
    results = {}
    allowed = {mirror_url(mirror, name) for name in FEEDS} if mirror else None
    for backend in sorted(set(BACKENDS.values())):
        feeds = {name: pair for name, pair in FEEDS.items() if BACKENDS[pair[1]] == backend}
        sources = {}
        def acquire(url):
            name = next(n for n, (remote, _) in feeds.items()
                        if url == (mirror + n if mirror else BASE + remote))
            remote, kind = feeds[name]
            dest=app / backend / 'hostfiles' / name
            candidate = local_feed(local, name, remote, kind)
            if candidate is not None:
                current = read_existing(dest)
                valid = False
                if current is not None:
                    try: parse(current,kind); valid=True
                    except Invalid: pass
                if not valid or candidate[1] >= dest.stat().st_mtime_ns:
                    sources[name] = 'local DVSwitch'
                    return candidate
                if not mirror:
                    raise Invalid('local source older than existing list')
            if mirror:
                try:
                    data=downloader(mirror_url(mirror, name), allowed=allowed)
                    parse(data,kind)
                    sources[name]='operator-selected DroidStar HTTPS feed' if mirror == DROIDSTAR_BASE else 'authorized HTTPS mirror'
                    return data
                except (Invalid,OSError,TimeoutError,ValueError):
                    # A first migration may still have a valid local AllTune2
                    # list; do not discard it just because HTTPS is unavailable.
                    pass
            # Relocate a validated existing list on first migration even when
            # DVSwitch is absent. Do not recycle old copies over a valid new
            # generation or claim that imported historical data is fresh upstream.
            existing=read_existing(dest)
            if existing is not None:
                try: parse(existing,kind)
                except Invalid: pass
                else: raise Invalid('no valid local list or authorized upstream configured')
            for directory in (legacy_cache, app / backend / 'config'):
                data=local_feed(directory,name,remote,kind)
                if data is not None:
                    sources[name]='existing AllTune2 list (upstream age unknown)'
                    return data
            if kind == 'fcs':
                # Public project snapshot: bootstrap only, never displace a
                # validated current list or describe it as fresh upstream data.
                sources[name] = 'G4KLX YSFClients FCS bootstrap snapshot (upstream age unknown)'
                return downloader(FCS_SEED, allowed={FCS_SEED})
            raise Invalid('no valid local list or authorized upstream configured')
        result = refresh(app / backend / 'hostfiles', feeds=feeds, mirror=mirror,
                         downloader=acquire, min_age=0 if force else 86400)
        for name, record in result.items():
            if record.get('recovered_previous'):
                record['source'] = 'previous validated AllTune2 list (upstream age unknown)'
            elif name in sources: record['source'] = sources[name]
            remote, kind = feeds[name]
            try:
                override = import_local_override(app, local, backend, name, remote, kind)
                if override: record['local_override'] = override
            except (Invalid, OSError):
                # A private override is never rewritten or removed on failure.
                record['local_override'] = 'unverified; existing file preserved'
        results.update(result)
    return results


def cli():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--mirror',help='Authorized HTTPS distribution base')
    p.add_argument('--force',action='store_true',help='Refresh even recently updated lists')
    p.add_argument('--quiet',action='store_true')
    args=p.parse_args()
    try:
        lock=Path('/run/lock/alltune2-maintenance.lock')
        fd=os.open(lock,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        try:
            st=os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_nlink!=1 or st.st_mode&0o022 or not os.path.samestat(st,lock.lstat()):raise Invalid('unsafe maintenance lock')
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise Invalid('setup or another host refresh is running') from None
            base=mirror_base(args.mirror) if args.mirror else configured_mirror()
            result=refresh_application(mirror=base, force=args.force)
        finally:os.close(fd)
    except (OSError,Invalid) as exc: p.exit(1,'Host list refresh unavailable: '+(str(exc) if type(exc) is Invalid else type(exc).__name__)+'\n')
    failed=any(x['status'] in ('unavailable','retained','commit-unverified') for x in result.values())
    if not args.quiet or failed: print(json.dumps(result,indent=2,sort_keys=True))
    raise SystemExit(1 if failed else 0)

if __name__=='__main__': cli()
