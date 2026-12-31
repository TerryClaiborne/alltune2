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

# Only these stored YSFD values are safe to initialize from the example.
# Dashboard destinations are resolved at connection time. FCS frequencies
# and locator are editable informational defaults, not discovered RF/location.
# Missing identity stays visibly unconfigured until verified discovery.
YSFD_INITIAL_FIELDS = {
    ('identity','callsign'): {'YOUR_CALLSIGN'},
    ('ysf','protocol'): set(),
    ('ysf','host'): {'YOUR_REFLECTOR_HOST'},
    ('ysf','port'): set(),
    ('ysf','target'): {'YOUR_YSF_TARGET'},
    ('ysf','tx_mode'): set(),
    ('ysf','dgid'): set(),
    ('fcs','radio_id'): {'YOUR_FCS_RADIO_ID','YOUR_DMR_ID'},
    ('fcs','rx_frequency'): {'YOUR_RX_FREQUENCY_HZ'},
    ('fcs','tx_frequency'): {'YOUR_TX_FREQUENCY_HZ'},
    ('fcs','locator'): {'YOUR_GRID_LOCATOR'},
}


def ysfd_initial_missing(section,key,value):
    marker=value.strip().strip(chr(34)).strip(chr(39)).strip().upper()
    return not marker or marker in YSFD_INITIAL_FIELDS.get((section,key),set())


def configuration_aliases(kind):
    if kind in ('bmtd','tgifd','ipsc3d'):
        return [('tlv','rx_port','control','rx_port')] + ([('tlv','inbound_slot','control','inbound_slot')] if kind=='tgifd' else [])
    if kind=='m17d':
        return [('usrp','host','native_audio','usrp_host'),
                ('usrp','listen_port','native_audio','usrp_listen_port'),
                ('usrp','send_port','native_audio','usrp_send_port')] + [
                ('audio',key,'native_audio',key) for key in ('rx_gain','tx_gain','agc_enabled')]
    return []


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
            notes=[line for line in lines[a:z] if line.lstrip().startswith((';','#'))]
            lines[a:z]=notes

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
    aliases = configuration_aliases(kind)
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

    # Historical compatibility is independent of the TLV section. These
    # exact retired keys occur in the public history and former setup templates.
    # The original INIs are retained by normal setup. Custom active paths are
    # not discarded; default paths can be retired without changing operation.
    if kind in ('bmtd','tgifd','ipsc3d','m17d'):
        if oldcfg.has_option('private_node','asterisk_bin') and oldcfg.get('private_node','asterisk_bin').strip().strip(chr(34)).strip(chr(39))=='/usr/sbin/asterisk':
            remove_key('private_node','asterisk_bin')
    if kind in ('tgifd','ipsc3d'):
        # Native registration no longer consumes RF metadata. Preserve its
        # original text in concise inert comments rather than silently losing
        # customized historic fields. Do not accept unknown metadata keys.
        retired = {'slots'} if kind=='ipsc3d' else {
            'rx_frequency','tx_frequency','power','color_code','latitude','longitude',
            'height','location','description','slots','url','version','software'}
        default_slot = '2' if kind=='tgifd' else '4'
        if oldcfg.has_section('mmdvm'):
            notes=[]
            for key,value in oldcfg.items('mmdvm',raw=True):
                if key not in retired: continue
                if key!='slots' or value.strip().strip(chr(34)).strip(chr(39))!=default_slot:
                    notes.append('; Retired mmdvm.'+key+' = '+value)
                remove_key('mmdvm',key)
            if not list(current_values()['mmdvm']):
                remove_section('mmdvm')
                if notes: lines.extend(['',*notes])
    if kind=='m17d':
        defaults={('private_node','analog_bridge_service'):'analog_bridge',
                  ('runtime','ready_file'):'/run/alltune2-m17-ready',
                  ('runtime','retune_file'):'/run/alltune2-m17-retune',
                  ('runtime','retune_ack_file'):'/run/alltune2-m17-retune-ack',
                  ('runtime','state_file'):'/var/www/html/alltune2/run/alltune2-m17d.state'}
        for (section,key),value in defaults.items():
            if oldcfg.get(section,key,fallback='').strip().strip(chr(34)).strip(chr(39))==value:
                remove_key(section,key)
        if current_values().has_section('runtime') and not list(current_values()['runtime']):remove_section('runtime')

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
                missing = ysfd_initial_missing(sec,key,previous) if kind=='ysfd' and (sec,key)==('fcs','radio_id') else provisioning_placeholder(previous)
                if not missing and not (kind=='nxdnd' and (sec,key)==('identity','source_id') and nxdn_number(previous)=='12345'):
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

    if kind=='ysfd':
        # Apply the same rule to direct migration and staged installation.
        # Preserve every non-placeholder setting; malformed custom values
        # are rejected by the installer, not silently replaced with defaults.
        for sec,key in YSFD_INITIAL_FIELDS:
            if not excfg.has_option(sec,key): continue
            value=excfg.get(sec,key,raw=True)
            cfg=current_values()
            if not cfg.has_option(sec,key):
                set_if_missing(sec,key,value)
                continue
            old_value=cfg.get(sec,key,raw=True)
            if ysfd_initial_missing(sec,key,old_value) and old_value!=value:
                a,z=section_bounds(lines,sec)
                for i in range(a+1,z):
                    if not lines[i].lstrip().startswith((';','#')) and lines[i].split('=',1)[0].strip()==key:
                        lines[i]=f'{key} = {value}'
                        break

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
    if kind in ('bmtd','tgifd','ipsc3d'):
        GENERIC_DEFAULTS.add(('control','rx_port'))
    if kind=='tgifd': GENERIC_DEFAULTS.add(('control','inbound_slot'))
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
        # Earliest BMTD had no hotspot field and never used it for voice.
        # The current setup permits unconfigured networks; retain a visible
        # placeholder until a verified registration identity can be discovered.
        if kind=='bmtd' and 'identity.hotspot_radio_id' in missing_review:
            set_if_missing('identity','hotspot_radio_id',excfg.get('identity','hotspot_radio_id'))
            missing_review.remove('identity.hotspot_radio_id')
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


# Installed payload inventory used by native setup and its rollback checks.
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


# Service observations for the single native setup transaction.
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
        except (FileNotFoundError,ProcessLookupError):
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


def radio_markers_clear(roots, runtime, *, legacy_local=(), upgrade_runtime=False, stale_global=()):
    # Installer-only exemption for exact, independently verified obsolete
    # local records. Global and all other recovery markers remain strict.
    legacy_local=set(legacy_local)
    roots=tuple(roots)
    if legacy_local:
        # Only the installer may pass this independently verified set. The
        # complete BMTD historical trio remains a unit; obsolete root-owned
        # TGIF/IPSC3 local observations and PID hints may also be retained in
        # the protected original tree. Global /run recovery state is NEVER
        # exempted. Ordinary radio callers pass no exemptions.
        need(len(roots)==1 and all(p.parent==roots[0]/'run' for p in legacy_local),
             'Invalid legacy marker exemption directory')
        names={p.name for p in legacy_local}
        known=set(RADIO_MARKERS)|{'alltune2-m17d.state','alltune2-legacy-route.json',
                                  'alltune2-hblink-audio.state','alltune2-hblink-audio.pid',
                                  'alltune2-tgif-hblink.state','alltune2-tgif-hblink.pid'}
        need(not names.difference(known),'Invalid legacy marker exemption')
    for root in roots:
        directory=root/'run'
        if upgrade_runtime:upgrade_runtime_dir(directory)
        else:protected_dir(directory)
        for name in RADIO_MARKERS:
            need(not os.path.lexists(directory/name) or directory/name in legacy_local,'Unresolved native marker: '+name)
        # M17 intentionally retains an inactive display record after disconnect.
        p=directory/'alltune2-m17d.state'
        if os.path.lexists(p) and p not in legacy_local:
            if upgrade_runtime:raw=upgrade_runtime_bytes(p)
            else:
                protected_file(p); need(p.stat().st_size<=2048,'Invalid M17 observation');raw=p.read_bytes()
            rows=[line.partition('=') for line in raw.decode('utf-8').splitlines()]
            values={k:v for k,s,v in rows if s}
            need(len(rows)==len(values) and set(values)=={'active','target','host','port','module'} and values['active']=='false' and all(values[k]=='' for k in ('host','port','module')),'M17 observation not idle')
        p=directory/'alltune2-legacy-route.json'
        if os.path.lexists(p) and p not in legacy_local:
            if upgrade_runtime:raw=upgrade_runtime_bytes(p,web_owned=True)
            else:
                protected_file(p); need(p.stat().st_size<=2048,'Invalid pre-upgrade route record');raw=p.read_bytes()
            r=json.loads(raw)
            need(isinstance(r,dict) and set(r)=={'phase','mode','target','grace_until'} and r['phase']=='idle' and r['mode']==r['target']=='' and type(r['grace_until']) in (int,float) and r['grace_until']==0,'Unresolved pre-upgrade route record')
    protected_dir(runtime)
    stale_global=set(stale_global)
    global_names=set(RADIO_MARKERS)|{'alltune2-bm-receive.state','alltune2-bm-receive.pid'}
    need(all(p.parent==runtime and p.name in global_names for p in stale_global),
         'Invalid global recovery exemption')
    for name in (*RADIO_MARKERS,'alltune2-m17-recovery.sha256','alltune2-m17-retune-handoff','alltune2-m17-link-ready'):
        need(not os.path.lexists(runtime/name) or runtime/name in stale_global,
             'Unresolved global radio marker: '+name)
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


def radio_native_absent(run=subprocess.run, proc_root=Path('/proc'), *, roots=(Path('/var/www/html/alltune2'),)):
    """Reject only the native executables owned by these exact application trees.

    The old pgrep/filename rule rejected an independent executable anywhere
    on the host with the same basename. An unrelated executable is not AllTune2
    ownership and must be left alone. Audio endpoints are checked separately
    in radio_udp_ownership; absence here is not standalone radio-idle proof.

    A replaced/deleted AllTune2 binary may still be executing. Linux exposes
    its original path with ' (deleted)' in /proc/<pid>/exe; include that identity.
    A process whose root identity cannot be inspected is a hard stop, not
    permission to declare the system idle.
    """
    roots=tuple(Path(x).absolute() for x in roots)
    need(bool(roots) and all(str(p).startswith('/') and '..' not in p.parts for p in roots),
         'Invalid native process inventory roots')
    expected=set()
    for root in roots:
        expected.update(str(root / backend / 'bin' / name) for backend,names in (
            ('bmtd', ('bmtd','bmtdamd')),
            ('tgif', ('tgifd','tgifdamd')),
            ('ipsc3', ('ipsc3d-arm64','ipsc3d-amd64')),
            ('m17d', ('m17d-arm64','m17amd64')),
            *((kind,(kind+'-arm64',kind+'-amd64')) for kind in ('p25d','nxdnd','ysfd','dstard'))) for name in names)
    for p in proc_root.iterdir():
        if not p.name.isdecimal():continue
        try: executable=os.readlink(p/'exe')
        except (FileNotFoundError,ProcessLookupError):continue
        except PermissionError:
            try:need(p.stat().st_uid!=0,'Root process inventory unavailable')
            except (FileNotFoundError,ProcessLookupError):pass
            continue
        if executable.endswith(' (deleted)'): executable=executable[:-10]
        need(executable not in expected,'AllTune2 native backend executable still running')
    # Transient M17 unit is managed independently of the four reflector units.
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
        radio_native_absent(run,proc_root,roots=roots)
        out=radio_command(run,['/usr/bin/ss','-H','-u','-a','-n','-p']).stdout
        radio_udp_ownership(out,listen,peer,ast,proc_root)
    nodes(); snapshot(); nodes(); snapshot()
    return True


# Internal orchestration for a single, dedicated installation backup directory.
# The caller must stage and independently activate the persistent ingress fence,
# provision protected directories and the lock, and supply real observation
# callbacks. This is not a public CLI or a replacement for platform provisioning.


def annotate_config(text, example, flat=False):
    """Keep private live settings concise; documentation belongs in examples.

    Only generated AllTune2 documentation is removed. Operator comments and
    all assignments (including PHP's hash-prefixed settings) stay verbatim.
    Verify with the authoritative parser before returning a candidate.
    """
    reader = flat_values if flat else parse
    before = reader(text)
    reader(example)
    generated_headers = {
        '; AllTune2 configuration example. Do not use example identities or credentials.',
        '; Existing private configuration values must be preserved during updates.',
    }
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith('; AllTune2: ') or stripped in generated_headers:
            continue
        if not stripped and (not lines or not lines[-1].strip()):
            continue
        lines.append(line)
    while lines and not lines[-1].strip():
        lines.pop()
    out = '\n'.join(lines) + ('\n' if lines else '')
    need(before == reader(out), 'Comment update would change configuration values')
    return out


def migration_candidate(old, example, kind, *, discovered=None):
    """One candidate for preflight, direct migration and protected installation."""
    migrated = migration_text(old, example, kind, discovered=discovered)
    # An ordinary update is not a documentation cleanup. Preserve the exact
    # existing bytes when migration did not change the parsed configuration.
    if parse(migrated) == parse(old):
        return old
    return annotate_config(migrated, example)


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
    # Existing validated main settings, including comments and spacing, do
    # not need to be rewritten just because setup was run again.
    if before is not None and candidate == current:
        return before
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
    return not value or value.upper().startswith(('YOUR_', 'YOUR ')) or value.upper() in ('CHANGE_ME', 'PASSWORD', 'YOURCALL')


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
    # Preserve each independently configured registration ID. In particular,
    # a TGIF hotspot need not be the BM registration ID plus one. The old
    # Analog Bridge convention is eligible only when no native IDs exist.
    if observed:
        return station,base,observed,'existing-independent-native-identities'
    repeater=unique(repeaters)
    if not repeater or not repeater.startswith(base): return station,base,{},'hotspot-id-missing-or-ambiguous'
    tgif=str(int(repeater)+1)
    if len(tgif)>9 or not tgif.startswith(base): return station,base,{},'hotspot-id-review-required'
    return station,base,{'bmtd':repeater,'ipsc3d':repeater,'tgifd':tgif},'matched-local-legacy-identity'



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
    legacy_fields={(target,newkey):(source,key) for source,key,target,newkey in configuration_aliases(kind) if c.has_option(source,key)}
    generic_audio={'enabled','receive_only','rx_gain','tx_gain','limiter','agc_enabled','agc_target_rms','agc_min_gain','agc_max_gain','agc_attack_ms','agc_release_ms','agc_noise_gate_rms','agc_peak_limit','rx_playout_delay_ms','rx_end_hold_ms'}
    for key in generic_audio:
        if ex.has_option('native_audio',key) and not c.has_option('native_audio',key) and ('native_audio',key) not in legacy_fields: vals['native_audio',key]=ex.get('native_audio',key)
    replacements={}
    for (sec,key),value in vals.items():
        if not ex.has_option(sec,key): continue
        if (sec,key) in legacy_fields and not c.has_option(sec,key):
            if (sec,key) in endpoint_keys:
                legacy=c.get(*legacy_fields[sec,key]).strip().strip(chr(34)).strip(chr(39))
                need(legacy==value,'Existing legacy endpoint differs; retained for review: '+sec+'.'+key)
            continue
        need(isinstance(value,str) and not any(ch in value for ch in '\r\n\0'),'Invalid discovered value')
        if c.has_option(sec,key):
            old=c.get(sec,key)
            if (sec,key) in endpoint_keys and not fresh and not provisioning_placeholder(old):
                need(old.strip().strip('"\'')==value,'Existing endpoint differs; retained for review: '+sec+'.'+key)
            missing = ysfd_initial_missing(sec,key,old) if kind=='ysfd' and (sec,key)==('fcs','radio_id') else provisioning_placeholder(old)
            if ((sec,key) in endpoint_keys and fresh) or missing or (kind=='nxdnd' and (sec,key)==('identity','source_id') and nxdn_number(old)=='12345' and old.strip()!=value):
                c.set(sec,key,value); replacements[sec,key]=value
            continue
        if not c.has_section(sec): c.add_section(sec)
        c.set(sec,key,value)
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
    if kind=='ysfd':
        # Resolve safe initial values before reporting missing station fields.
        # Repeat migration during installer preflight remains idempotent.
        out=migration_text(out,example,kind)
        c=parse(out)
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
    return out,sorted(missing)


def legacy_tgif_example(root, example):
    """Import the selected TGIF peer from the historical HBLink live profile.

    The peer registration ID is not a DMR subscriber ID. Keep the original
    profile in the protected tree; never use another HBLink peer or master.
    """
    path=root/'tgif-hblink/hblink.cfg'
    if not os.path.lexists(path):return example,None
    protected_dir(path.parent);need(protected_file(path).st_size<=1024*1024,'Legacy TGIF profile too large')
    old=configparser.ConfigParser(interpolation=None,strict=True,empty_lines_in_values=False)
    try:old.read_string(read_text(path))
    except (configparser.Error,UnicodeError):raise RuntimeError('Legacy TGIF profile syntax requires review; private values retained') from None
    need(not old.defaults(),'Inherited legacy TGIF profile requires review')
    if not old.has_section('REPEATER-1'):return example,None
    peer=old['REPEATER-1']
    if peer.get('mode','').strip().upper()!='PEER' or peer.get('enabled','').strip().lower() not in ('true','yes','1','on'):return example,None
    call=peer.get('callsign','').strip().upper()
    if not re.fullmatch(r'[A-Z0-9/]{3,10}',call) or not any(c.isdigit() for c in call) or call in ('N0CALL','TEST01','YOURCALL'):return example,None
    radio=peer.get('radio_id','').strip();host=peer.get('master_ip','').strip();port=peer.get('master_port','').strip();key=peer.get('passphrase','').strip()
    need(re.fullmatch(r'[1-9][0-9]{6,8}',radio) is not None,'Invalid legacy TGIF registration ID; review retained profile')
    need(re.fullmatch(r'[A-Za-z0-9.-]+',host) is not None and re.fullmatch(r'[0-9]{1,5}',port) is not None and 1<=int(port)<=65535,'Invalid legacy TGIF endpoint; review retained profile')
    values={('identity','callsign'):call,('identity','hotspot_radio_id'):radio,('tgif','host'):host,('tgif','port'):port}
    if not provisioning_placeholder(key):
        need(not any(c in key for c in '\r\n\0'),'Unsupported legacy TGIF credential; review retained profile')
        values['tgif','security_key']=key
    section='';lines=[]
    for line in example.splitlines():
        text=line.strip()
        if text.startswith('['):section=text[1:-1]
        elif not text.startswith((';','#')) and '=' in text:
            field=text.split('=',1)[0].strip()
            if (section,field) in values:line=field+' = '+values[section,field]
        lines.append(line)
    return '\n'.join(lines)+'\n',call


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
    legacy_tgif_call=None
    rel,text,example=configs['tgifd']
    if not text.strip():
        example,legacy_tgif_call=legacy_tgif_example(root,example)
        configs['tgifd']=(rel,text,example)
        if legacy_tgif_call:calls.add(legacy_tgif_call)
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
        backend_station,backend_id=station,identity
        if kind=='tgifd' and legacy_tgif_call and legacy_tgif_call!=station:
            backend_station=legacy_tgif_call;backend_id,_=online_dmr_identity(legacy_tgif_call)
        out,missing=provision_known(text,ex,kind,ep,backend_station,safecreds,backend_id,nxdn_id,hotspots.get(kind))
        # Publish the canonical migrated candidate, not the raw prefill.
        # Otherwise recognized aliases validated by preflight survive in the
        # installed INI, and the next setup can reject the same private file.
        candidate=migration_candidate(out,ex,kind) if text.strip() else annotate_config(out,ex)
        # Prefill can also normalize text without changing a setting.
        outputs[rel]=text if text.strip() and parse(candidate)==parse(text) else candidate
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
