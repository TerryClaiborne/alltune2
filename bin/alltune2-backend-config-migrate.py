#!/usr/bin/env python3
from pathlib import Path
import urllib.request, urllib.parse, functools
import configparser, csv, io, os, re, stat, sys, tempfile, json, hashlib, fcntl, shutil, contextlib, subprocess, time, pwd, grp

# Line-preserving INI migration for AllTune2 backend configs.
# Usage: config_migrate.py LIVE EXAMPLE KIND
# KIND: bmtd|tgifd|ipsc3d|m17d|p25d|nxdnd|ysfd|dstard
# Existing-file migration only. Identity discovery and host acquisition are
# separate installer responsibilities. Never fill missing private values from
# public examples. No runtime service or dependency is introduced.

def parse(text):
    c=configparser.ConfigParser(interpolation=None, strict=True, delimiters=('=',), empty_lines_in_values=False)
    c.optionxform=str
    # Backend C++ readers support single-line key=value and exact lowercase names.
    # Reject ambiguous syntax rather than silently converting private settings.
    if '\0' in text or text.startswith('\ufeff'):
        raise SystemExit('Unsupported INI encoding; private content suppressed.')
    for raw in text.splitlines():
        line=raw.strip()
        if not line or line.startswith(('#',';')): continue
        if re.fullmatch(r'\[[a-z0-9_]+\]',line) and line!='[DEFAULT]': continue
        if re.fullmatch(r'[a-z0-9_]+\s*=.*',line): continue
        raise SystemExit('Unsupported backend INI syntax; private content suppressed.')
    try:
        c.read_string(text)
    except configparser.Error:
        raise SystemExit("Invalid INI syntax or duplicate section/key; private content suppressed.") from None
    if c.defaults() or any("\n" in val for sec in c.sections() for _,val in c.items(sec,raw=True)):
        raise SystemExit("Unsupported inherited or multiline INI values; private content suppressed.")
    return c

BACKENDS = {
    'bmtd': 'bmtd/config/bmtd.ini',
    'tgifd': 'tgif/config/tgifd.ini',
    'ipsc3d': 'ipsc3/config/ipsc3d.ini',
    'm17d': 'm17d/config/m17d.ini',
    'p25d': 'p25d/config/p25d.ini',
    'nxdnd': 'nxdnd/config/nxdnd.ini',
    'ysfd': 'ysfd/config/ysfd.ini',
    'dstard': 'dstard/config/dstard.ini',
}

def migration_text(old, ex, kind, *, discovered=None):
    oldcfg=parse(old); excfg=parse(ex)
    # An installer-staged candidate is a source of verified missing values,
    # not a replacement for an existing private file. Only discovery fields
    # produced by provision_known may be imported from it.
    hints = parse(discovered) if discovered is not None else None

    lines=old.splitlines()

    def section_bounds(lines, name):
        hdr=f'[{name}]'.lower()
        start=None
        for i,line in enumerate(lines):
            if line.strip().lower()==hdr:
                start=i; break
        if start is None: return None
        end=len(lines)
        for j in range(start+1,len(lines)):
            t=lines[j].strip()
            if t.startswith('[') and t.endswith(']'):
                end=j; break
        return start,end

    def remove_section(name):
        while True:
            b=section_bounds(lines,name)
            if not b: break
            a,z=b
            # consume one preceding blank to avoid piles of whitespace
            if a>0 and not lines[a-1].strip(): a-=1
            del lines[a:z]

    def remove_key(section,key):
        b=section_bounds(lines,section)
        if not b:return
        a,z=b
        for i in range(a+1,z):
            if '=' not in lines[i] or lines[i].lstrip().startswith((';','#')): continue
            left=lines[i].split('=',1)[0].strip().lower()
            if left==key.lower():
                del lines[i]; return

    def current_values():
        try:return parse('\n'.join(lines)+'\n')
        except Exception: raise SystemExit("Config parse failed during migration; private content suppressed.") from None

    def set_if_missing(section,key,value):
        cfg=current_values()
        if cfg.has_option(section,key): return
        b=section_bounds(lines,section)
        entry=f'{key} = {value}'
        if not b:
            if lines and lines[-1].strip(): lines.append('')
            lines.extend([f'[{section}]',entry])
            return
        a,z=b
        # insert before trailing blank lines at end of section
        pos=z
        while pos>a+1 and pos-1<len(lines) and not lines[pos-1].strip(): pos-=1
        lines.insert(pos,entry)

    # Migrate recognized aliases before inserting defaults. Conflicts require review.
    # Unknown legacy settings remain intact: their purpose cannot be inferred from a name.
    if kind in {'bmtd','tgifd','ipsc3d'}:
        aliases=[('tlv','rx_port','control','rx_port')]
        if kind=='tgifd': aliases.append(('tlv','inbound_slot','control','inbound_slot'))
    elif kind=='m17d':
        aliases=[('usrp','host','native_audio','usrp_host'),
                 ('usrp','listen_port','native_audio','usrp_listen_port'),
                 ('usrp','send_port','native_audio','usrp_send_port')]
        aliases += [('audio',key,'native_audio',key) for key in ('rx_gain','tx_gain','agc_enabled')]
    else:
        aliases=[]
    for source,key,target,newkey in aliases:
        if oldcfg.has_option(source,key):
            source_value=oldcfg.get(source,key,raw=True)
            if oldcfg.has_option(target,newkey) and oldcfg.get(target,newkey,raw=True).strip() != source_value.strip():
                raise SystemExit('Conflicting configuration aliases: '+source+'.'+key+' and '+target+'.'+newkey+'; review required.')
            set_if_missing(target,newkey,source_value)
            remove_key(source,key)
    for source in {a[0] for a in aliases}:
        # Remove an empty migrated section only; never delete an unknown option.
        cfg=current_values()
        if oldcfg.has_section(source) and cfg.has_section(source) and not list(cfg[source]):
            remove_section(source)

    # The three native-only daemons no longer use these legacy audio/control
    # transport keys. The installer preserves the original private INIs before
    # invoking migration. Do not discard unrelated or unknown settings.
    if kind in {'bmtd','tgifd','ipsc3d'}:
        obsolete = ('timeout_ms','tx_host','tx_port') + (('inbound_slot',) if kind!='tgifd' else ())
        for section in ('control','tlv'):
            for key in obsolete: remove_key(section,key)
        cfg=current_values()
        if cfg.has_section('tlv'):
            if list(cfg['tlv']):
                raise SystemExit('Unrecognized legacy native transport settings; review required before migration.')
            remove_section('tlv')

    # The two-backend releases used a redundant Asterisk executable setting
    # and TGIF TLV slot metadata. Only the documented historical defaults can
    # be retired automatically; customized values remain a review condition.
    if kind in ('bmtd','tgifd') and oldcfg.has_section('tlv'):
        if oldcfg.has_option('private_node','asterisk_bin') and oldcfg.get('private_node','asterisk_bin').strip().strip(chr(34)).strip(chr(39))=='/usr/sbin/asterisk':
            remove_key('private_node','asterisk_bin')
        if kind=='tgifd' and oldcfg.has_option('mmdvm','slots') and oldcfg.get('mmdvm','slots').strip()=='2':
            remove_key('mmdvm','slots')
            if not list(current_values()['mmdvm']):remove_section('mmdvm')

    if hints is not None:
        fields = {('identity','callsign'), ('native_audio','usrp_host'),
                  ('native_audio','usrp_listen_port'), ('native_audio','usrp_send_port')}
        if kind in ('bmtd','tgifd','ipsc3d','m17d'):
            fields.update({('private_node','mynode'), ('private_node','private_node')})
        if kind in ('bmtd','tgifd','ipsc3d'): fields.update({('identity','dmr_id'),('identity','hotspot_radio_id')})
        if kind in ('p25d','nxdnd'): fields.add(('identity','source_id'))
        if kind=='ysfd': fields.add(('fcs','radio_id'))
        if kind == 'bmtd': fields.add(('brandmeister','password'))
        if kind == 'tgifd': fields.add(('tgif','security_key'))
        for sec,key in sorted(fields):
            if not excfg.has_option(sec,key) or not hints.has_option(sec,key): continue
            value = hints.get(sec,key,raw=True)
            if provisioning_placeholder(value): continue
            cfg = current_values()
            if cfg.has_option(sec,key):
                previous = cfg.get(sec,key,raw=True)
                if not provisioning_placeholder(previous) and not (kind=='nxdnd' and (sec,key)==('identity','source_id') and nxdn_number(previous)=='12345'):
                    need(previous == value, 'Staged discovery differs from existing setting: '+sec+'.'+key)
                    continue
                remove_key(sec,key)
            # Candidate identity/endpoint provenance is checked by the caller;
            # enforce elementary syntax here before it can enter a transaction.
            v=value.strip().strip(chr(34)).strip(chr(39))
            if (sec,key)==('identity','callsign'):
                need(re.fullmatch(r'[A-Z0-9/]{3,10}',v.upper()) is not None and any(c.isdigit() for c in v) and v.upper() not in ('N0CALL','TEST01','YOURCALL'),'Unverified private callsign')
            elif (sec,key)==('identity','dmr_id'):
                need(re.fullmatch(r'[1-9][0-9]{6}',v) is not None,'Unverified DMR identity')
            elif (sec,key)==('identity','hotspot_radio_id'):
                need(re.fullmatch(r'[1-9][0-9]{6,8}',v) is not None,'Unverified hotspot identity')
            elif (sec,key)==('identity','source_id') or key in ('usrp_listen_port','usrp_send_port'):
                maximum=0xffffff if (sec,key)==('identity','source_id') and kind=='p25d' else 65519 if (sec,key)==('identity','source_id') and kind=='nxdnd' else 65535
                need(re.fullmatch(r'[0-9]{1,8}' if maximum==0xffffff else r'[0-9]{1,5}',v) is not None and 1<=int(v)<=maximum,'Invalid discovered numeric setting: '+sec+'.'+key)
            elif (sec,key)==('fcs','radio_id'):
                need(re.fullmatch(r'[1-9][0-9]{0,6}',v) is not None,'Invalid discovered FCS radio ID')
            elif sec=='private_node':
                need(re.fullmatch(r'[1-9][0-9]{0,9}',v) is not None,'Invalid discovered node setting: '+key)
            set_if_missing(sec,key,value)

    # Conservative allowlist of generic defaults, not a wildcard over example
    # keys. These are established tuning defaults, not station identity, network
    # targets, credentials or physical audio routing. New keys require deliberate
    # policy review before automatic migration. Existing values always win.
    AUDIO_DEFAULTS={
        'enabled','receive_only','rx_gain','tx_gain','limiter','agc_enabled',
        'agc_target_rms','agc_min_gain','agc_max_gain','agc_attack_ms',
        'agc_release_ms','agc_noise_gate_rms','agc_peak_limit',
        'rx_playout_delay_ms','rx_end_hold_ms',
    }
    GENERIC_DEFAULTS={('native_audio',key) for key in AUDIO_DEFAULTS}
    GENERIC_DEFAULTS.update({('logging','packet_debug')})
    GENERIC_DEFAULTS.update({('behavior',key) for key in (
        'keepalive_seconds','rx_idle_end_ms','reconnect_delay_seconds','max_missed',
        'receive_timeout_ms','handshake_timeout_seconds','protocol_assert_seconds',
        'soft_refresh_trigger_missed',
    )})
    # Recognized historic aliases above are migrated before this decision. No
    # secret/identity/endpoint/port is inferred from the example. Review errors
    # name only schema keys, never values. Unknown options are never deleted.
    missing_review=[]
    for sec in excfg.sections():
        for key,val in excfg.items(sec,raw=True):
            if current_values().has_option(sec,key):
                continue
            if (sec,key) not in GENERIC_DEFAULTS:
                missing_review.append(sec+'.'+key)
                continue
            set_if_missing(sec,key,val)
    if missing_review:
        raise SystemExit('Required configuration discovery or review: '+', '.join(missing_review))
    cfg=current_values()
    extra=[]
    for sec in cfg.sections():
        if not excfg.has_section(sec):
            extra.append('['+sec+']')
        else:
            extra.extend(sec+'.'+key for key in cfg[sec] if not excfg.has_option(sec,key))
    if extra:
        raise SystemExit('Existing options not in target schema; review required, no values discarded: '+', '.join(extra))

    def canonical_section_order(lines, example_cfg):
        preamble = []
        blocks = []
        current_name = None
        current = []

        for line in lines:
            stripped = line.strip()

            if (
                stripped.startswith('[') and
                stripped.endswith(']') and
                len(stripped) > 2
            ):
                if current_name is None:
                    preamble = current
                else:
                    blocks.append((current_name, current))

                current_name = stripped[1:-1].strip()
                current = [line]
            else:
                current.append(line)

        if current_name is None:
            return lines

        blocks.append((current_name, current))

        wanted = [name.lower() for name in example_cfg.sections()]
        by_name = {}
        original = []

        for name, block in blocks:
            key = name.lower()
            original.append(key)
            by_name.setdefault(key, []).append(block)

        out = list(preamble)
        emitted = set()

        for key in wanted:
            for block in by_name.get(key, []):
                out.extend(block)

            if key in by_name:
                emitted.add(key)

        for key in original:
            if key in emitted:
                continue

            for block in by_name.get(key, []):
                out.extend(block)

            emitted.add(key)

        return out


    if lines == old.splitlines():
        return old
    lines = canonical_section_order(lines, excfg)

    new='\n'.join(lines).rstrip()+'\n'

    # Verify schema and syntax before write.
    newcfg=parse(new)
    missing=[]
    for sec in excfg.sections():
        if not newcfg.has_section(sec): missing.append(f'[{sec}]')
        else:
            for key in excfg[sec]:
                if not newcfg.has_option(sec,key): missing.append(f'{sec}.{key}')
    if missing: raise SystemExit('schema migration incomplete: '+', '.join(missing))
    if new.rstrip()==old.rstrip():
        return old
    return new


def read_text(path):
    try:
        return path.read_bytes().decode('utf-8')
    except (OSError, UnicodeError):
        raise SystemExit('Unable to read INI; private content suppressed.') from None


def fsync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)


def atomic_bytes(path, data, mode, uid, gid):
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '.migrate-', dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(data); out.flush()
            os.fchown(out.fileno(), uid, gid); os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
        os.replace(tmp, path)
        fsync_directory(path.parent)
    finally:
        if tmp.exists(): tmp.unlink()


def digest(data): return hashlib.sha256(data).hexdigest()


def need(ok, message):
    if not ok: raise RuntimeError(message)


def protected_dir(path):
    s = path.lstat()
    need(stat.S_ISDIR(s.st_mode) and s.st_uid == 0 and not s.st_mode & 0o022,
         'Unprotected configuration transaction directory: ' + path.name)
    need(path.resolve() == path, 'Symbolic link in transaction path')


def protected_file(path):
    s = path.lstat()
    need(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and s.st_uid == 0 and not s.st_mode & 0o022,
         'Unsafe configuration transaction file: ' + path.name)
    need(path.resolve() == path, 'Symbolic link in transaction path')
    # Do not silently discard ACLs, labels or other extended metadata.
    need(not os.listxattr(path), 'Extended configuration metadata requires review: ' + path.name)
    return s


def config_paths(root, rel):
    live = root / rel; example = Path(str(live) + '.example')
    for directory in (root, live.parent.parent, live.parent): protected_dir(directory)
    protected_file(example)
    if os.path.lexists(live): protected_file(live)
    return live, example


def batch_plan(root, staged_directory=None):
    """Read-only plan; no credentials or identity values are returned."""
    root = Path(root).absolute()
    protected_dir(root)
    result = {}
    staged = {} if staged_directory is None else staged_config_inputs(root,staged_directory)[0]
    for kind, rel in BACKENDS.items():
        live, example = config_paths(root, rel)
        if not os.path.lexists(live):
            result[kind] = 'NEEDS_PROVISIONING'
            continue
        old = read_text(live); new = migration_candidate(old, read_text(example), kind, discovered=staged[kind][0].decode('utf-8') if kind in staged else None)
        result[kind] = 'UNCHANGED' if new == old else 'NEEDS_MIGRATION'
    return result


@contextlib.contextmanager
def config_authority(root):
    """The future installer must quiesce HTTP workers/controllers first.
    This lock alone does not establish service or physical radio quiescence.
    """
    run = root / 'run'; protected_dir(run)
    lock = run / 'alltune2-native-lifecycle.lock'; s = protected_file(lock)
    fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        need(os.path.samestat(s, os.fstat(fd)), 'Lifecycle lock changed')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally: os.close(fd)


def write_record(transaction, record):
    atomic_bytes(transaction / 'transaction.json', (json.dumps(record, sort_keys=True) + '\n').encode(), 0o600, 0, 0)


def verify_current(live, item, expected):
    st = protected_file(live)
    need((stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid) == (item['mode'], item['uid'], item['gid']),
         'Configuration metadata changed: ' + live.name)
    need(digest(live.read_bytes()) in expected, 'Unexpected configuration content: ' + live.name)


def restore_batch_locked(root, transaction, record):
    """Rollback only known before/after contents, never overwrite an edit."""
    need(record['root'] == str(root) and record['state'] == 'PENDING', 'Wrong or inactive configuration transaction')
    need(isinstance(record['entries'], list) and 0 < len(record['entries']) <= len(BACKENDS), 'Invalid configuration journal')
    prepared = []; seen = set()
    for item in record['entries']:
        kind = item['kind']; need(kind in BACKENDS and kind not in seen, 'Invalid configuration journal backend'); seen.add(kind)
        live, _ = config_paths(root, BACKENDS[kind]); backup = transaction / (kind + '.before')
        protected_file(backup); raw = backup.read_bytes()
        need(digest(raw) == item['before'], 'Configuration backup checksum mismatch: ' + kind)
        verify_current(live, item, (item['before'], item['after']))
        prepared.append((live, item, raw))
    for live, item, raw in prepared:
        if digest(live.read_bytes()) != item['before']:
            atomic_bytes(live, raw, item['mode'], item['uid'], item['gid'])
        verify_current(live, item, (item['before'],))
    record['state'] = 'ROLLED_BACK'; write_record(transaction, record)


def pending_transactions(root, backup_root):
    protected_dir(backup_root)
    for path in sorted(backup_root.glob('BACKEND-CONFIG-BATCH-*')):
        protected_dir(path); journal = path / 'transaction.json'
        protected_file(journal)
        record = json.loads(journal.read_text())
        # Any incomplete transaction must be resolved before another update.
        need(record.get('state') in ('PENDING', 'COMMITTED', 'ROLLED_BACK'), 'Unknown configuration transaction state')
        if record['state'] == 'PENDING':
            need(record.get('root') == str(root), 'Pending configuration transaction for another application root')
            yield path, record


def recover_pending_batch(root, backup_root):
    """Installer-only API. Call only after service/radio quiescence."""
    root = Path(root).absolute(); backup_root = Path(backup_root).absolute()
    with config_authority(root):
        ensure_no_pending_release(backup_root)
        pending = list(pending_transactions(root, backup_root))
        need(len(pending) <= 1, 'Multiple pending configuration transactions require review')
        for path, record in pending: restore_batch_locked(root, path, record)
        return len(pending)


def apply_existing_batch(root, backup_root):
    """Installer-only API for existing configs. No CLI activation yet.
    Caller must first prove all relevant services and radio paths quiesced.
    Missing optional network configs are reported, never synthesized.
    A protected journal survives process interruption; recovery is explicit.
    """
    root = Path(root).absolute(); backup_root = Path(backup_root).absolute()
    need(os.geteuid() == 0, 'Configuration transaction requires root')
    protected_dir(root); protected_dir(backup_root)
    with config_authority(root):
        need(not list(pending_transactions(root, backup_root)), 'Pending configuration transaction requires recovery')
        ensure_no_pending_release(backup_root)
        changes = []; result = {}
        for kind, rel in BACKENDS.items():
            live, example = config_paths(root, rel)
            if not os.path.lexists(live): result[kind] = 'NEEDS_PROVISIONING'; continue
            st = protected_file(live); old = read_text(live); new = migration_candidate(old, read_text(example), kind)
            if new == old: result[kind] = 'UNCHANGED'; continue
            before = old.encode(); after = new.encode()
            item = {'kind':kind, 'before':digest(before), 'after':digest(after), 'mode':stat.S_IMODE(st.st_mode), 'uid':st.st_uid, 'gid':st.st_gid}
            changes.append((live,item,before,after)); result[kind] = 'MIGRATED'
        if not changes: return result, None
        # Assemble a private staging directory first. Only a fully durable
        # journal is published under the discoverable transaction prefix.
        staging = Path(tempfile.mkdtemp(prefix='.config-batch-stage-', dir=backup_root))
        transaction = backup_root / ('BACKEND-CONFIG-BATCH-' + staging.name.removeprefix('.config-batch-stage-'))
        record = {'root':str(root), 'state':'PENDING', 'entries':[item for _,item,_,_ in changes]}
        try:
            for live,item,before,after in changes:
                verify_current(live,item,(item['before'],))
                atomic_bytes(staging / (item['kind']+'.before'),before,0o600,0,0)
            write_record(staging,record)
            need(not os.path.lexists(transaction), 'Configuration backup name collision')
            os.rename(staging,transaction); fsync_directory(backup_root)
        finally:
            if staging.exists(): shutil.rmtree(staging)
        try:
            for live,item,before,after in changes:
                verify_current(live,item,(item['before'],))
                atomic_bytes(live,after,item['mode'],item['uid'],item['gid'])
                verify_current(live,item,(item['after'],))
            # Leave the journal PENDING until the enclosing installer has
            # verified every other integration step.
        except Exception:
            # Keep the durable PENDING journal if rollback itself fails.
            restore_batch_locked(root,transaction,record)
            raise
        return result, transaction


def commit_existing_batch(root, backup_root, transaction):
    """Commit only after the enclosing installer has verified integration.
    Caller must maintain quiescence until this call succeeds.
    """
    root=Path(root).absolute(); backup_root=Path(backup_root).absolute()
    transaction=Path(transaction).absolute()
    with config_authority(root):
        ensure_no_pending_release(backup_root)
        pending=list(pending_transactions(root, backup_root))
        need(len(pending)==1 and pending[0][0]==transaction, 'Wrong pending configuration transaction')
        record=pending[0][1]
        seen=set()
        for item in record['entries']:
            kind=item['kind']; need(kind in BACKENDS and kind not in seen, 'Invalid configuration journal backend'); seen.add(kind)
            live,_=config_paths(root,BACKENDS[kind])
            verify_current(live,item,(item['after'],))
            backup=transaction/(kind+'.before'); protected_file(backup)
            need(digest(backup.read_bytes())==item['before'],'Configuration backup checksum mismatch: '+kind)
        record['state']='COMMITTED'
        try: write_record(transaction,record)
        except Exception:
            record['state']='PENDING'; write_record(transaction,record)
            raise


# One enclosing release file transaction. The normal installer is not wired to
# this API until its real service/ownership fencing is proven. No public write CLI.
# Only explicitly managed regular files are supported; directories, package
# installation, symlinks (including systemd enablement), and service state need
# their own enclosing activation/recovery procedure.
RELEASE_PAYLOAD = frozenset({
    '.gitignore',
    'LICENSE',
    'README.md',
    'VERSION',
    'api/connect.php',
    'api/direct_link.php',
    'api/favorites.php',
    'api/status.php',
    'app/Support/ApiAuthGuard.php',
    'app/Support/AppAuth.php',
    'app/Support/AppCsrf.php',
    'app/Support/AppSession.php',
    'app/Support/Config.php',
    'app/Support/DeploymentContext.php',
    'app/Support/FavoritesStore.php',
    'app/Support/LifecycleAuthority.php',
    'app/Support/StatusHelperCache.php',
    'app/Support/ReflectorNative.php',
    'bin/alltune2-backend-config-migrate.py',
    'bin/alltune2-dmr-lifecycle.sh',
    'bin/alltune2-dmr-process.py',
    'bin/alltune2-host-lists.py',
    'bin/alltune2-m17-recovery.sh',
    'bin/alltune2-native-config-check.py',
    'bin/alltune2-native-control.py',
    'bin/alltune2-private-link.sh',
    'bin/alltune2-reflector-lifecycle.py',
    'bin/alltune2-reflector-request.py',
    'bin/alltune2-status-cache-refresh.php',
    'bin/dstar_target.py',
    'bin/ysf_target.py',
    'bmtd/alltune2-bmtd-helper.sh',
    'bmtd/bin/bmtd',
    'bmtd/bin/bmtdamd',
    'bmtd/config/bmtd.ini.example',
    'bmtd/docs/BMTD-COPYRIGHT-NOTICE.md',
    'config.ini.example',
    'data/favorites.example.txt',
    'docs/.gitkeep',
    'docs/configuration.md',
    'dstard/bin/dstard-amd64',
    'dstard/bin/dstard-arm64',
    'dstard/config/dstard.ini.example',
    'install/apache/alltune2-security.conf',
    'install/native_setup.py',
    'install/sudoers/alltune2-native-reflectors',
    'install/systemd/alltune2-reflector@.service',
    'ipsc3/alltune2-ipsc3d-helper.sh',
    'ipsc3/bin/ipsc3d-amd64',
    'ipsc3/bin/ipsc3d-arm64',
    'ipsc3/config/ipsc3d.ini.example',
    'ipsc3/docs/IPSC3D-COPYRIGHT-NOTICE.md',
    'logs/.gitkeep',
    'm17d/alltune2-m17d-helper.sh',
    'm17d/alltune2-m17d-runner.sh',
    'm17d/bin/m17amd64',
    'm17d/bin/m17d-arm64',
    'm17d/config/m17d.ini.example',
    'm17d/docs/M17D-COPYRIGHT-NOTICE.md',
    'nxdnd/bin/nxdnd-amd64',
    'nxdnd/bin/nxdnd-arm64',
    'nxdnd/config/nxdnd.ini.example',
    'p25d/bin/p25d-amd64',
    'p25d/bin/p25d-arm64',
    'p25d/config/p25d.ini.example',
    'public/alltune2_ribbon_bar.php',
    'public/assets/css/style.css',
    'public/assets/js/app.js',
    'public/assets/js/theme.js',
    'public/favorites.php',
    'public/index.php',
    'public/login.php',
    'public/logout.php',
    'screenshot-light.png',
    'screenshot.png',
    'setup_alltune2.sh',
    'tgif/alltune2-tgifd-helper.sh',
    'tgif/bin/tgifd',
    'tgif/bin/tgifdamd',
    'tgif/config/tgifd.ini.example',
    'tgif/docs/TGIFD-COPYRIGHT-NOTICE.md',
    'tools/alltune2_set_admin_password.php',
    'tree.txt',
    'ysfd/bin/ysfd-amd64',
    'ysfd/bin/ysfd-arm64',
    'ysfd/config/ysfd.ini.example',
})
# Private host data is never part of the public payload. The one-time
# installer may seed missing files, with the same file transaction/rollback.
# Retain old paths for reading existing recovery journals only.
LEGACY_RELEASE_HOSTS = frozenset(
    f'{backend}/config/{name}' for backend,names in {
        'p25d':('P25Hosts.txt','P25HostsLocal.txt'),
        'nxdnd':('NXDNHosts.txt','NXDNHostsLocal.txt'),
        'ysfd':('YSFHosts.txt','FCSRooms.txt'),
        'dstard':('DPlus_Hosts.txt','DExtra_Hosts.txt','DCS_Hosts.txt','XLX_DStar_Hosts.txt'),
    }.items() for name in names)
RELEASE_HOSTS = frozenset(p.replace('/config/', '/hostfiles/') for p in LEGACY_RELEASE_HOSTS)
RELEASE_APP = RELEASE_PAYLOAD | frozenset(BACKENDS.values()) | RELEASE_HOSTS | LEGACY_RELEASE_HOSTS | {'config.ini'}
RELEASE_SYSTEM = frozenset({
    'etc/systemd/system/alltune2-reflector@.service',
    'etc/sudoers.d/alltune2-native-reflectors',
    'etc/sudoers.d/alltune2-asterisk', 'etc/sudoers.d/alltune2-asterisk-service',
    'etc/sudoers.d/alltune2-bmtd', 'etc/sudoers.d/alltune2-tgifd',
    'etc/sudoers.d/alltune2-ipsc3d', 'etc/sudoers.d/alltune2-m17d',
    'etc/sudoers.d/alltune2-mmdvm-bridge', 'etc/sudoers.d/alltune2-ysfgateway',
    'etc/apache2/conf-available/alltune2-security.conf',
    'etc/apache2/conf-available/alltune2-polling.conf',
    *('etc/logrotate.d/alltune2-'+kind for kind in BACKENDS),
})


def release_path(root, system_root, key):
    scope, sep, rel = key.partition(':')
    need(sep and ((scope == 'app' and rel in RELEASE_APP) or
                  (scope == 'system' and rel in RELEASE_SYSTEM)),
         'Unmanaged release path')
    base = root if scope == 'app' else system_root
    path = base / rel
    # All parents up to the selected root must be protected; the transaction
    # does not create directories or convert their permissions.
    for parent in path.parents:
        protected_dir(parent)
        if parent == base: break
    return path


def file_state(path):
    if not os.path.lexists(path): return None
    s = protected_file(path)
    need(stat.S_IMODE(s.st_mode) <= 0o777, 'Unsupported special permission bits: '+path.name)
    return {'sha256': digest(path.read_bytes()), 'mode': stat.S_IMODE(s.st_mode),
            'uid': s.st_uid, 'gid': s.st_gid}


def release_state(data, mode, uid=0, gid=0):
    need(isinstance(data, bytes) and type(mode) is int and 0 <= mode <= 0o777 and not mode & 0o022,
         'Unsafe release replacement data or mode')
    need(uid == 0 and type(gid) is int and gid >= 0, 'Unsafe release ownership')
    return {'sha256':digest(data), 'mode':mode, 'uid':uid, 'gid':gid}


def ensure_no_pending_release(backup_root):
    protected_dir(backup_root)
    for tx in backup_root.glob('RELEASE-FILES-*'):
        protected_dir(tx); journal=tx/'transaction.json'; protected_file(journal)
        need(json.loads(journal.read_text()).get('state') in ('COMMITTED','ROLLED_BACK'),
             'Pending or invalid release transaction requires recovery')


def release_pending(root, system_root, backup_root, physical_root):
    protected_dir(backup_root)
    pending = []
    for tx in sorted(backup_root.glob('RELEASE-FILES-*')):
        protected_dir(tx); journal = tx / 'transaction.json'; protected_file(journal)
        record = json.loads(journal.read_text())
        need(record.get('state') in ('PENDING','COMMITTED','ROLLED_BACK'), 'Invalid release journal state')
        if record['state'] == 'PENDING':
            need(record.get('root') == str(root) and record.get('system_root') == str(system_root) and record.get('physical_root') == str(physical_root),
                 'Pending release for different root')
            pending.append((tx, record))
    need(len(pending) <= 1, 'Multiple pending release transactions require review')
    return pending


@contextlib.contextmanager
def release_authority(root, physical_root, quiescence):
    # The caller supplies the already verified physical root (DEV historically
    # shares production's radio lock). Acquire both without waiting or replacing
    # inodes. The callback MUST verify stopped ingress, controllers and idle
    # physical endpoints; a lock alone is not a substitute. No public CLI.
    with contextlib.ExitStack() as stack:
        for directory in sorted({root, physical_root}):
            stack.enter_context(config_authority(directory))
        need(quiescence() is True, 'Installer quiescence not verified')
        yield


def set_release_file(path, data, state):
    if state is None:
        if os.path.lexists(path):
            protected_file(path); path.unlink(); fsync_directory(path.parent)
    else:
        need(digest(data) == state['sha256'], 'Release payload checksum mismatch')
        atomic_bytes(path, data, state['mode'], state['uid'], state['gid'])
    need(file_state(path) == state, 'Release replacement verification failed: ' + path.name)


def release_entries(root, system_root, tx, record, rollback):
    # Preflight every file, including both backup and desired payload, before
    # touching any file on recovery. Refuse unrelated administrator edits.
    entries = record.get('entries'); seen = set(); ready = []
    need(isinstance(entries,list) and len(entries) <= len(RELEASE_APP)+len(RELEASE_SYSTEM), 'Invalid release journal')
    # An empty journal is valid only for an explicitly recorded service-only
    # transaction. Ordinary file transactions must still contain file entries.
    need((not entries and record.get('service_only') is True) or
         (bool(entries) and 'service_only' not in record), 'Invalid release journal')
    for i,item in enumerate(entries):
        key = item['key']; need(key not in seen, 'Duplicate release entry'); seen.add(key)
        path = release_path(root,system_root,key)
        before,after = item['before'],item['after']
        for label,state in (('before',before),('after',after)):
            if state is None: continue
            payload = tx / f'{i}.{label}'; protected_file(payload)
            data = payload.read_bytes()
            need(release_state(data,state['mode'],state['uid'],state['gid']) == state,'Release payload verification failed: '+path.name)
        need(file_state(path) in ((before,after) if rollback else (after,)), 'Unexpected release file: '+path.name)
        data = (tx/f'{i}.before').read_bytes() if before is not None else b''
        ready.append((path,before,data))
    return ready


def restore_release_locked(root, system_root, tx, record):
    need(record['state']=='PENDING','Inactive release transaction')
    ready = release_entries(root,system_root,tx,record,True)
    for path,before,data in reversed(ready):
        if file_state(path) != before: set_release_file(path,data,before)
    record['state']='ROLLED_BACK'; write_record(tx,record)


def plan_payload_edits(root, system_root, payload, baseline, system_edits):
    """Read-only planning from an explicitly supplied verified release baseline.
    Source inventory must exactly match the production payload. The caller must
    authenticate the baseline/payload and hold the installation fence before
    applying. Private files are never enumerated as replacement inputs.
    Existing target directories must already have been provisioned safely.
    """
    root,system_root,payload,baseline=map(lambda p:Path(p).absolute(),(root,system_root,payload,baseline))
    def inventory(tree):
        protected_dir(tree); out=set()
        for parent,dirs,files in os.walk(tree,followlinks=False):
            for name in dirs: protected_dir(Path(parent)/name)
            for name in files:
                p=Path(parent)/name; protected_file(p); out.add(p.relative_to(tree).as_posix())
        return out
    desired=inventory(payload); prior=inventory(baseline)
    need(desired==RELEASE_PAYLOAD,'Release payload inventory mismatch')
    need(prior<=RELEASE_PAYLOAD,'Unexpected baseline payload entry; explicit retirement required')
    edits=[]
    for rel in sorted(desired):
        key='app:'+rel; target=release_path(root,system_root,key)
        old=file_state(target)
        if rel in prior:
            need(old is not None and old['sha256']==digest((baseline/rel).read_bytes()),'Unexpected original payload: '+rel)
        else:
            need(old is None,'Unexpected new payload destination: '+rel)
        raw=(payload/rel).read_bytes()
        # Unchanged files retain actual installed metadata. Changed executable
        # payloads remain executable; read-only source/documents are readable.
        mode=0o755 if (rel.endswith(('.py','.sh')) or '/bin/' in rel) else 0o644
        gid=0
        if old is not None and old['sha256']==digest(raw):mode,gid=old['mode'],old['gid']
        edits.append((key,old,raw,mode,gid))
    for edit in system_edits:
        need(edit[0].startswith('system:'),'System integration edit required')
        edits.append(edit)
    return edits


def validated_new_backend(kind, supplied, template, *, allow_unconfigured=False):
    """Validate private configuration before service mutation and again at write time.

    The opt-in unconfigured policy is for an installer that also prevents
    unconfigured network activation. It accepts only recognized missing values,
    never a malformed supplied identity, and never relaxes audio endpoints.
    """
    raw,gid=supplied
    need(isinstance(raw,bytes) and len(raw)<=1024*1024 and type(gid) is int and gid>=0,'Invalid private configuration input')
    need(raw!=template.encode(),'Example is not a provisioned configuration')
    new=migration_candidate(raw.decode('utf-8'),template,kind).encode()
    c=parse(new.decode('utf-8'))
    def value(section,key):
        return c.get(section,key,fallback='').strip().strip(chr(34)).strip(chr(39)).strip()
    def required(section,key,valid,message):
        v=value(section,key)
        if allow_unconfigured and provisioning_placeholder(v): return
        need(valid(v),message)
    required('identity','callsign',lambda v: re.fullmatch(r'[A-Z0-9/]{3,10}',v.upper()) is not None and any(x.isdigit() for x in v) and v.upper() not in ('N0CALL','YOURCALL','TEST01'),'Unverified private callsign')
    if kind in ('p25d','nxdnd'):
        required('identity','source_id',lambda v: re.fullmatch(r'[0-9]{1,8}',v) is not None and 1<=int(v)<=(65519 if kind=='nxdnd' else 0xffffff),'Invalid private source ID')
    if kind in ('bmtd','tgifd','ipsc3d'):
        for field in ('dmr_id','hotspot_radio_id'):
            required('identity',field,lambda v: re.fullmatch(r'[1-9][0-9]{6}' if field=='dmr_id' else r'[1-9][0-9]{6,8}',v) is not None,'Unverified DMR identity: '+field)
        section,key={'bmtd':('brandmeister','password'),'tgifd':('tgif','security_key'),'ipsc3d':('ipsc3','security_key')}[kind]
        required(section,key,lambda v:not provisioning_placeholder(v),'Missing private network credential: '+kind)
    if kind in ('bmtd','tgifd','ipsc3d','m17d'):
        for field in ('mynode','private_node'):
            need(re.fullmatch(r'[1-9][0-9]{0,9}',value('private_node',field)) is not None,'Unverified private node setting: '+field)
        need(value('private_node','mynode')!=value('private_node','private_node'),'Private node must differ from main node')
    need(value('native_audio','usrp_host')=='127.0.0.1','Native audio must use loopback')
    ports=[]
    for field in ('usrp_listen_port','usrp_send_port'):
        v=value('native_audio',field)
        need(re.fullmatch(r'[0-9]{1,5}',v) is not None and 1<=int(v)<=65535,'Invalid native audio port: '+field)
        ports.append(int(v))
    need(ports[0]!=ports[1],'Native audio ports must differ')
    return new,gid


def preflight_new_configs(root, edits, supplied, provisioned_main=None, *, allow_unconfigured=False):
    """Read-only preflight for new INIs and exact upgrade migration candidates.

    The transaction repeats validation before writing. No credential values
    appear in diagnostics, and existing customized settings are not replaced.
    """
    root=Path(root).absolute()
    proposed={key[4:-8]:data.decode('utf-8') for key,_,data,_,_ in edits
              if key in {'app:'+rel+'.example' for rel in (*BACKENDS.values(),'config.ini')} and data is not None}
    for kind,rel in BACKENDS.items():
        live,example=config_paths(root,rel)
        template=proposed.get(rel,read_text(example))
        if live.exists():
            discovered=None
            if kind in supplied:
                raw,gid=supplied[kind]
                need(isinstance(raw,bytes) and len(raw)<=1024*1024 and type(gid) is int and gid>=0,'Invalid private configuration input')
                need(raw!=template.encode(),'Example is not a provisioned configuration')
                discovered=raw.decode('utf-8')
            # Catch schema errors/conflicting discovered values BEFORE a service
            # drain, not only during the write/rollback phase.
            migration_candidate(read_text(live),template,kind,discovered=discovered)
            continue
        need(kind in supplied,'Backend configuration provisioning required: '+kind)
        validated_new_backend(kind,supplied[kind],template,allow_unconfigured=allow_unconfigured)
    main=root/'config.ini'; example=root/'config.ini.example'
    if provisioned_main is not None:
        raw,gid=provisioned_main
        need(isinstance(raw,bytes) and len(raw)<=1024*1024 and type(gid) is int and gid>=0,'Invalid private main configuration input')
        protected_file(example)
        if os.path.lexists(main): protected_file(main)
        validated_main_candidate(read_text(main) if main.exists() else None,raw.decode('utf-8'),proposed.get('config.ini',read_text(example)))
    return True


def apply_release_files(root, system_root, backup_root, physical_root, edits, quiescence, *, provisioned_configs=None, provisioned_main=None, journal_unchanged=False, allow_unconfigured=False):
    """Staged installer file phase, not service activation. Edits are tuples
    (managed key, expected original state or None, replacement bytes or None,
    replacement mode, replacement group). Existing INIs are migrated in the
    same journal. Explicit private input may create missing newer INIs and
    missing local host data, or supply verified missing fields for existing INIs;
    the caller must validate provenance and semantics.
    No separate CP68 batch may be pending. Unknown prior bytes
    may not be overwritten; caller supplies exact expected original state.
    """
    root,system_root,backup_root,physical_root = map(lambda p:Path(p).absolute(),(root,system_root,backup_root,physical_root))
    need(os.geteuid()==0,'Release transaction requires root')
    supplied = {} if provisioned_configs is None else provisioned_configs
    need(isinstance(supplied,dict) and set(supplied)<=set(BACKENDS),'Invalid provisioned configuration inventory')
    with release_authority(root,physical_root,quiescence):
        need(not release_pending(root,system_root,backup_root,physical_root),'Pending release requires recovery')
        services=service_pending(backup_root)
        need(not services or services[0][1]['phase']=='DRAINED','Service transaction not drained for file installation')
        need(not list(pending_transactions(root,backup_root)),'Pending configuration transaction requires recovery')
        changes = []; seen = set(); states = {}; new_examples = {}
        for key,expected,data,mode,gid in edits:
            need(key not in seen and key not in ({'app:'+p for p in BACKENDS.values()} | {'app:config.ini'}),'Duplicate or independently edited private config')
            seen.add(key); path = release_path(root,system_root,key); old = file_state(path)
            need(old == expected,'Unexpected pre-install file: '+path.name)
            if key.startswith('app:'):
                need(key[4:] not in LEGACY_RELEASE_HOSTS, 'Legacy config-directory host paths are recovery-only')
            if key.startswith('app:') and key[4:] in RELEASE_HOSTS:
                need(old is None and data is not None and isinstance(data,bytes) and len(data)<=4*1024*1024 and b'\0' not in data,'Refusing to replace or remove existing private host data')
                data.decode('utf-8-sig')
            after = None if data is None else release_state(data,mode,0,gid)
            if key in {'app:'+p+'.example' for p in BACKENDS.values()}:
                need(data is not None,'Cannot remove backend configuration example')
                new_examples[key[4:-8]]=data.decode('utf-8')
                parse(new_examples[key[4:-8]])
            if key=='app:config.ini.example':
                need(data is not None,'Cannot remove main configuration example')
                new_examples['config.ini']=data.decode('utf-8')
                flat_values(new_examples['config.ini'])
            if old != after: changes.append((key,path,old,after,data))
        for kind,rel in BACKENDS.items():
            live=root/rel; example=Path(str(live)+'.example')
            for directory in (root,live.parent.parent,live.parent): protected_dir(directory)
            old=file_state(live)
            if rel not in new_examples: protected_file(example)
            if old is None:
                if kind not in supplied: states[kind]='NEEDS_PROVISIONING'; continue
                template=new_examples[rel] if rel in new_examples else read_text(example)
                new,gid=validated_new_backend(kind,supplied[kind],template,allow_unconfigured=allow_unconfigured)
                after=release_state(new,0o640,0,gid)
                changes.append(('app:'+rel,live,None,after,new));states[kind]='PROVISIONED';continue
            before = live.read_bytes(); template = new_examples[rel] if rel in new_examples else read_text(example)
            discovered = None
            if kind in supplied:
                raw,gid=supplied[kind]
                need(isinstance(raw,bytes) and len(raw)<=1024*1024 and type(gid) is int and gid>=0,'Invalid private configuration input')
                need(raw!=template.encode(),'Example is not a provisioned configuration')
                discovered=raw.decode('utf-8')
            new = migration_candidate(read_text(live),template,kind,discovered=discovered).encode()
            if before == new: states[kind]='UNCHANGED'; continue
            after = release_state(new,old['mode'],old['uid'],old['gid'])
            changes.append(('app:'+rel,live,old,after,new)); states[kind]='MIGRATED'
        if provisioned_main is not None:
            raw,gid=provisioned_main
            need(isinstance(raw,bytes) and len(raw)<=1024*1024 and type(gid) is int and gid>=0,'Invalid private main configuration input')
            main=root/'config.ini'; old=file_state(main)
            example_path=root/'config.ini.example'
            if 'config.ini' not in new_examples: protected_file(example_path)
            template=new_examples['config.ini'] if 'config.ini' in new_examples else read_text(example_path)
            before=read_text(main) if old is not None else None
            new=validated_main_candidate(before,raw.decode('utf-8'),template).encode()
            after=release_state(new,old['mode'],old['uid'],old['gid']) if old is not None else release_state(new,0o640,0,gid)
            if old != after: changes.append(('app:config.ini',main,old,after,new))
        if not changes:
            if not journal_unchanged: return states,None
            # A coordinated service repair may have no file changes. Preserve
            # the durable commit binding, but do not copy unchanged private files.
            need(len(services)==1 and services[0][1]['phase']=='DRAINED' and
                 all(s=='UNCHANGED' for s in states.values()),
                 'Service-only journal requires drained services and complete configuration')
        staging = Path(tempfile.mkdtemp(prefix='.release-files-stage-',dir=backup_root))
        tx = backup_root / ('RELEASE-FILES-'+staging.name.removeprefix('.release-files-stage-'))
        record = {'root':str(root),'system_root':str(system_root),'physical_root':str(physical_root),'state':'PENDING',
                  'entries':[{'key':key,'before':old,'after':after} for key,_,old,after,_ in changes]}
        if not changes: record['service_only']=True
        try:
            for i,(_,path,old,after,data) in enumerate(changes):
                need(file_state(path)==old,'File changed during release preparation')
                if old is not None:
                    raw=path.read_bytes(); need(digest(raw)==old['sha256'],'Original changed during backup')
                    atomic_bytes(staging/f'{i}.before',raw,0o600,0,0)
                if after is not None: atomic_bytes(staging/f'{i}.after',data,0o600,0,0)
            write_record(staging,record)
            need(not os.path.lexists(tx),'Release transaction name collision')
            os.rename(staging,tx); fsync_directory(backup_root)
        finally:
            if staging.exists(): shutil.rmtree(staging)
        try:
            for _,path,old,after,data in changes:
                need(file_state(path)==old,'File changed during installation')
                set_release_file(path,data,after)
            need(quiescence() is True,'Installer quiescence lost after file replacement')
        except Exception:
            # If quiescence was lost, leave the journal pending instead of
            # restoring files while unknown processes may be using them.
            if quiescence() is True: restore_release_locked(root,system_root,tx,record)
            raise
        return states,tx


def finish_release_files(root, system_root, backup_root, physical_root, quiescence, *, commit=False, verify=None, transaction=None):
    root,system_root,backup_root,physical_root = map(lambda p:Path(p).absolute(),(root,system_root,backup_root,physical_root))
    with release_authority(root,physical_root,quiescence):
        pending=release_pending(root,system_root,backup_root,physical_root)
        if not pending: return False
        tx,record=pending[0]
        services=service_pending(backup_root)
        need(not services or services[0][1]['phase']!='COMMIT_DECIDED', 'Coordinated commit already decided; roll forward only')
        if commit:
            need(not services, 'Active service transaction requires coordinated commit')
            need(transaction is not None and Path(transaction).absolute() == tx,'Wrong pending release transaction')
            release_entries(root,system_root,tx,record,False)
            need(verify is not None and verify() is True,'Release integration verification not confirmed')
            need(quiescence() is True,'Installer quiescence lost before commit')
            release_entries(root,system_root,tx,record,False)
            record['state']='COMMITTED'; write_record(tx,record)
        else: restore_release_locked(root,system_root,tx,record)
        return True


# Staged service transaction. No public mutation CLI. The outer installer
# MUST provide a persistent ingress/boot fence and a physical-idle verifier.
# Neither a stopped web service nor this journal alone proves radio quiescence.
SERVICE_INGRESS = 'apache2.service'
SERVICE_NEW = tuple('alltune2-reflector@'+n+'.service' for n in ('p25d','nxdnd','ysfd','dstard'))
SERVICE_UNITS = (SERVICE_INGRESS, *SERVICE_NEW)
SERVICE_ABSENT = {'load':'not-found','active':'inactive','enabled':'absent'}


def apache_worker_pids(run=subprocess.run, proc_root=Path('/proc')):
    """Conservative observation of Debian apache2 processes, including old workers.
    A failed inventory is never equivalent to an empty inventory.
    """
    result = run(['/usr/bin/pgrep','-x','apache2'], text=True, capture_output=True,
                 timeout=10, check=False)
    need(result.returncode in (0,1) and not result.stderr.strip(), 'Apache process inventory unavailable')
    pids = result.stdout.split()
    need((result.returncode==0 and bool(pids)) or (result.returncode==1 and not pids), 'Invalid Apache process inventory')
    need(all(p.isascii() and p.isdecimal() and int(p)>0 for p in pids), 'Invalid Apache PID')
    live=[]
    for pid in pids:
        try:
            raw=(proc_root/pid/'stat').read_text()
        except FileNotFoundError:
            continue # process exited between pgrep and procfs observation
        fields=raw.rsplit(')',1)
        need(len(fields)==2 and fields[0]==pid+' (apache2' and bool(fields[1].split()), 'Apache process identity changed')
        if fields[1].split()[0] not in ('Z','X'):live.append(int(pid))
    return tuple(sorted(set(live)))


def validate_apache_modules(output):
    modules=set(re.findall(r'^\s*([a-zA-Z0-9_]+_module)\s+\((?:shared|static)\)\s*$',output,re.M))
    need({'php_module','mpm_prefork_module'} <= modules,
         'Apache drain requires verified in-process PHP and prefork')
    # Debian prefork mod_cgi runs ordinary CGI requests through an Apache
    # worker, which remains in the graceful-drain inventory until the request
    # finishes. Merely loading mod_cgi is not evidence of a persistent
    # external request handler. Keep the external-dispatch safeguards and
    # the independent process, service, detached-worker and radio checks.
    blocked = modules & {'proxy_fcgi_module','fcgid_module','cgid_module','fastcgi_module','actions_module'}
    need(not blocked, 'External request handlers prevent safe Apache drain: '+', '.join(sorted(blocked)))


def drain_apache(state, inventory, check_handler, graceful_stop, *, timeout=180, clock=time.monotonic, sleep=time.sleep):
    """No forced stop, kill or restart on timeout. The caller retains its
    persistent ingress fence and journal. Requires independent outer lock.
    Verify no live Apache worker AND inactive service, not just systemctl.
    """
    initial=state()
    need(initial['load']=='loaded', 'Apache service unavailable')
    if initial['active']=='active':
        check_handler()
        need(bool(inventory()), 'Active Apache has no verified process')
        graceful_stop()
    else:
        need(initial['active']=='inactive' and not inventory(), 'Inactive Apache still has live processes')
    deadline=clock()+timeout
    while True:
        if not inventory():
            try: stopped=state()['active']=='inactive'
            except RuntimeError: stopped=False # manager may still be deactivating
            if stopped and not inventory():return True
        need(clock()<deadline, 'Apache graceful drain not verified; no forced stop')
        sleep(min(.25,max(0,deadline-clock())))


def prepare_apache_drain(inventory, parent, reload, *, timeout=30, clock=time.monotonic, sleep=time.sleep):
    """Apply the persistent fence before signalling shutdown. Old workers
    must finish before shutdown is attempted. A timeout here does not put the
    Apache parent into its irreversible graceful-stop state. The subsequent
    full drain is still required: this is not a substitute for it.
    """
    main = parent()
    before = set(inventory())
    need(main in before, 'Apache parent unavailable before maintenance reload')
    old = before - {main}
    reload()
    deadline = clock()+timeout
    while True:
        current = set(inventory())
        need(parent()==main and main in current, 'Apache parent changed during maintenance reload')
        if not (current & old) and (not old or current - {main}):return True
        need(clock()<deadline, 'Apache maintenance reload could not drain existing requests; shutdown not attempted. Close active web sessions and retry.')
        sleep(min(.25,max(0,deadline-clock())))


class SystemdServices:
    """Strict systemctl adapter; no shell, arbitrary unit names or --now."""
    def __init__(self, run=None):
        self.run = run or subprocess.run

    def command(self, *args):
        return self.run(['/usr/bin/systemctl', '--no-pager', '--no-ask-password', *args],
                        text=True, capture_output=True, timeout=180, check=False,
                        env={**os.environ, 'LC_ALL':'C', 'SYSTEMD_COLORS':'0'})

    def state(self, unit):
        need(unit in SERVICE_UNITS, 'Unmanaged service')
        r = self.command('show', '--property=Id,LoadState,ActiveState,UnitFileState,Job', unit)
        fields = {}
        for line in r.stdout.splitlines():
            key, sep, val = line.partition('=')
            need(sep and key not in fields, 'Invalid systemd observation')
            fields[key] = val
        need(fields.get('Id') == unit and fields.get('Job') in ('', '0'), 'Service identity or pending job unverified: '+unit)
        if fields.get('LoadState') == 'not-found':
            need(r.returncode in (0,1) and fields.get('ActiveState')=='inactive' and not fields.get('UnitFileState'), 'Ambiguous missing service: '+unit)
            return dict(SERVICE_ABSENT)
        need(r.returncode == 0 and fields.get('LoadState')=='loaded', 'Service load state unverified: '+unit)
        need(fields.get('ActiveState') in ('active','inactive') and fields.get('UnitFileState') in ('enabled','disabled'), 'Unsupported service state: '+unit)
        return {'load':'loaded','active':fields['ActiveState'],'enabled':fields['UnitFileState']}

    def action(self, verb, unit):
        need(unit in SERVICE_UNITS and verb in ('start','stop','enable','disable'), 'Unmanaged service action')
        need(not (verb=='stop' and unit==SERVICE_INGRESS),'Use verified graceful Apache drain')
        r = self.command(verb, unit)
        need(r.returncode==0, 'Service command failed: '+verb+' '+unit)

    def drain_ingress(self, report=None):
        if report is None:
            report=lambda message: print(message,flush=True) if os.environ.get('INSTALLER_MODE','quiet')=='verbose' else None
        def ctl(*args):
            result=self.run(['/usr/sbin/apache2ctl',*args],text=True,capture_output=True,
                            timeout=30,check=False,env={**os.environ,'LC_ALL':'C'})
            need(result.returncode==0,'Apache command failed: '+args[0])
            return result.stdout
        def check_handler():
            ctl('configtest');validate_apache_modules(ctl('-M'))
        inventory=lambda:apache_worker_pids(self.run)
        state=lambda:self.state(SERVICE_INGRESS)
        if state()['active']=='active':
            check_handler()
            def parent():
                r=self.command('show','--property=MainPID','--value',SERVICE_INGRESS)
                need(r.returncode==0 and re.fullmatch(r'[1-9][0-9]*',r.stdout.strip()) is not None,'Apache parent PID unavailable')
                return int(r.stdout.strip())
            def reload():
                r=self.command('reload',SERVICE_INGRESS)
                need(r.returncode==0,'Apache maintenance reload failed')
            includes=ctl('-t','-D','DUMP_INCLUDES')
            need(any(line.strip().endswith('/'+FENCE_CONF) for line in includes.splitlines()),'Apache maintenance fence not included in configuration')
            report('Applying Apache maintenance fence and draining existing requests.')
            prepare_apache_drain(inventory,parent,reload)
            report('Existing Apache requests drained; stopping Apache gracefully.')
        return drain_apache(state, inventory, check_handler,
                            lambda:ctl('-k','graceful-stop'),timeout=30)

    def reload(self):
        need(self.command('daemon-reload').returncode==0, 'Systemd reload failed')

    def ready(self, unit, root=Path('/var/www/html/alltune2'), *, runtime=Path('/run'), proc_root=Path('/proc')):
        """Actual platform readiness callback for the coordinated installer.

        Observational only: no controller request, shared lifecycle lock or
        service action. Safe during the coordinated commit's held radio lock.
        An active Type=notify unit alone is not sufficient: its idle status
        and listener must belong to the observed service process.
        """
        need(unit in SERVICE_UNITS, 'Unmanaged readiness observation')
        need(self.state(unit)['active']=='active','Service not active: '+unit)
        if unit==SERVICE_INGRESS:
            for args in (('configtest',),('-M',)):
                result=self.run(['/usr/sbin/apache2ctl',*args],text=True,capture_output=True,
                                timeout=30,check=False,env={**os.environ,'LC_ALL':'C'})
                need(result.returncode==0,'Apache readiness validation failed')
                if args==('-M',):validate_apache_modules(result.stdout)
            need(bool(apache_worker_pids(self.run,proc_root)), 'Apache process inventory empty')
            return True
        kind=unit.removeprefix('alltune2-reflector@').removesuffix('.service')
        def main_pid():
            r=self.command('show','--property=MainPID,Result,SubState',unit)
            fields={}
            for row in r.stdout.splitlines():
                k,sep,v=row.partition('=');need(sep and k not in fields,'Invalid controller readiness response');fields[k]=v
            need(r.returncode==0 and set(fields)=={'MainPID','Result','SubState'} and
                 fields['Result']=='success' and fields['SubState']=='running' and
                 re.fullmatch(r'[1-9][0-9]*',fields['MainPID']) is not None,'Controller process not ready: '+kind)
            return int(fields['MainPID'])
        pid=main_pid()
        identity=controller_idle_ready(Path(root),kind,pid,runtime=Path(runtime),proc_root=Path(proc_root))
        need(main_pid()==pid and self.state(unit)['active']=='active','Controller changed during readiness observation: '+kind)
        need(controller_process_identity(Path(root),kind,pid,Path(proc_root))==identity,'Controller process replaced during readiness observation: '+kind)
        return True


def controller_process_identity(root,kind,pid,proc_root):
    need(kind in ('p25d','nxdnd','ysfd','dstard') and type(pid) is int and pid>0,'Invalid controller identity')
    p=proc_root/str(pid)
    row=(p/'stat').read_text().rsplit(')',1)[1].split()
    need(len(row)>19 and row[0] not in ('Z','X','x','T','t'),'Controller process not runnable: '+kind)
    expected=root/'bin/alltune2-reflector-lifecycle.py';protected_file(expected)
    argv=(p/'cmdline').read_bytes().split(b'\0')
    need(argv==[b'/usr/bin/python3',b'-I',b'-B',os.fsencode(expected),kind.encode(),b''],'Unexpected controller command line: '+kind)
    need(os.readlink(p/'exe')==os.path.realpath('/usr/bin/python3'),'Unexpected controller executable: '+kind)
    status=(p/'status').read_text().splitlines()
    uids=[r.split()[1:] for r in status if r.startswith('Uid:')]
    need(uids==[['0','0','0','0']],'Controller not root-owned: '+kind)
    return row[19]


def controller_idle_ready(root,kind,pid,*,runtime=Path('/run'),proc_root=Path('/proc'),clock=time.time):
    """Verify a live idle observation and its Unix listener against the PID.

    Verify both the pathname metadata and the kernel socket inode. The file
    inode of a Unix socket pathname is NOT the kernel socket inode.
    """
    identity=controller_process_identity(root,kind,pid,proc_root)
    directory=runtime/('alltune2-'+kind);protected_dir(directory)
    observation=directory/(kind+'-status.json');protected_file(observation)
    need(observation.stat().st_size<=8192,'Controller status too large: '+kind)
    v=json.loads(observation.read_text())
    need(isinstance(v,dict) and set(v)=={'phase','message','target','mode','rx','tx','pid','updated'} and
         v['phase']=='idle' and v['target']==v['mode']=='' and isinstance(v['message'],str) and
         type(v['pid']) is int and v['pid']==0 and v['rx'] is False and v['tx'] is False and
         type(v['updated']) in (int,float) and -1<=clock()-v['updated']<=4,
         'Controller not freshly observed idle: '+kind)
    path=directory/(kind+'-control.sock');st=path.lstat()
    need(stat.S_ISSOCK(st.st_mode) and st.st_uid==0 and stat.S_IMODE(st.st_mode)==0o600 and path.resolve()==path,
         'Untrusted controller socket: '+kind)
    # Linux exposes listening AF_UNIX stream sockets with SO_ACCEPTCON flag
    # 00010000, type 0001, state 01. Refuse ambiguous listeners.
    rows=[r.split(maxsplit=7) for r in (proc_root/'net/unix').read_text().splitlines()[1:]]
    matches=[r for r in rows if len(r)==8 and r[7]==str(path) and r[3:6]==['00010000','0001','01']]
    need(len(matches)==1 and matches[0][6].isdecimal(),'Controller listener not uniquely verified: '+kind)
    wanted='socket:['+matches[0][6]+']';descriptors=[]
    for fd in (proc_root/str(pid)/'fd').iterdir():
        try:descriptors.append(os.readlink(fd))
        except FileNotFoundError:continue
    need(descriptors.count(wanted)==1,'Controller listener not owned by service PID: '+kind)
    need(os.path.samestat(path.lstat(),st) and controller_process_identity(root,kind,pid,proc_root)==identity,
         'Controller identity changed during observation: '+kind)
    return identity


def service_snapshot(manager):
    result = {unit:manager.state(unit) for unit in SERVICE_UNITS}
    need(result[SERVICE_INGRESS]['load']=='loaded','Apache ingress service unavailable')
    return result


@contextlib.contextmanager
def service_journal_lock(backup_root):
    backup_root = Path(backup_root).absolute(); protected_dir(backup_root)
    fd=os.open(backup_root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        need(os.path.samestat(backup_root.lstat(),os.fstat(fd)), 'Service backup directory changed')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield backup_root
    finally: os.close(fd)


def service_pending(backup_root):
    pending=[]
    for tx in sorted(backup_root.glob('SERVICE-STATE-*')):
        protected_dir(tx); path=tx/'transaction.json'; protected_file(path)
        r=json.loads(path.read_text())
        need(r.get('state') in ('PENDING','COMMITTED','ROLLED_BACK'), 'Invalid service journal state')
        need(set(r.get('before',{}))==set(SERVICE_UNITS), 'Invalid service journal inventory')
        need(all(s==SERVICE_ABSENT or (set(s)=={'load','active','enabled'} and s['load']=='loaded' and s['active'] in ('active','inactive') and s['enabled'] in ('enabled','disabled')) for s in r['before'].values()), 'Invalid service journal state values')
        if r['state']=='PENDING': pending.append((tx,r))
    need(len(pending)<=1, 'Multiple service journals require review')
    return pending


def begin_service_transaction(backup_root, manager, fence):
    """Record originals before the first stop. Caller must establish a real
    persistent fence (not implemented here). Never infer that it exists."""
    with service_journal_lock(backup_root) as root:
        need(fence() is True,'Persistent installer fence unverified')
        need(not service_pending(root),'Pending service transaction requires recovery')
        ensure_no_pending_release(root)
        before=service_snapshot(manager)
        staging=Path(tempfile.mkdtemp(prefix='.service-state-stage-',dir=root))
        tx=root/('SERVICE-STATE-'+staging.name.removeprefix('.service-state-stage-'))
        try:
            write_record(staging,{'state':'PENDING','phase':'SNAPSHOT','before':before})
            need(not os.path.lexists(tx),'Service transaction name collision')
            os.rename(staging,tx);fsync_directory(root)
        finally:
            if staging.exists():shutil.rmtree(staging)
        return tx


def service_record(root, transaction):
    pending=service_pending(root)
    need(len(pending)==1 and pending[0][0]==Path(transaction).absolute(),'Wrong pending service transaction')
    return pending[0]


def service_set(manager, unit, field, desired):
    if unit==SERVICE_INGRESS and field=='active' and desired=='inactive':
        need(manager.drain_ingress() is True,'Apache graceful drain unverified')
        need(manager.state(unit)['active']=='inactive','Apache inactive state unverified')
        return
    current=manager.state(unit)
    need(current['load']=='loaded','Service definition unavailable: '+unit)
    if current[field]!=desired:
        verb={'active':{'active':'start','inactive':'stop'},'enabled':{'enabled':'enable','disabled':'disable'}}[field][desired]
        manager.action(verb,unit)
    need(manager.state(unit)[field]==desired,'Service state verification failed: '+unit)


def stop_managed_services(manager, fence, physical_idle):
    need(fence() is True,'Persistent installer fence unverified')
    service_snapshot(manager) # reject ambiguous inventory before first stop
    service_set(manager,SERVICE_INGRESS,'active','inactive')
    need(physical_idle() is True,'Physical radio idle not verified; controllers untouched')
    for unit in SERVICE_NEW:
        need(fence() is True and physical_idle() is True,'Installer quiescence lost before controller stop')
        if manager.state(unit)['load']=='loaded':service_set(manager,unit,'active','inactive')
    need(fence() is True and physical_idle() is True,'Installer quiescence lost')
    need(all(s['active']=='inactive' for s in service_snapshot(manager).values()),'Managed services not quiescent')


def drain_service_transaction(backup_root, transaction, manager, fence, physical_idle):
    with service_journal_lock(backup_root) as root:
        tx,r=service_record(root,transaction)
        need(r['phase'] in ('SNAPSHOT','DRAINED'),'Service phase does not permit initial drain')
        stop_managed_services(manager,fence,physical_idle)
        r['phase']='DRAINED';write_record(tx,r)


def activate_service_transaction(backup_root, transaction, manager, fence, physical_idle, ready):
    """Activate four template instances after the file phase. Keep Apache
    stopped; the caller's persistent fence must still block public ingress.
    One-time retirement of any transitional installation must already be
    completed and verified by the separate migration procedure.
    """
    with service_journal_lock(backup_root) as root:
        tx,r=service_record(root,transaction)
        need(r['phase']=='DRAINED','Service transaction not drained')
        stop_managed_services(manager,fence,physical_idle)
        r['phase']='ACTIVATING';write_record(tx,r)
        manager.reload()
        for unit in SERVICE_NEW:
            need(fence() is True and physical_idle() is True,'Activation fence or radio idle lost')
            service_set(manager,unit,'enabled','enabled')
            service_set(manager,unit,'active','active')
            need(ready(unit) is True,'Native controller readiness unverified: '+unit)
        need(manager.state(SERVICE_INGRESS)['active']=='inactive' and fence() is True and physical_idle() is True,'Activation ingress or radio state unverified')
        for unit in SERVICE_NEW:
            need(manager.state(unit)=={'load':'loaded','active':'active','enabled':'enabled'} and ready(unit) is True,'Final native controller readiness unverified: '+unit)
        r['phase']='ACTIVATED';write_record(tx,r)


def prepare_service_rollback(backup_root, transaction, manager, fence, physical_idle):
    """Run BEFORE reverting unit files, including on interrupted activation.
    Disable newly introduced instances before their template disappears."""
    with service_journal_lock(backup_root) as root:
        tx,r=service_record(root,transaction)
        need(r['phase']!='COMMIT_DECIDED','Coordinated commit already decided; roll forward only')
        stop_managed_services(manager,fence,physical_idle)
        for unit in SERVICE_NEW:
            need(fence() is True and physical_idle() is True,'Rollback fence or radio idle lost')
            if manager.state(unit)['load']=='loaded' and r['before'][unit]['load']=='not-found':
                service_set(manager,unit,'enabled','disabled')
        r['phase']='ROLLBACK_DRAINED';write_record(tx,r)


def restore_service_transaction(backup_root, transaction, manager, fence, physical_idle, files_restored, ready):
    """Restore enablement and active states only AFTER verified file rollback.
    Apache is restored last and only while the outer ingress fence remains.
    An interruption leaves the journal pending for another recovery attempt."""
    with service_journal_lock(backup_root) as root:
        tx,r=service_record(root,transaction)
        need(r['phase']=='ROLLBACK_DRAINED','Service rollback not prepared')
        need(fence() is True and physical_idle() is True and files_restored() is True,'File rollback or quiescence unverified')
        manager.reload()
        for unit,s in r['before'].items():
            need(manager.state(unit)['load']==s['load'],'Original service definition not restored: '+unit)
        for unit in (*SERVICE_NEW,SERVICE_INGRESS):
            s=r['before'][unit]
            if s['load']=='not-found':continue
            need(fence() is True and physical_idle() is True,'Rollback fence or radio idle lost')
            service_set(manager,unit,'enabled',s['enabled'])
            service_set(manager,unit,'active',s['active'])
            if s['active']=='active':need(ready(unit) is True,'Restored service readiness unverified: '+unit)
        need(service_snapshot(manager)==r['before'],'Original service states not restored')
        r['state']='ROLLED_BACK';write_record(tx,r)


def coordinated_file_record(root, system_root, backup_root, physical_root, transaction):
    tx=Path(transaction).absolute()
    need(tx.parent==backup_root and tx.name.startswith('RELEASE-FILES-'), 'Invalid coordinated file transaction path')
    protected_dir(tx); protected_file(tx/'transaction.json')
    r=json.loads((tx/'transaction.json').read_text())
    need(r.get('root')==str(root) and r.get('system_root')==str(system_root) and r.get('physical_root')==str(physical_root), 'Coordinated file root mismatch')
    need(r.get('state') in ('PENDING','COMMITTED'), 'Coordinated file transaction not eligible')
    return tx,r


def verified_activation(manager, before, fence, physical_idle, ready, *, ingress_restored):
    need(fence() is True and physical_idle() is True,'Activation fence or physical idle unverified')
    states=service_snapshot(manager)
    ingress=dict(before[SERVICE_INGRESS])
    if not ingress_restored: ingress['active']='inactive'
    need(states[SERVICE_INGRESS]==ingress,'Unexpected ingress state')
    for unit in SERVICE_NEW:
        need(states[unit]=={'load':'loaded','active':'active','enabled':'enabled'} and ready(unit) is True,'Native controller readiness unverified: '+unit)
    if ingress_restored and ingress['active']=='active':
        need(ready(SERVICE_INGRESS) is True,'Ingress readiness unverified')
    need(fence() is True and physical_idle() is True,'Activation fence or physical idle lost')
    return True


def commit_coordinated_install(root, system_root, backup_root, physical_root, service_tx, file_tx,
                               manager, fence, physical_idle, ready, verify):
    """Internal staged installer API. The service journal records the sole
    durable commit decision BEFORE either journal is marked committed. File
    writes and rollback still require drained services. Apache may start for
    validation only behind an independently persistent fence. On interruption
    after decision, rerun this API with the SAME journals and fence; never
    roll back. Drift or lost fence stops recovery without authorizing ingress.
    Caller owns actual boot fencing and releases it only after verified success.
    """
    root,system_root,backup_root,physical_root=map(lambda p:Path(p).absolute(),(root,system_root,backup_root,physical_root))
    need(os.geteuid()==0,'Coordinated commit requires root')
    with service_journal_lock(backup_root) as base:
        stx=Path(service_tx).absolute()
        need(stx.parent==base and stx.name.startswith('SERVICE-STATE-'),'Invalid coordinated service transaction path')
        protected_dir(stx);protected_file(stx/'transaction.json')
        sr=json.loads((stx/'transaction.json').read_text())
        # Validate all journal inventory/state values, including completed ones.
        pending=service_pending(base)
        need(sr.get('state') in ('PENDING','COMMITTED') and sr.get('phase') in ('ACTIVATED','COMMIT_DECIDED','COMMITTED'),'Service transaction not eligible for coordinated commit')
        need((sr['state']=='PENDING' and len(pending)==1 and pending[0][0]==stx) or (sr['state']=='COMMITTED' and not pending and sr['phase']=='COMMITTED'),'Wrong coordinated service transaction')
        ftx,fr=coordinated_file_record(root,system_root,base,physical_root,file_tx)
        binding={'file_transaction':ftx.name,'root':str(root),'system_root':str(system_root),'physical_root':str(physical_root)}
        if sr['phase']=='ACTIVATED':
            need(sr['state']=='PENDING' and fr['state']=='PENDING','Premature independent commit')
            need(release_pending(root,system_root,base,physical_root)==[(ftx,fr)],'Wrong coordinated pending file transaction')
            need(fence() is True and physical_idle() is True,'Persistent installer fence or radio idle unverified')
            # Permit a retry if interrupted after starting Apache but BEFORE
            # the decision. Verify either expected ingress state, not drift.
            expected=sr['before'][SERVICE_INGRESS]['active']
            active=manager.state(SERVICE_INGRESS)['active']
            need(active in ('inactive',expected),'Unexpected ingress activity')
            verified_activation(manager,sr['before'],fence,physical_idle,ready,ingress_restored=(active==expected))
            # Check the installed file set before starting ingress. Avoid
            # holding the radio lock across service start/readiness callbacks.
            with release_authority(root,physical_root,lambda:fence() is True and physical_idle() is True):
                release_entries(root,system_root,ftx,fr,False)
            service_set(manager,SERVICE_INGRESS,'active',expected)
        else:
            need(sr.get('commit_binding')==binding,'Coordinated commit binding mismatch')
            need(sr['state']!='COMMITTED' or fr['state']=='COMMITTED','Inconsistent completed commit')
        gate=lambda:verified_activation(manager,sr['before'],fence,physical_idle,ready,ingress_restored=True)
        with release_authority(root,physical_root,gate):
            # No controller restart under these locks. Readiness and verify
            # must be observational callbacks, not lifecycle mutations.
            release_entries(root,system_root,ftx,fr,False)
            need(verify() is True,'Coordinated integration verification failed')
            need(gate() is True,'Activation gate lost before commit')
            release_entries(root,system_root,ftx,fr,False)
            if sr['phase']=='ACTIVATED':
                sr['commit_binding']=binding;sr['phase']='COMMIT_DECIDED';write_record(stx,sr)
            if fr['state']=='PENDING':
                fr['state']='COMMITTED';write_record(ftx,fr)
            if sr['state']=='PENDING':
                sr['state']='COMMITTED';sr['phase']='COMMITTED';write_record(stx,sr)
            need(gate() is True,'Commit recorded; activation verification lost, retain fence')
            return True


# Persistent *HTTP ingress* fence. No dependency on an application runtime
# directory or a boot-time marker. The enclosing installer must independently
# verify physical radio idle, process drainage, actual Apache inclusion and
# all configured virtual hosts before authorizing file/service mutation.
FENCE_CONF = 'zzzz-alltune2-install-fence.conf'


def ingress_fence_bytes(roots, mounts):
    roots = tuple(sorted(set(map(str, roots))))
    mounts = tuple(sorted(set(mounts)))
    need(1 <= len(roots) <= 2 and 1 <= len(mounts) <= 2, 'Invalid ingress scope')
    need(all(re.fullmatch(r'/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_.-]+)+', p) and
             all(x not in ('.','..') for x in p.split('/')) for p in roots), 'Invalid ingress root')
    need(all(re.fullmatch(r'/[A-Za-z0-9_-]+', p) for p in mounts), 'Invalid ingress mount')
    # If sections are merged after ordinary Directory/Files/Location sections.
    # Explicit And means the fence never grants access. Check both canonical
    # filesystem roots (including aliases) and conventional URL mounts.
    deny = '    <If "true">\n        AuthMerging And\n        Require all denied\n    </If>\n'
    out = '# AllTune2 temporary installation fence. Do not remove during recovery.\n'
    for p in roots:
        out += f'<Directory "{p}">\n'+deny+'</Directory>\n'
    for p in mounts:
        out += f'<LocationMatch "^{re.escape(p)}(?:/|$)">\n'+deny+'</LocationMatch>\n'
    return out.encode('ascii')


class InstallationIngressFence:
    """Staged installer-internal API. A durable unconditional Apache denial.

    `observe` is required to independently verify actual loaded denial and old
    workers drained, or actual fully stopped ingress. A disk file alone is NOT
    proof. The file is independent of both application snapshots. No public CLI.
    `activate` and `release` are caller-orchestrated under the outer installer
    lock. This class does not control Apache or the radio itself.
    """
    def __init__(self, system_root, backup_root, roots, mounts, observe):
        self.system = Path(system_root).absolute()
        self.backup = Path(backup_root).absolute()
        self.roots = tuple(sorted(set(map(str,roots))))
        self.mounts = tuple(sorted(set(mounts)))
        self.data = ingress_fence_bytes(self.roots,self.mounts)
        self.path = self.system/'etc/apache2/conf-enabled'/FENCE_CONF
        self.record = self.backup/'INSTALL-INGRESS.json'
        self.observe = observe

    def parents(self):
        need(os.geteuid()==0,'Ingress fence requires root')
        protected_dir(self.backup)
        for p in (self.system,self.system/'etc',self.system/'etc/apache2',self.path.parent):protected_dir(p)

    def expected(self):
        return {'system_root':str(self.system),'roots':list(self.roots),'mounts':list(self.mounts),
                'sha256':digest(self.data)}

    def read(self):
        protected_file(self.record)
        r=json.loads(self.record.read_text())
        need(r.get('binding')==self.expected() and r.get('phase') in ('PREPARED','RELEASE_AUTHORIZED','RELEASED'), 'Ingress fence record mismatch')
        return r

    def write(self,phase):
        atomic_bytes(self.record,(json.dumps({'binding':self.expected(),'phase':phase},sort_keys=True)+'\n').encode(),0o600,0,0)

    def disk_matches(self):
        self.parents()
        if not os.path.lexists(self.path):return False
        return file_state(self.path)==release_state(self.data,0o644)

    def stage(self):
        self.parents()
        with service_journal_lock(self.backup):
            return self._stage_locked()

    def _stage_locked(self):
        # Durable intent first; a crash before publication cannot authorize any
        # mutation. Existing unrelated files are never overwritten.
        self.parents()
        if not os.path.lexists(self.record):
            need(not os.path.lexists(self.path),'Unexpected existing ingress fence')
            self.write('PREPARED')
        else:need(self.read()['phase']=='PREPARED','Ingress fence already released or releasing')
        if os.path.lexists(self.path):need(self.disk_matches(),'Unexpected ingress fence contents')
        else:atomic_bytes(self.path,self.data,0o644,0,0)
        need(self.disk_matches(),'Ingress fence publication unverified')
        return self.path

    def __call__(self):
        # A failed or lost observation never qualifies as an active fence.
        try:
            return (self.read()['phase']=='PREPARED' and self.disk_matches() and self.observe() is True)
        except (OSError,ValueError,RuntimeError):return False

    def release(self, terminal_verified, apply_unfenced):
        """Only after outer transaction verifies exact terminal journals and
        physical/service state. Durable authorization precedes removal. Caller
        must reload/verify ingress; a failed reload leaves a recoverable record.
        Never release an unrelated or modified file. No auto-release on error.
        """
        self.parents()
        with service_journal_lock(self.backup):
            return self._release_locked(terminal_verified,apply_unfenced)

    def _release_locked(self,terminal_verified,apply_unfenced):
        r=self.read()
        need(terminal_verified() is True,'Installation completion not verified')
        need(not service_pending(self.backup),'Pending service transaction blocks ingress release')
        ensure_no_pending_release(self.backup)
        for root in self.roots:
            need(not list(pending_transactions(Path(root),self.backup)),'Pending configuration transaction blocks ingress release')
        if r['phase']=='PREPARED':
            need(self() is True,'Active ingress fence unverified')
            self.write('RELEASE_AUTHORIZED')
        if r['phase']=='RELEASED':
            need(not os.path.lexists(self.path),'Released ingress fence unexpectedly present')
            return True
        if os.path.lexists(self.path):
            need(self.disk_matches(),'Unexpected ingress fence contents')
            self.path.unlink();fsync_directory(self.path.parent)
        need(apply_unfenced() is True,'Ingress release activation unverified; resume authorized release')
        self.write('RELEASED')
        return True


# Read-only installer radio observation. An observation is not a persistent
# fence; callers must drain ingress and hold both lifecycle locks at mutation
# boundaries. This does not prove physical RF PTT state or exclude root CLI.
RADIO_NAMES = ('bmtd','bmtdamd','tgifd','tgifdamd','ipsc3d-arm64','ipsc3d-amd64',
               'm17d-arm64','m17amd64',*(n+'-'+a for n in ('p25d','nxdnd','ysfd','dstard') for a in ('arm64','amd64')))
RADIO_MARKERS = tuple('alltune2-'+n+s for n in ('bmtd','tgifd','ipsc3d') for s in ('.state','.pid')) + ('alltune2-bmtd-live.ini',) + tuple(s for n in ('p25d','nxdnd','ysfd','dstard') for s in ('alltune2-'+n+'.state',n+'-recovery.json',n+'-effective.ini',n+'-audio.ini',n+'-preflight.ini'))


def radio_command(run, args, *, absent=False):
    r=run(args,text=True,capture_output=True,timeout=35,check=False,env={**os.environ,'LC_ALL':'C'})
    need(not r.stderr.strip() and r.returncode in ((0,1) if absent else (0,)), 'Radio observation command failed: '+Path(args[0]).name)
    return r


# Installer-only compatibility for the former web-owned runtime directory.
# This is not a substitute for protected_dir/protected_file in normal runtime
# or configuration transactions. Old state is never proof of radio idleness.
def upgrade_runtime_dir(directory):
    st=directory.lstat()
    uid=pwd.getpwnam('www-data').pw_uid;gid=grp.getgrnam('www-data').gr_gid
    need(stat.S_ISDIR(st.st_mode) and directory.resolve()==directory,
         'Unsafe legacy runtime directory')
    if st.st_uid==0:
        protected_dir(directory)
    else:
        need(st.st_uid==uid and st.st_gid==gid and stat.S_IMODE(st.st_mode) in (0o755,0o775),
             'Unexpected legacy runtime directory ownership or mode')
    need(not os.listxattr(directory),'Extended runtime directory metadata requires review')
    return st


def upgrade_runtime_file(path, *, web_owned=False, limit=2048):
    st=path.lstat();uid=pwd.getpwnam('www-data').pw_uid;gid=grp.getgrnam('www-data').gr_gid
    need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and path.resolve()==path and
         st.st_size<=limit and not st.st_mode&0o7002 and not os.listxattr(path),
         'Unsafe legacy runtime file: '+path.name)
    if st.st_uid==0:
        # The generation token is intentionally writable by www-data.
        if path.name=='alltune2-lifecycle.generation':
            need(st.st_gid in (0,gid),'Unexpected lifecycle generation group')
        else:protected_file(path)
    else:
        need(web_owned and st.st_uid==uid and st.st_gid==gid and path.name in
             ('alltune2-native-lifecycle.lock','alltune2-lifecycle.generation','alltune2-legacy-route.json'),
             'Unexpected legacy runtime file owner: '+path.name)
    return st


def upgrade_runtime_bytes(path, *, web_owned=False, limit=2048):
    before=upgrade_runtime_file(path,web_owned=web_owned,limit=limit)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        now=os.fstat(fd)
        need(os.path.samestat(before,now) and now.st_nlink==1 and stat.S_ISREG(now.st_mode),
             'Legacy runtime file changed: '+path.name)
        data=os.read(fd,limit+1)
        need(len(data)==now.st_size and len(data)<=limit and os.path.samestat(now,path.lstat()),
             'Legacy runtime file changed: '+path.name)
        return data
    finally:os.close(fd)


@contextlib.contextmanager
def upgrade_runtime_authority(root):
    directory=root/'run'; d=upgrade_runtime_dir(directory)
    path=directory/'alltune2-native-lifecycle.lock'
    before=upgrade_runtime_file(path,web_owned=True,limit=0)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        need(os.path.samestat(before,os.fstat(fd)), 'Legacy lifecycle lock changed')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        need(os.path.samestat(before,path.lstat()) and os.path.samestat(d,directory.lstat()),
             'Legacy lifecycle authority changed')
        yield
    finally:os.close(fd)


def radio_markers_clear(roots, runtime, *, legacy_local=(), upgrade_runtime=False):
    # Installer-only exemption for exact, independently verified obsolete
    # local records. Global and all other recovery markers remain strict.
    legacy_local=set(legacy_local)
    roots=tuple(roots)
    if legacy_local:
        need(len(roots)==1 and legacy_local=={roots[0]/'run'/name for name in
             ('alltune2-bmtd.state','alltune2-bmtd.pid','alltune2-bmtd-live.ini')},
             'Invalid legacy marker exemption')
    for root in roots:
        directory=root/'run'
        if upgrade_runtime:upgrade_runtime_dir(directory)
        else:protected_dir(directory)
        for name in RADIO_MARKERS:
            need(not os.path.lexists(directory/name) or directory/name in legacy_local,'Unresolved native marker: '+name)
        # M17 intentionally retains an inactive display record after disconnect.
        p=directory/'alltune2-m17d.state'
        if os.path.lexists(p):
            if upgrade_runtime:raw=upgrade_runtime_bytes(p)
            else:
                protected_file(p); need(p.stat().st_size<=2048,'Invalid M17 observation');raw=p.read_bytes()
            rows=[line.partition('=') for line in raw.decode('utf-8').splitlines()]
            values={k:v for k,s,v in rows if s}
            need(len(rows)==len(values) and set(values)=={'active','target','host','port','module'} and values['active']=='false' and all(values[k]=='' for k in ('host','port','module')),'M17 observation not idle')
        p=directory/'alltune2-legacy-route.json'
        if os.path.lexists(p):
            if upgrade_runtime:raw=upgrade_runtime_bytes(p,web_owned=True)
            else:
                protected_file(p); need(p.stat().st_size<=2048,'Invalid pre-upgrade route record');raw=p.read_bytes()
            r=json.loads(raw)
            need(isinstance(r,dict) and set(r)=={'phase','mode','target','grace_until'} and r['phase']=='idle' and r['mode']==r['target']=='' and type(r['grace_until']) in (int,float) and r['grace_until']==0,'Unresolved pre-upgrade route record')
    protected_dir(runtime)
    for name in (*RADIO_MARKERS,'alltune2-m17-recovery.sha256','alltune2-m17-retune-handoff','alltune2-m17-link-ready'):
        need(not os.path.lexists(runtime/name),'Unresolved global radio marker: '+name)
    return True


def radio_udp_ownership(output, listen, peer, ast, proc_root=Path('/proc')):
    rows={listen:[],peer:[]}
    for line in output.splitlines():
        fields=line.split(maxsplit=5)
        need(len(fields)>=5 and fields[0] in ('UNCONN','ESTAB') and all(v.isdecimal() for v in fields[1:3]),'Unrecognized UDP inventory row')
        host,sep,port=fields[3].rpartition(':')
        need(sep and host and (port=='*' or port.isascii() and port.isdecimal() and 0<=int(port)<=65535),'Unrecognized UDP endpoint')
        if port!='*' and int(port) in rows:rows[int(port)].append((host,fields))
    need(not rows[listen],'Native audio port is occupied')
    need(len(rows[peer])==1,'Asterisk audio socket absent or ambiguous')
    host,fields=rows[peer][0]
    need(host in ('127.0.0.1','0.0.0.0') and fields[0]=='UNCONN' and fields[1:3]==['0','0'] and len(fields)==6,'Asterisk UDP endpoint not verified idle')
    match=re.fullmatch(r'users:\(\("[^"\n]+",pid=([1-9][0-9]*),fd=([0-9]+)\)\)',fields[5].strip())
    need(match is not None,'Asterisk socket ownership ambiguous')
    pid,fd=match.groups(); p=proc_root/pid
    need(os.readlink(p/'exe')==os.path.realpath(ast) and re.fullmatch(r'socket:\[[0-9]+\]',os.readlink(p/'fd'/fd)) is not None,'Asterisk socket process identity unverified')
    return True


def radio_native_absent(run=subprocess.run, proc_root=Path('/proc')):
    # pgrep detects known comm names; executable scan also detects renamed comm.
    r=radio_command(run,['/usr/bin/pgrep','-x','('+'|'.join(RADIO_NAMES)+')'],absent=True)
    need(r.returncode==1 and not r.stdout.strip(),'Native backend process present or inventory uncertain')
    for p in proc_root.iterdir():
        if not p.name.isdecimal():continue
        try: executable=os.readlink(p/'exe').removesuffix(' (deleted)')
        except (FileNotFoundError,ProcessLookupError):continue
        except PermissionError:
            try: need(p.stat().st_uid!=0,'Root process inventory unavailable')
            except FileNotFoundError:pass
            continue
        need(Path(executable).name not in RADIO_NAMES,'Native backend executable present')
    r=radio_command(run,['/usr/bin/systemctl','list-units','--all','--full','--plain','--no-legend','alltune2-m17d.service'])
    lines=[line.split() for line in r.stdout.splitlines() if line.strip()]
    need(not lines or (len(lines)==1 and len(lines[0])>=4 and lines[0][:3]==['alltune2-m17d.service','loaded','inactive']),'M17 transient service not verified inactive')
    return True


def radio_idle_observation(roots, helper, rpt, main, private, listen, peer, *, runtime=Path('/run'), ast='/usr/sbin/asterisk', run=subprocess.run, proc_root=Path('/proc')):
    """Internal native-only observer. No command mutates Asterisk or radio state.
    Endpoint selection must be explicit and derived from actual configuration.
    Caller maintains external exclusion; successful snapshots do not prove
    physical PTT or protection from direct root CLI or remote link arrival.
    """
    need(os.geteuid()==0,'Radio observation requires root')
    roots=tuple(sorted({Path(p).absolute() for p in roots}));need(bool(roots),'No application roots supplied')
    for root in roots:protected_dir(root)
    helper=Path(helper).absolute();protected_file(helper)
    need(all(isinstance(n,str) and re.fullmatch(r'[1-9][0-9]{0,8}',n) for n in (main,private)) and main!=private,'Invalid selected local nodes')
    need(all(type(p) is int and 1<=p<=65535 for p in (listen,peer)) and listen!=peer,'Invalid selected audio ports')
    def invoke(fn,*args):
        return radio_command(run,['/bin/bash','-c','source "$1"; shift; "$@"','radio-observe',str(helper),fn,*map(str,args)])
    def nodes():
        invoke('private_audio_plan','verify',rpt,'--main',main,'--private',private,'--listen',listen,'--peer',peer)
        # Installation requires both nodes link-idle; do not disconnect any
        # unrelated AllStar or EchoLink connection to satisfy this gate.
        for node in (main,private):invoke('private_node_idle_verified',ast,node)
    def snapshot():
        radio_markers_clear(roots,runtime)
        radio_native_absent(run,proc_root)
        out=radio_command(run,['/usr/bin/ss','-H','-u','-a','-n','-p']).stdout
        radio_udp_ownership(out,listen,peer,ast,proc_root)
    nodes(); snapshot(); nodes(); snapshot()
    return True


# Internal orchestration for a single, dedicated installation backup directory.
# The caller must stage and independently activate the persistent ingress fence,
# provision protected directories and the lock, and supply real observation
# callbacks. This is not a public CLI or a replacement for platform provisioning.
@contextlib.contextmanager
def install_orchestration_lock(backup_root):
    # Separate from the child directory's service journal lock. Do not replace
    # an inode which another installer might already have locked.
    parent=backup_root.parent
    protected_dir(parent); protected_dir(backup_root)
    fd=os.open(parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        need(os.path.samestat(parent.lstat(),os.fstat(fd)), 'Installation parent changed')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally: os.close(fd)


def install_journals(root, system_root, backup_root, physical_root):
    # Only one attempt per backup directory. Completed journals are retained
    # as evidence, not mistaken for another attempt's recovery records.
    service_pending(backup_root)
    release_pending(root,system_root,backup_root,physical_root)
    need(not list(pending_transactions(root,backup_root)), 'Pending independent configuration transaction')
    stxs=sorted(backup_root.glob('SERVICE-STATE-*'))
    ftxs=sorted(backup_root.glob('RELEASE-FILES-*'))
    need(len(stxs)<=1 and len(ftxs)<=1 and (stxs or not ftxs),'Ambiguous installation journals')
    def read(paths):
        if not paths:return None,None
        tx=paths[0];protected_dir(tx);protected_file(tx/'transaction.json')
        return tx,json.loads((tx/'transaction.json').read_text())
    st,sr=read(stxs);ft,fr=read(ftxs)
    if fr is not None:
        need(all(fr.get(k)==str(v) for k,v in (('root',root),('system_root',system_root),('physical_root',physical_root))), 'Installation journal root mismatch')
    return st,sr,ft,fr


def orchestrate_install(root, system_root, backup_root, physical_root, edits,
                        manager, fence, physical_idle, ready, verify, verify_original,
                        apply_unfenced, *, recover=False, provisioned_configs=None, provisioned_main=None, staged_directory=None, allow_unconfigured=False):
    """Execute or recover a single preflighted production installation.

    All callbacks are mandatory independent observations except apply_unfenced,
    which activates the verified unfenced Apache configuration. The fence
    must be active before this function can take the original service snapshot.
    On interruption recover=True chooses rollback or roll-forward from the
    existing durable decision. Never supply new edits to a recovery call.
    An unverified state retains the fence and records for operator recovery.
    """
    root,system_root,backup_root,physical_root=map(lambda p:Path(p).absolute(),(root,system_root,backup_root,physical_root))
    need(os.geteuid()==0,'Installation requires root')
    if staged_directory is not None:
        need(not recover and provisioned_configs is None and provisioned_main is None,'Ambiguous or recovery-time configuration input')
        provisioned_configs,provisioned_main=staged_config_inputs(root,staged_directory)
    # Normal platform callers use the concrete service readiness observer.
    # Explicit callbacks remain available to isolated regression fixtures.
    if ready is None:
        need(isinstance(manager,SystemdServices),'Platform readiness adapter required')
        ready=lambda unit:manager.ready(unit,root)
    need(isinstance(fence,InstallationIngressFence) and fence.backup==backup_root and fence.system==system_root and str(root) in fence.roots and str(physical_root) in fence.roots,'Installation fence binding mismatch')
    with install_orchestration_lock(backup_root):
        st,sr,ft,fr=install_journals(root,system_root,backup_root,physical_root)
        phase=fence.read()['phase']
        if not recover:
            need(st is None and ft is None and phase=='PREPARED','Existing installation requires recovery or a new backup directory')
            need(fence() is True and physical_idle() is True,'Installation fence or radio idle unverified')
            # All eight missing configurations require explicit validated private
            # input, never automatic copying of example identities.
            supplied={} if provisioned_configs is None else provisioned_configs
            missing={kind for kind,rel in BACKENDS.items() if file_state(root/rel) is None}
            need(isinstance(supplied,dict) and missing<=set(supplied)<=set(BACKENDS),'Backend configuration provisioning required or unexpected backend')
            need(verify_original() is True,'Original installation verification failed')
            try:
                # Fail before any service drain if private provisioning is incomplete.
                preflight_new_configs(root,edits,supplied,provisioned_main,allow_unconfigured=allow_unconfigured)
                st=begin_service_transaction(backup_root,manager,fence)
                drain_service_transaction(backup_root,st,manager,fence,physical_idle)
                drained=lambda: fence() is True and physical_idle() is True and all(s['active']=='inactive' for s in service_snapshot(manager).values())
                states,ft=apply_release_files(root,system_root,backup_root,physical_root,edits,drained,provisioned_configs=supplied,provisioned_main=provisioned_main,journal_unchanged=True,allow_unconfigured=allow_unconfigured)
                need(all(s in ('MIGRATED','UNCHANGED','PROVISIONED') for s in states.values()),'Backend configuration provisioning required')
                need(ft is not None,'No file changes; no installation commit needed')
                activate_service_transaction(backup_root,st,manager,fence,physical_idle,ready)
                commit_coordinated_install(root,system_root,backup_root,physical_root,st,ft,manager,fence,physical_idle,ready,verify)
            except (Exception,SystemExit):
                # Attempt recovery only using journals, never guessed service
                # states. If recovery is unsafe, its error propagates and the
                # independent fence remains. Do not catch process death.
                _finish_install_orchestration(root,system_root,backup_root,physical_root,manager,fence,physical_idle,ready,verify,verify_original,apply_unfenced)
                raise
        else:
            need(not edits and not provisioned_configs and provisioned_main is None,'Recovery must not introduce new edits')
        return _finish_install_orchestration(root,system_root,backup_root,physical_root,manager,fence,physical_idle,ready,verify,verify_original,apply_unfenced)


def _finish_install_orchestration(root,system_root,backup_root,physical_root,manager,fence,physical_idle,ready,verify,verify_original,apply_unfenced):
    st,sr,ft,fr=install_journals(root,system_root,backup_root,physical_root)
    phase=fence.read()['phase']
    decision=sr is not None and sr.get('phase') in ('COMMIT_DECIDED','COMMITTED')
    if phase=='RELEASED':
        # A completed installation may now be actively in use; do not require
        # current radio idleness merely to report the recorded outcome. But
        # never accept contradictory terminal journals as a completed commit.
        if decision:
            need(sr['state']=='COMMITTED' and sr['phase']=='COMMITTED' and fr is not None and fr['state']=='COMMITTED','Inconsistent released commit')
            need(sr.get('commit_binding')=={'file_transaction':ft.name,'root':str(root),'system_root':str(system_root),'physical_root':str(physical_root)},'Commit binding mismatch')
        else:
            need(sr is None or sr['state']=='ROLLED_BACK','Released fence with non-rolled-back service journal')
            need(fr is None or fr['state']=='ROLLED_BACK','Released fence with non-rolled-back file journal')
        need(not os.path.lexists(fence.path),'Released fence unexpectedly present')
        return 'COMMITTED' if decision else 'ROLLED_BACK'
    need(physical_idle() is True,'Physical radio idle unverified; retain installation fence')
    if decision:
        need(ft is not None,'Commit decision without file journal')
        if sr['state']!='COMMITTED' or fr['state']!='COMMITTED':
            need(phase=='PREPARED' and fence() is True,'Commit recovery requires active fence')
            commit_coordinated_install(root,system_root,backup_root,physical_root,st,ft,manager,fence,physical_idle,ready,verify)
        def terminal():
            a,b,c,d=install_journals(root,system_root,backup_root,physical_root)
            need(a==st and c==ft and b['state']==d['state']=='COMMITTED' and b.get('phase')=='COMMITTED','Installation commit not terminal')
            need(b.get('commit_binding')=={'file_transaction':ft.name,'root':str(root),'system_root':str(system_root),'physical_root':str(physical_root)},'Commit binding mismatch')
            release_entries(root,system_root,ft,d,False)
            states=service_snapshot(manager)
            need(states[SERVICE_INGRESS]==b['before'][SERVICE_INGRESS] and all(states[u]=={'load':'loaded','active':'active','enabled':'enabled'} for u in SERVICE_NEW),'Committed service state changed')
            return physical_idle() is True and all(ready(u) is True for u,s in states.items() if s['active']=='active') and verify() is True
        outcome='COMMITTED'
    else:
        need(fr is None or fr['state']!='COMMITTED','File commit without coordinated decision')
        def files_restored():
            if ft is not None:
                _,_,_,r=install_journals(root,system_root,backup_root,physical_root)
                need(r['state']=='ROLLED_BACK','File rollback not terminal')
                for p,before,_ in release_entries(root,system_root,ft,r,True):
                    need(file_state(p)==before,'Original release file not restored: '+p.name)
            return verify_original() is True
        if sr is not None and sr['state']=='PENDING':
            need(phase=='PREPARED' and fence() is True,'Rollback requires active installation fence')
            prepare_service_rollback(backup_root,st,manager,fence,physical_idle)
            if fr is not None and fr['state']=='PENDING':
                drained=lambda:fence() is True and physical_idle() is True and all(s['active']=='inactive' for s in service_snapshot(manager).values())
                need(finish_release_files(root,system_root,backup_root,physical_root,drained),'File rollback not performed')
            restore_service_transaction(backup_root,st,manager,fence,physical_idle,files_restored,ready)
        def terminal():
            a,b,c,d=install_journals(root,system_root,backup_root,physical_root)
            need(a==st and c==ft and (b is None or b['state']=='ROLLED_BACK') and (d is None or d['state']=='ROLLED_BACK'),'Rollback not terminal')
            states=service_snapshot(manager)
            if b is not None:need(states==b['before'],'Original service state changed')
            return physical_idle() is True and files_restored() and all(ready(u) is True for u,s in states.items() if s['active']=='active')
        outcome='ROLLED_BACK'
    need(fence.release(terminal,apply_unfenced) is True,'Installation fence release unverified')
    return outcome


def annotate_config(text, example, flat=False):
    """Refresh marked comments and normalize comment punctuation and line endings.
    Never rewrite a private setting, even if its value contains non-ASCII text.
    """
    def reader(t):
        return parse(t) if not flat else flat_values(t)
    before=reader(text); reader(example)
    comments={}; sec=''; comment=None
    for line in example.splitlines():
        t=line.strip()
        if t.startswith('['): sec=t[1:-1]; comment=None
        elif t.startswith('; AllTune2: '): comment=t
        elif t and not t.startswith((';','#')) and '=' in t:
            if comment: comments[(sec,t.split('=',1)[0].strip())]=comment
            comment=None
    lines=[]; sec=''
    punctuation = str.maketrans({"\u2013":"-", "\u2014":"-", "\u2212":"-",
        "\u2018":"'", "\u2019":"'", "\u201c":'"', "\u201d":'"',
        "\u2026":"...", "\u00a0":" "})
    def ascii_comment(line):
        # Escape other non-ASCII comment characters rather than dropping text.
        return line.translate(punctuation).encode('ascii','backslashreplace').decode('ascii')
    for line in text.splitlines():
        t=line.strip()
        if t.startswith('; AllTune2: '): continue
        if t.startswith('['): sec=t[1:-1]
        elif t and not t.startswith((';','#')) and '=' in t:
            note=comments.get((sec,t.split('=',1)[0].strip()))
            if note: lines.append(ascii_comment(note))
        # PHP INI_SCANNER_RAW may interpret a hash-prefixed line containing
        # an equals sign as a real setting. Preserve such legacy lines
        # verbatim in the flat main INI, including non-ASCII characters.
        lines.append(ascii_comment(line) if t.startswith(';') or
                     (not flat and t.startswith('#')) else line)
    out='\n'.join(lines)+('\n' if lines else '')
    after=reader(out)
    need(before==after,'Comment update would change configuration values')
    return out


def migration_candidate(old, example, kind, *, discovered=None):
    """One candidate for preflight, direct migration and protected installation."""
    return annotate_config(migration_text(old, example, kind, discovered=discovered), example)


def flat_values(text):
    # PHP is the authoritative parser of the top-level configuration.
    r=subprocess.run(['/usr/bin/php','-r','$s=parse_ini_string(stream_get_contents(STDIN),false,INI_SCANNER_RAW); if($s===false)exit(1); echo json_encode($s, JSON_THROW_ON_ERROR);'],input=text,text=True,capture_output=True,timeout=10)
    need(r.returncode==0,'Main configuration syntax rejected')
    return json.loads(r.stdout)


def validated_main_candidate(before, staged, example):
    """Accept only a verified, private staging result, never a public template.

    Existing credentials, authorization, custom keys and configured node IDs
    must remain identical. A concurrent operator edit aborts the transaction.
    Only missing schema keys and placeholder node IDs may be populated.
    """
    def checked(text):
        keys=set(); hash_settings={}
        for raw in text.splitlines():
            line=raw.strip()
            if not line or line.startswith(';'): continue
            if line.startswith('#'):
                # PHP accepts some legacy hash-prefixed assignments as keys.
                # Match the authoritative parser, not a second comment grammar.
                if '=' not in line: continue
                parsed=flat_values(raw+'\n')
                need(isinstance(parsed,dict) or parsed==[],
                     'Ambiguous hash-prefixed main configuration syntax')
                for key,value in (parsed.items() if isinstance(parsed,dict) else ()):
                    need(key.startswith('#') and key not in keys and key not in hash_settings and isinstance(value,str),
                         'Ambiguous hash-prefixed main configuration syntax')
                    hash_settings[key]=value
                continue
            match=re.fullmatch(r'([A-Za-z0-9_]+)\s*=.*',line)
            need(match is not None and match[1] not in keys,'Ambiguous main configuration syntax')
            keys.add(match[1])
        result=flat_values(text)
        expected_keys=keys|set(hash_settings)
        need(isinstance(result,dict) and set(result)==expected_keys and
             all(isinstance(value,str) for value in result.values()) and
             all(result[k]==v for k,v in hash_settings.items()),
             'Unexpected main configuration parser result (missing keys: '+
             str(len(expected_keys-set(result)))+', extra keys: '+
             str(len(set(result)-expected_keys))+')')
        return result
    expected=checked(example); current=checked(before) if before is not None else {}
    candidate=checked(staged)
    need(set(expected)<=set(candidate)<=set(expected)|set(current),'Unexpected main configuration schema')
    for key,value in current.items():
        need(key in candidate,'Existing main setting omitted')
        if key in ('MYNODE','DVSWITCH_NODE') and provisioning_placeholder(value): continue
        need(candidate[key]==value,'Existing main setting changed: '+key)
    for key in ('MYNODE','DVSWITCH_NODE'):
        need(re.fullmatch(r'[1-9][0-9]{0,9}',candidate.get(key,'')) is not None,'Unverified main/private node setting: '+key)
    need(candidate['MYNODE']!=candidate['DVSWITCH_NODE'],'Main and private nodes must differ')
    for key in ('DSTAR_ENABLED','P25_ENABLED','NXDN_ENABLED','ALLTUNE2_AUTH_ENABLED'):
        need(candidate.get(key) in ('0','1'),'Invalid main configuration flag: '+key)
    if candidate['ALLTUNE2_AUTH_ENABLED']=='1':
        need(bool(candidate.get('ALLTUNE2_ADMIN_PASSWORD_HASH')) and bool(candidate.get('ALLTUNE2_ADMIN_USER')),'Enabled login requires existing private authentication settings')
    return annotate_config(staged,example,flat=True)


def local_nxdn_identity(station, path=Path('/var/lib/mmdvm/NXDN.csv')):
    """Read the optional local RadioID CSV without disclosing its contents.
    A unique exact callsign/ID match is evidence from the local database,
    not a guarantee that the database is current. Never infer from a DMR ID.
    """
    if not station:
        return None, 'no-unambiguous-callsign'
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as source:
            st = os.fstat(source.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
                return None, 'untrusted-local-database'
            raw = source.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024 or b'\0' in raw:
            return None, 'invalid-local-database'
        rows = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
        if not rows.fieldnames or not {'RADIO_ID', 'CALLSIGN'}.issubset(rows.fieldnames) or len(set(rows.fieldnames)) != len(rows.fieldnames):
            return None, 'invalid-local-database'
        ids = set(); owners = {}
        for row in rows:
            call = (row.get('CALLSIGN') or '').strip().upper()
            value = (row.get('RADIO_ID') or '').strip()
            if not re.fullmatch(r'[0-9]{1,5}', value) or not 1 <= int(value) <= 65519:
                if call == station: return None, 'invalid-matching-record'
                continue
            value = str(int(value)); owners.setdefault(value, set()).add(call)
            if call == station: ids.add(value)
        if not ids: return None, 'callsign-not-found'
        if len(ids) != 1: return None, 'ambiguous-local-id'
        value = next(iter(ids))
        if owners[value] != {station}: return None, 'ambiguous-local-id'
        return value, 'matched-local-database'
    except FileNotFoundError:
        return None, 'local-database-unavailable'
    except (OSError, UnicodeError, csv.Error, ValueError):
        return None, 'invalid-local-database'


def nxdn_number(value):
    value=value.strip().strip('"\'').strip()
    return str(int(value)) if re.fullmatch(r'[0-9]{1,5}',value) and 1<=int(value)<=65519 else None


@functools.lru_cache(maxsize=8)
def online_nxdn_identity(station):
    """One exact public registry query per station per setup process.
    No credentials or database dumps; bounded response and failure fallback.
    """
    if not station or not re.fullmatch(r'[A-Z0-9]{3,10}',station) or not any(c.isdigit() for c in station) or station in ('N0CALL','TEST01','YOURCALL'):
        return None,'no-unambiguous-callsign'
    url='https://database.radioid.net/api/nxdn/user/?'+urllib.parse.urlencode({'callsign':station,'callsign_sel':'='})
    try:
        req=urllib.request.Request(url,headers={'User-Agent':'AllTune2-NXDN-Lookup/1.0 (+https://github.com/TerryClaiborne/alltune2)','Accept':'application/json'})
        with urllib.request.urlopen(req,timeout=5) as response:
            if urllib.parse.urlsplit(response.geturl()).scheme!='https':return None,'online-unavailable'
            raw=response.read(65537)
        if len(raw)>65536:return None,'online-invalid-response'
        data=json.loads(raw)
        if not isinstance(data,dict) or not isinstance(data.get('results'),list):return None,'online-invalid-response'
        rows=data['results']; pages=data.get('pages')
        if type(pages) is not int or pages not in (0,1):return None,'online-ambiguous'
        if not rows:return None,'online-not-found'
        if pages!=1:return None,'online-invalid-response'
        ids=set()
        for row in rows:
            if not isinstance(row,dict) or str(row.get('callsign','')).strip().upper()!=station:return None,'online-invalid-response'
            value=nxdn_number(str(row.get('id','')))
            if not value:return None,'online-invalid-response'
            ids.add(value)
        if len(ids)!=1:return None,'online-ambiguous'
        return next(iter(ids)),'matched-online-database'
    except (OSError,ValueError,TypeError):
        return None,'online-unavailable'


@functools.lru_cache(maxsize=8)
def online_dmr_identity(station):
    """Bounded exact single-station lookup, not a database download."""
    if not station or not re.fullmatch(r'[A-Z0-9]{3,10}',station) or not any(c.isdigit() for c in station) or station in ('N0CALL','TEST01','YOURCALL'):
        return None,'no-unambiguous-callsign'
    url='https://database.radioid.net/api/dmr/user/?'+urllib.parse.urlencode({'callsign':station,'callsign_sel':'='})
    try:
        req=urllib.request.Request(url,headers={'User-Agent':'AllTune2-DMR-Lookup/1.0 (+https://github.com/TerryClaiborne/alltune2)','Accept':'application/json'})
        with urllib.request.urlopen(req,timeout=5) as response:
            if urllib.parse.urlsplit(response.geturl()).scheme!='https':return None,'online-unavailable'
            raw=response.read(65537)
        if len(raw)>65536:return None,'online-invalid-response'
        data=json.loads(raw)
        if not isinstance(data,dict) or not isinstance(data.get('results'),list):return None,'online-invalid-response'
        rows=data['results'];pages=data.get('pages')
        if type(pages) is not int or pages not in (0,1):return None,'online-ambiguous'
        if not rows:return None,'online-not-found'
        if pages!=1:return None,'online-invalid-response'
        ids=set()
        for row in rows:
            if not isinstance(row,dict) or str(row.get('callsign','')).strip().upper()!=station:return None,'online-invalid-response'
            value=str(row.get('id',''))
            if not re.fullmatch(r'[1-9][0-9]{6}',value):return None,'online-invalid-response'
            ids.add(value)
        if len(ids)!=1:return None,'online-ambiguous'
        return next(iter(ids)),'matched-online-database'
    except (OSError,ValueError,TypeError):return None,'online-unavailable'


def select_nxdn_identity(station, text):
    old=parse(text).get('identity','source_id',fallback='')
    current=nxdn_number(old)
    if current and current!='12345':return current,'existing-id-retained'
    if not current and not provisioning_placeholder(old):
        raise RuntimeError('NXDN Source ID must be a number in 1-65519; correct the existing setting')
    value,status=online_nxdn_identity(station)
    if value:return value,status
    if status in ('online-unavailable','online-invalid-response'):
        value,local_status=local_nxdn_identity(station)
        if value:return value,local_status
    return '12345','fallback-12345-'+status


def provisioning_placeholder(value):
    value = value.strip().strip('"\'').strip()
    return not value or value.upper().startswith(('YOUR_', 'YOUR ')) or value.upper() in ('CHANGE_ME', 'PASSWORD')


def local_bridge_identity(station, native, *, paths=None):
    """Optional one-time import. Never change legacy files or use another station's IDs.

    A legacy callsign must agree with the selected native/ASL station before
    its numeric identities are eligible. Existing native IDs take precedence;
    conflicts leave missing identities unresolved rather than guessing.
    """
    if paths is None:
        paths = (Path('/opt/Analog_Bridge/Analog_Bridge.ini'),
                 Path('/opt/MMDVM_Bridge/DVSwitch.ini'),
                 Path('/opt/MMDVM_Bridge/MMDVM_Bridge.ini'))
    def call(value):
        value = value.strip().strip('"\'').upper()
        return value if re.fullmatch(r'[A-Z0-9/]{3,10}', value) and any(c.isdigit() for c in value) and value not in ('N0CALL','TEST01','YOURCALL') else None
    def unique(values):
        return next(iter(values)) if len(values)==1 else None
    def fields(path, names):
        values={name:set() for name in names}
        try:
            fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            with os.fdopen(fd,'rb') as f:
                st=os.fstat(f.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_mode&0o022: return values
                data=f.read(1024*1024+1)
            if len(data)>1024*1024 or b'\0' in data: return values
            for line in data.decode('utf-8-sig').splitlines():
                key,sep,value=line.partition('='); key=key.strip().lower()
                if not sep or key not in values: continue
                value=value.split(';',1)[0].split('#',1)[0].strip().strip('"\'')
                if value: values[key].add(value)
        except (OSError,UnicodeError): pass
        return values
    legacy=fields(paths[0],{'gatewaycallsign','gatewaydmrid','repeaterid'})
    legacy_calls={c for v in legacy['gatewaycallsign'] if (c:=call(v))}
    for path in paths[1:]:
        for values in fields(path,{'gatewaycallsign','callsign'}).values():
            legacy_calls.update(c for v in values if (c:=call(v)))
    if not station and not any(call(c.get('identity','callsign',fallback='')) for c in native.values()): station=unique(legacy_calls)
    base_ids=set(); repeaters=set(); observed={}
    if not station: return None,None,{},'no-unambiguous-callsign'
    for kind,c in native.items():
        if kind not in ('bmtd','tgifd','ipsc3d'): continue
        if call(c.get('identity','callsign',fallback=''))!=station: continue
        base=c.get('identity','dmr_id',fallback='').strip().strip('"\'')
        radio=c.get('identity','hotspot_radio_id',fallback='').strip().strip('"\'')
        if re.fullmatch(r'[1-9][0-9]{6}',base): base_ids.add(base)
        if re.fullmatch(r'[1-9][0-9]{6,8}',radio): observed[kind]=radio
    # The old public installer takes the base ID and repeater ID from Analog
    # Bridge. Only import when its own callsign confirms the same operator.
    if legacy['gatewaycallsign'] and {call(v) for v in legacy['gatewaycallsign']}=={station}:
        base=unique(legacy['gatewaydmrid']); repeater=unique(legacy['repeaterid'])
        if base and re.fullmatch(r'[1-9][0-9]{6}',base) and not base_ids: base_ids.add(base)
        if len(legacy['repeaterid'])>1: return station,unique(base_ids),{},'hotspot-id-missing-or-ambiguous'
        if repeater and re.fullmatch(r'[1-9][0-9]{6,8}',repeater): repeaters.add(repeater)
    base=unique(base_ids)
    if not base: return station,None,{},'dmr-id-missing-or-ambiguous'
    for kind,radio in observed.items():
        r=str(int(radio)-1) if kind=='tgifd' else radio
        if r.startswith(base) and len(r) in (7,8,9): repeaters.add(r)
        else: return station,base,{},'hotspot-id-review-required'
    repeater=unique(repeaters)
    if not repeater or not repeater.startswith(base): return station,base,{},'hotspot-id-missing-or-ambiguous'
    tgif=str(int(repeater)+1)
    if len(tgif)>9 or not tgif.startswith(base): return station,base,{},'hotspot-id-review-required'
    return station,base,{'bmtd':repeater,'ipsc3d':repeater,'tgifd':tgif},'matched-local-identity'


def provision_known(text, example, kind, endpoint, station=None, credentials=None, dmr_id=None, nxdn_id=None, hotspot_id=None):
    """Stage a complete new schema or fill missing verified fields on upgrade.
    Report unresolved placeholders even when their keys are present. A new
    candidate is not an enabled configuration until its readiness is verified.
    """
    fresh = not text.strip()
    c=parse(text); ex=parse(example); credentials=credentials or {}
    vals={('native_audio','usrp_host'):endpoint['host'],
          ('native_audio','usrp_listen_port'):str(endpoint['backend_listen']),
          ('native_audio','usrp_send_port'):str(endpoint['asterisk_listen'])}
    if kind in ('bmtd','tgifd','ipsc3d','m17d'):
        vals.update({('private_node','mynode'):endpoint['main'],('private_node','private_node'):endpoint['private']})
    endpoint_keys=set(vals)
    if station: vals['identity','callsign']=station
    if dmr_id and kind in ('bmtd','tgifd','ipsc3d'): vals['identity','dmr_id']=dmr_id
    if hotspot_id and kind in ('bmtd','tgifd','ipsc3d'): vals['identity','hotspot_radio_id']=hotspot_id
    if dmr_id and kind=='p25d': vals['identity','source_id']=dmr_id
    if dmr_id and kind=='ysfd': vals['fcs','radio_id']=dmr_id
    if kind=='nxdnd' and nxdn_id: vals['identity','source_id']=nxdn_id
    if kind=='bmtd' and credentials.get('BM_SelfcarePassword'): vals['brandmeister','password']=credentials['BM_SelfcarePassword']
    if kind=='tgifd' and credentials.get('TGIF_HotspotSecurityKey'): vals['tgif','security_key']=credentials['TGIF_HotspotSecurityKey']
    # For a new candidate only, start from the complete documented schema.
    # Keep placeholders visible; never present the candidate as ready for TX.
    # For upgrades, fill missing generic audio fields, not private values or
    # new server credentials. Existing custom settings take precedence.
    if fresh:
        text=example; c=parse(text)
    generic_audio={'enabled','receive_only','rx_gain','tx_gain','limiter','agc_enabled','agc_target_rms','agc_min_gain','agc_max_gain','agc_attack_ms','agc_release_ms','agc_noise_gate_rms','agc_peak_limit','rx_playout_delay_ms','rx_end_hold_ms'}
    for key in generic_audio:
        if ex.has_option('native_audio',key) and not c.has_option('native_audio',key): vals['native_audio',key]=ex.get('native_audio',key)
    replacements={}
    for (sec,key),value in vals.items():
        if not ex.has_option(sec,key): continue
        need(isinstance(value,str) and not any(ch in value for ch in '\r\n\0'),'Invalid discovered value')
        if c.has_option(sec,key):
            old=c.get(sec,key)
            if (sec,key) in endpoint_keys and not fresh and not provisioning_placeholder(old):
                need(old.strip().strip('"\'')==value,'Existing endpoint differs; retained for review: '+sec+'.'+key)
            if ((sec,key) in endpoint_keys and fresh) or provisioning_placeholder(old) or (kind=='nxdnd' and (sec,key)==('identity','source_id') and nxdn_number(old)=='12345' and old.strip()!=value):
                c.set(sec,key,value); replacements[sec,key]=value
            continue
        if not c.has_section(sec): c.add_section(sec)
        c.set(sec,key,value)
    # These reflector destination fields are supplied by the resolver at
    # connection time, not station-registration fields for initial setup.
    dynamic={'p25d':{'p25.host','p25.talkgroup'}, 'nxdnd':{'nxdn.host','nxdn.talkgroup'},
             'ysfd':{'ysf.host','ysf.target'}, 'dstard':{'dstar.host','dstar.target'}}.get(kind,set())
    missing=[]
    for sec in ex.sections():
        for key in ex[sec]:
            field=sec+'.'+key
            if not c.has_option(sec,key): missing.append(field)
            elif provisioning_placeholder(c.get(sec,key)) and field not in dynamic:
                # Empty example fields such as optional protocol options are valid.
                if c.get(sec,key).strip() or ex.get(sec,key).strip(): missing.append(field)
    lines=text.splitlines(); inserted={}; sec=''
    for i,line in enumerate(lines):
        t=line.strip()
        if t.startswith('['): sec=t[1:-1]
        elif t and not t.startswith((';','#')) and '=' in t:
            key=t.split('=',1)[0].strip()
            if (sec,key) in replacements: lines[i]=f'{key} = {replacements[sec,key]}'
    prior=parse(text)
    for sec in c.sections():
        new=[f'{k} = {v}' for k,v in c.items(sec,raw=True) if not prior.has_option(sec,k)]
        if new: inserted[sec]=new
    for sec,entries in inserted.items():
        match=next((i for i,l in enumerate(lines) if l.strip()==f'[{sec}]'),None)
        if match is None: lines.extend(['',f'[{sec}]',*entries])
        else: lines[match+1:match+1]=entries
    out='\n'.join(lines)+'\n' if inserted or replacements else text
    need(parse(out)==c,'Prefill verification failed')
    return out,sorted(missing)


def stage_known_configs(root, destination, *, verified_endpoint=None):
    """Private, non-activating configuration staging for an existing ASL3 node."""
    root=Path(root).absolute(); protected_dir(root)
    destination=Path(destination).absolute()
    need(not os.path.lexists(destination),'Output directory already exists')
    need(destination.resolve()==destination and not destination.is_relative_to(root),'Use a private staging directory outside the web tree')
    main_path=root/'config.ini'; main={}; original_main=None
    if os.path.lexists(main_path):
        protected_file(main_path); original_main=read_text(main_path); main=flat_values(original_main)
    if verified_endpoint is None:
        args=['/bin/bash','-c','source "$1"; shift; private_audio_plan "$@"','prefill',str(root/'bin/alltune2-private-link.sh'),'plan','/etc/asterisk/rpt.conf','--station']
        for field,opt in [('MYNODE','--main'),('DVSWITCH_NODE','--private')]:
            if str(main.get(field,'')).isdigit(): args.extend([opt,str(main[field])])
        result=subprocess.run(args,text=True,capture_output=True,timeout=40)
        need(result.returncode==0,'Asterisk endpoint discovery failed; no configurations written')
        ep=json.loads(result.stdout);need(ep['action']=='reuse-existing','Existing endpoint required')
    else:
        ep = verified_endpoint
        need(ep.get('action') in ('reuse-existing','propose-new') and ep.get('host') == '127.0.0.1', 'Invalid installer endpoint plan')
    configs={}; calls=set()
    for kind,rel in BACKENDS.items():
        live,example=config_paths(root,rel); text=read_text(live) if live.exists() else ''
        c=parse(text);call=c.get('identity','callsign',fallback='').strip(' \"\'').upper()
        if re.fullmatch(r'[A-Z0-9/]{3,10}',call) and any(ch.isdigit() for ch in call) and call not in ('N0CALL','TEST01','YOURCALL'):calls.add(call)
        configs[kind]=(rel,text,read_text(example))
    # Existing native identities take precedence. An explicit ASL CW ID is
    # a fallback only when there is no existing station identity.
    station=next(iter(calls)) if len(calls)==1 else ep.get('station_callsign') if not calls else None
    safecreds={k:v for k,v in main.items() if k in ('BM_SelfcarePassword','TGIF_HotspotSecurityKey') and isinstance(v,str) and v and v not in ('CHANGE_ME','PASSWORD') and not v.startswith('YOUR_') and v==v.strip() and not any(ch in v for ch in (chr(34),chr(39),chr(92),';','#',chr(13),chr(10),chr(0)))}
    outputs={}; report={}
    station,identity,hotspots,identity_status=local_bridge_identity(station,{kind:parse(text) for kind,(_,text,_) in configs.items()})
    if station and not identity:
        native_dmr=[parse(configs[k][1]) for k in ('bmtd','tgifd','ipsc3d')]
        # Existing conflicting identities must be resolved by the operator.
        if all(provisioning_placeholder(c.get('identity','dmr_id',fallback='')) for c in native_dmr):
            identity,identity_status=online_dmr_identity(station)
    # A new single-station installation has no chosen ESSID yet. Supply the
    # documented 01/02 convention only if no existing hotspot ID was supplied;
    # otherwise leave ambiguity for the operator. Never replace a chosen ID.
    if identity and not hotspots and all(not configs[k][1].strip() for k in ('bmtd','tgifd','ipsc3d')):
        hotspots={'bmtd':identity+'01','ipsc3d':identity+'01','tgifd':identity+'02'}
    nxdn_id,nxdn_status=select_nxdn_identity(station,configs['nxdnd'][1])
    for kind,(rel,text,ex) in configs.items():
        out,missing=provision_known(text,ex,kind,ep,station,safecreds,identity,nxdn_id,hotspots.get(kind))
        # Publish the canonical migrated candidate, not the raw prefill.
        # Otherwise recognized aliases validated by preflight survive in the
        # installed INI, and the next setup can reject the same private file.
        outputs[rel]=migration_candidate(out,ex,kind) if text.strip() else annotate_config(out,ex)
        report[kind]={'unfilled_fields':missing}
        if kind in ('bmtd','tgifd','ipsc3d'):
            report[kind]['identity_status']=identity_status
        if kind=='ipsc3d' and text.strip():
            # PASSWORD may be an actual shared server key. Existing nonempty
            # values are retained, never reported as absent solely for this
            # spelling. Fresh example placeholders still require verification.
            original=parse(text); retained=[]
            for field in missing:
                sec,key=field.rsplit('.',1)
                if key=='security_key' and (sec=='ipsc3' or sec.startswith('server_')) and original.get(sec,key,fallback='').strip().strip(chr(34)).strip(chr(39)).upper()=='PASSWORD':
                    retained.append(field)
            if retained:
                report[kind]['existing_shared_keys_retained']=retained
                report[kind]['unfilled_fields']=[field for field in missing if field not in retained]
        if kind=='nxdnd':
            actual=parse(out).get('identity','source_id',fallback='').strip()
            report[kind]['identity_status']=nxdn_status
            if not nxdn_number(actual):
                report[kind]['unfilled_fields']=sorted(set(missing)|{'identity.source_id'})
    main_example=read_text(root/'config.ini.example')
    main_text=original_main if original_main is not None else main_example
    current=flat_values(main_text)
    main_defaults={'MYNODE':ep['main'],'DVSWITCH_NODE':ep['private'],'DSTAR_ENABLED':'0','P25_ENABLED':'0','NXDN_ENABLED':'0','ALLTUNE2_AUTH_ENABLED':'0','ALLTUNE2_ADMIN_USER':'admin','ALLTUNE2_ADMIN_PASSWORD_HASH':'','BM_SelfcarePassword':'CHANGE_ME','TGIF_HotspotSecurityKey':'CHANGE_ME'}
    if original_main is None and station:
        main_defaults.update(DSTAR_ENABLED='1',NXDN_ENABLED='1',P25_ENABLED='1' if identity else '0')
        for key in ('DSTAR_ENABLED','P25_ENABLED','NXDN_ENABLED'):
            main_text,n=re.subn(r'(?m)^'+key+r'\s*=.*$',key+' = '+main_defaults[key],main_text)
            need(n==1,'Missing fresh mode flag: '+key)
        current=flat_values(main_text)
    for key,val in main_defaults.items():
        if key not in current:
            main_text+=('\n' if main_text and not main_text.endswith('\n') else '')+key+' = "'+val+'"\n'
        elif key in ('MYNODE','DVSWITCH_NODE') and provisioning_placeholder(current[key]):
            main_text,n=re.subn(r'(?m)^\s*'+key+r'\s*=.*$',key+' = "'+val+'"',main_text)
            need(n==1,'Ambiguous main node placeholder')
    outputs['config.ini']=validated_main_candidate(original_main,main_text,main_example)
    current=flat_values(main_text)
    report['main']={'unfilled_fields':sorted(k for k,v in flat_values(main_example).items() if k not in current or (v and provisioning_placeholder(current[k])))}
    protected_dir(destination.parent)
    destination.mkdir(mode=0o700)
    destination.chmod(0o700)
    for rel,content in outputs.items():
        p=destination/rel
        # Intermediate mkdir(parents=True) otherwise uses the caller's umask.
        for parent in reversed(p.relative_to(destination).parents):
            if str(parent)!='.':
                directory=destination/parent
                if not directory.exists():
                    directory.mkdir(mode=0o700); directory.chmod(0o700)
        with p.open('x') as f: os.fchmod(f.fileno(),0o600);f.write(content)
    print(json.dumps(report,sort_keys=True,indent=2))
    print('Private staged configurations only; no live settings or services changed.')



def staged_config_inputs(root, directory):
    """Load the exact private output of stage_known_configs for installation.

    No system writes. Require the full nine-file inventory and reject public
    or insecure staging, unexpected files, symlinks and excessive input.
    The existing release transaction validates the contents again against the
    current live configurations before it can write anything.
    """
    import grp
    root=Path(root).absolute(); directory=Path(directory).absolute()
    protected_dir(directory)
    need(not directory.is_relative_to(root) and not root.is_relative_to(directory),'Staging must be outside the application')
    expected={'config.ini',*BACKENDS.values()}
    dirs={str(parent) for rel in expected for parent in Path(rel).parents if str(parent)!='.'}
    seen=set(); seen_dirs=set()
    need(stat.S_IMODE(directory.stat().st_mode)==0o700,'Private staging directory must have mode 0700')
    for path in directory.rglob('*'):
        rel=str(path.relative_to(directory)); meta=path.lstat()
        if stat.S_ISDIR(meta.st_mode):
            protected_dir(path)
            need(rel in dirs and not meta.st_mode&0o077,'Unexpected or non-private staging directory')
            seen_dirs.add(rel); continue
        need(rel in expected,'Unexpected private staging file')
        protected_file(path)
        need(stat.S_IMODE(meta.st_mode)==0o600 and meta.st_size<=1024*1024,'Unsafe private staging permissions or size')
        seen.add(rel)
    need(seen==expected and seen_dirs==dirs,'Incomplete private configuration staging inventory')
    def read(rel):
        path=directory/rel; meta=protected_file(path)
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,'rb') as stream:
            before=os.fstat(stream.fileno()); need(os.path.samestat(meta,before),'Private staging file changed')
            data=stream.read(1024*1024+1); after=os.fstat(stream.fileno())
        need(len(data)<=1024*1024 and (before.st_size,before.st_mtime_ns,before.st_ctime_ns)==(after.st_size,after.st_mtime_ns,after.st_ctime_ns),'Private staging file changed')
        return data
    gid=grp.getgrnam('www-data').gr_gid
    inputs={kind:(read(rel),gid) for kind,rel in BACKENDS.items()}
    for data,_ in inputs.values(): parse(data.decode('utf-8'))
    main=(read('config.ini'),gid)
    original=root/'config.ini'; example=root/'config.ini.example'; protected_file(example)
    if os.path.lexists(original): protected_file(original)
    validated_main_candidate(read_text(original) if original.exists() else None,main[0].decode('utf-8'),read_text(example))
    return inputs,main


def cli():
    if len(sys.argv)==4 and sys.argv[1]=='--stage-known-configs':
        stage_known_configs(Path(sys.argv[2]),Path(sys.argv[3]));return
    if len(sys.argv) in (3,4) and sys.argv[1]=='--batch-plan':
        print(json.dumps(batch_plan(Path(sys.argv[2]),Path(sys.argv[3]) if len(sys.argv)==4 else None),sort_keys=True)); return
    check_only = len(sys.argv)>1 and sys.argv[1]=='--check'
    if len(sys.argv) != (5 if check_only else 4): raise SystemExit('Usage: migrator [--check] LIVE EXAMPLE KIND | --batch-plan APP_ROOT')
    offset = 1 if check_only else 0
    live=Path(sys.argv[1+offset]); example=Path(sys.argv[2+offset]); kind=sys.argv[3+offset].lower()
    if kind not in BACKENDS: raise SystemExit('invalid kind')
    if live.is_symlink() or not live.is_file() or example.is_symlink() or not example.is_file(): raise SystemExit('missing or unsafe config or example')
    old=read_text(live); new=migration_candidate(old, read_text(example),kind)
    if new==old: print('UNCHANGED'); return
    if check_only: print('NEEDS_MIGRATION'); return
    st=live.stat(); atomic_bytes(live,new.encode(),stat.S_IMODE(st.st_mode),st.st_uid,st.st_gid)
    print('MIGRATED')

if __name__=='__main__':
    try: cli()
    except (OSError, RuntimeError, ValueError) as exc:
        # Never include OS-provided private file contents in CLI error output.
        raise SystemExit('Configuration transaction/preflight failed: '+(str(exc) if type(exc) is RuntimeError else 'private details suppressed')) from None
