#!/usr/bin/env python3
"""Normal native setup on ASL3. Stage first; protect the complete old tree.
No RF operations, no bridge INI edits, no runtime API changes.
"""
import argparse, base64, contextlib, ctypes, fcntl, grp, hashlib, importlib.util, json
import glob, io, ipaddress, os, pwd, re, secrets, shutil, signal, stat, struct, subprocess, sys, tempfile, time
from pathlib import Path

APP=Path('/var/www/html/alltune2')
BACKUPS=Path('/var/backups/alltune2')
RPT=Path('/etc/asterisk/rpt.conf')
AST='/usr/sbin/asterisk'
FENCE=Path('/etc/apache2/conf-enabled/zzzz-alltune2-install-fence.conf')
MAINTENANCE_LOCK=Path('/run/lock/alltune2-maintenance.lock')
APACHE='apache2.service'
KINDS=('p25d','nxdnd','ysfd','dstard')
UNITS=tuple('alltune2-reflector@'+k+'.service' for k in KINDS)
# Exact stock unit from the accepted v1.81.4 production checkpoint.
# This is a retired integration artifact, NOT a release payload or unit to install.
# Unknown/customized templates, masks and drop-ins must not be deleted.
LEGACY_REFLECTOR_UNIT='/etc/systemd/system/alltune2-reflector@.service'
LEGACY_REFLECTOR_UNIT_SHA256=frozenset({'500148f5a54dc38e312f9868a933d50845476c61e640c79372bba871a0b91915'})

def verified_legacy_unit_template(path=Path(LEGACY_REFLECTOR_UNIT)):
    if not exists(path):return None
    rec=snapshot(path)
    need('data' in rec and rec['mode']==0o644 and rec['uid']==0 and rec['gid']==0 and
         sha(base64.b64decode(rec['data'])) in LEGACY_REFLECTOR_UNIT_SHA256,
         'Customized reflector service template requires review; no system unit modified')
    return rec

def preflight_reflector_unit_ownership(states):
    """Classify only stock v1.81.4 controllers. Never change an operator unit."""
    original=verified_legacy_unit_template()
    for u in UNITS:
        state=states[u]
        if state['load']=='not-found':
            need(original is None,'Reflector template is on disk but systemd has not loaded it; review daemon state')
            continue
        need(original is not None and state['load']=='loaded' and state['active'] in ('active','inactive') and
             state['enabled'] in ('enabled','disabled'),
             'Unsupported/modified reflector unit state: '+u)
        props=dict(line.split('=',1) for line in sc('show','--property=FragmentPath,DropInPaths',u).splitlines() if '=' in line)
        need(props=={'FragmentPath':LEGACY_REFLECTOR_UNIT,'DropInPaths':''},
             'Custom reflector service path or drop-ins; no system unit modified: '+u)
    return True

LEGACY=('mmdvm_bridge.service','analog_bridge.service','md380-emu.service','ysfgateway.service')
LEGACY_AUDIO='analog_bridge.service'
HERE=Path(__file__).resolve().parent
OLD=('bmtd','tgifd','ipsc3d','m17d')

def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    mod=importlib.util.module_from_spec(spec);sys.modules[name]=mod;spec.loader.exec_module(mod);return mod

def need(ok,message):
    if not ok:raise RuntimeError(message)

def failure_reason(error):
    # Keep the usual single-line actionable errors. For unexpected failures,
    # name the innermost application call site and errno, not private paths,
    # exception text, configuration values or a full traceback.
    if type(error) in (RuntimeError,InterruptedError):return str(error)
    detail=type(error).__name__
    tb=error.__traceback__;site=None
    while tb is not None:
        code=tb.tb_frame.f_code
        name=Path(code.co_filename).name
        if name in ('native_setup.py','alltune2-backend-config-migrate.py','migrator.py',
                    'alltune2-host-lists.py'):
            site=f'{name}:{tb.tb_lineno} ({code.co_name})'
        tb=tb.tb_next
    if site:detail+=' at '+site
    if isinstance(error,OSError) and type(error.errno) is int:
        detail+=' (errno '+str(error.errno)+')'
    return detail

def exists(p):return os.path.lexists(p)
def sha(data):return hashlib.sha256(data).hexdigest()
def cmd(*args,timeout=60):
    try:
        r=subprocess.run(list(map(str,args)),text=True,capture_output=True,timeout=timeout,check=False,
                         env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C','HOME':'/root','PYTHONDONTWRITEBYTECODE':'1'})
    except subprocess.TimeoutExpired:
        raise RuntimeError('Command timed out: '+Path(args[0]).name+' after '+str(timeout)+' seconds') from None
    if r.returncode:
        # Show one short, actionable subprocess error instead of a second
        # diagnostic banner. Full details remain in protected setup evidence.
        detail=next((re.sub(r'[\x00-\x1f\x7f-\x9f]',' ',re.sub(r'\x1b\[[0-9;]*[A-Za-z]','',line)).strip()[:220]
                     for line in r.stderr.splitlines() if line.strip()),'')
        operation=' '.join(map(str,args[:3]))
        raise RuntimeError('Command failed: '+operation+' (exit '+str(r.returncode)+')'+
                           (': '+detail if detail else ''))
    return r.stdout

def sc(*args):return cmd('/usr/bin/systemctl','--no-pager','--no-ask-password',*args,timeout=180)

def observe(unit):
    r=subprocess.run(['/usr/bin/systemctl','--no-pager','--no-ask-password','show','--property=Id,LoadState,ActiveState,UnitFileState,Job,MainPID',unit],capture_output=True,text=True,timeout=30,check=False,env={**os.environ,'LC_ALL':'C'})
    d=dict(l.split('=',1) for l in r.stdout.splitlines() if '=' in l)
    need(d.get('Id')==unit and d.get('Job') in ('','0'),'Unverified service: '+unit)
    if d.get('LoadState')=='not-found':
        need(d.get('ActiveState')=='inactive' and not d.get('UnitFileState'),'Unverified absent service: '+unit)
        return dict(load='not-found',active='inactive',enabled='absent',pid=0)
    need(r.returncode==0 and d.get('LoadState')=='loaded' and d.get('ActiveState') in ('active','inactive','failed') and d.get('UnitFileState') in ('enabled','disabled','static'),'Unsupported service state: '+unit)
    return dict(load='loaded',active=d['ActiveState'],enabled=d['UnitFileState'],pid=int(d.get('MainPID','0')))

def set_active(unit,want):
    s=observe(unit)
    if s['active']!=want:sc('start' if want=='active' else 'stop',unit)
    need(observe(unit)['active']==want,'Service action unverified: '+unit)

def set_enabled(unit,want):
    s=observe(unit)
    if s['enabled']!=want:
        need(s['enabled'] in ('enabled','disabled') and want in ('enabled','disabled'),'Unexpected enablement: '+unit)
        sc('enable' if want=='enabled' else 'disable',unit)
    need(observe(unit)['enabled']==want,'Enablement unverified: '+unit)

def stable(s):return {k:v for k,v in s.items() if k!='pid'}

def read_regular(p,*,owners=(0,),limit=4*1024*1024):
    s=p.lstat();need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and p.resolve()==p and s.st_uid in owners and s.st_size<=limit and not s.st_mode&0o002,'Unsafe file: '+p.name)
    return p.read_bytes()

def snapshot(p):
    if not exists(p):return None
    st=p.lstat();need(st.st_uid==0,'Unexpected owner: '+p.name)
    if stat.S_ISLNK(st.st_mode):return dict(link=os.readlink(p),uid=st.st_uid,gid=st.st_gid)
    need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and not st.st_mode&0o022 and not os.listxattr(p),'Unsafe system file: '+p.name)
    return dict(data=base64.b64encode(p.read_bytes()).decode(),mode=stat.S_IMODE(st.st_mode),uid=st.st_uid,gid=st.st_gid)

def record_file(data,mode=0o644,uid=0,gid=0):return dict(data=base64.b64encode(data).decode(),mode=mode,uid=uid,gid=gid)

def publish(m,p,rec):
    if snapshot(p)==rec:return
    if rec is None:
        p.unlink();m.fsync_directory(p.parent);return
    if 'link' in rec:
        tmp=p.parent/('.alltune2-link-'+secrets.token_hex(8));os.symlink(rec['link'],tmp)
        try:os.lchown(tmp,rec['uid'],rec['gid']);os.replace(tmp,p);m.fsync_directory(p.parent)
        finally:
            if exists(tmp):tmp.unlink()
    else:m.atomic_bytes(p,base64.b64decode(rec['data']),rec['mode'],rec['uid'],rec['gid'])
    need(snapshot(p)==rec,'System file verification failed: '+p.name)

def payload_check(root,m):
    for rel in m.RELEASE_PAYLOAD:
        p=root/rel;need(p.is_file() and not p.is_symlink() and p.resolve()==p,'Missing or unsafe release file: '+rel)
    for kind,arm,amd in [('bmtd','bmtd/bin/bmtd','bmtd/bin/bmtdamd'),('tgifd','tgif/bin/tgifd','tgif/bin/tgifdamd'),('m17d','m17d/bin/m17d-arm64','m17d/bin/m17amd64'),('ipsc3d','ipsc3/bin/ipsc3d-arm64','ipsc3/bin/ipsc3d-amd64')]+[(k,f'{k}/bin/{k}-arm64',f'{k}/bin/{k}-amd64') for k in KINDS]:
        for rel,machine in ((arm,183),(amd,62)):
            p=root/rel
            with p.open('rb') as f:h=f.read(64)
            need(len(h)==64 and h[:6]==b'\x7fELF\x02\x01' and struct.unpack_from('<HH',h,16)[0] in (2,3) and struct.unpack_from('<H',h,18)[0]==machine and os.access(p,os.X_OK),'Invalid architecture binary: '+rel)
    return True

def plan_endpoint(root,work,options,m):
    """Read existing ASL3 endpoint; setup never provisions or modifies ASL3."""
    # Reject even direct programmatic requests that do not use the shell entry.
    need(not getattr(options,'create_private',None),
         'ASL3 private node creation is prohibited; no ASL3 files may be modified')
    args=['/bin/bash','-c','source "$1"; shift; private_audio_plan "$@"','setup',
          (getattr(options,'update_source',None) or root)/'bin/alltune2-private-link.sh','plan',RPT,'--installer-plan',work/'rpt.candidate']
    values=m.flat_values((root/'config.ini').read_text()) if (root/'config.ini').exists() else {}
    need(isinstance(values,dict) or values==[], 'Invalid main configuration syntax')
    if values==[]:values={}
    for key,opt in [('MYNODE','--main'),('DVSWITCH_NODE','--private')]:
        value=str(values.get(key,''))
        if m.provisioning_placeholder(value):continue
        need(re.fullmatch(r'[1-9][0-9]{0,8}',value) is not None,
             'Invalid '+key+' in AllTune2 config.ini; use the existing ASL3 node number')
        args.extend([opt,value])
    # The helper emits bounded, fixed diagnostic text, never configuration
    # values. Do not replace that reason with a generic uniqueness failure.
    try:
        r=subprocess.run(list(map(str,args)),text=True,capture_output=True,timeout=60,check=False,
                         env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C','HOME':'/root','PYTHONDONTWRITEBYTECODE':'1'})
    except subprocess.TimeoutExpired:
        raise RuntimeError('ASL3 endpoint verification timed out; no ASL3 configuration changed.') from None
    if r.returncode:
        lines=r.stderr.splitlines()
        reason=lines[0][7:] if len(lines)==1 and re.fullmatch(r'ERROR: [A-Za-z0-9 .,;:_()\[\]/-]{1,220}',lines[0]) else 'Endpoint verifier failed; private diagnostic content suppressed'
        raise RuntimeError('ASL3 private audio endpoint: '+reason+'. AllTune2 does not modify ASL3 configuration or restart Asterisk.') from None
    try:ep=json.loads(r.stdout)
    except ValueError:raise RuntimeError('Invalid ASL3 endpoint verifier response') from None
    need(ep['action']=='reuse-existing',
         'Unrecognized ASL3 endpoint proposal rejected; no ASL3 files may be changed')
    need(not (work/'rpt.candidate').exists(),
         'ASL3 planner unexpectedly produced a configuration candidate; refusing setup')
    return ep

def ep_tuple(ep):return ep['main'],ep['private'],ep['backend_listen'],ep['asterisk_listen']

def check_plan(ep):
    for name,digest in ep['source_hashes'].items():
        p=Path(name);need(p.resolve()==p and p.is_file() and sha(p.read_bytes())==digest,'ASL configuration changed during setup')
    for pattern,expected in ep.get('include_patterns',{}).items():
        need(sorted(glob.glob(pattern))==expected,'ASL configuration include set changed during setup')

def links_idle(root,nodes):
    # A failed observation may mean an active link or an unavailable/invalid
    # Asterisk reply. Do not infer inactivity or expose shell implementation
    # details to the operator. Keep the same fail-closed radio safety gate.
    for node in nodes:
        try:
            cmd('/bin/bash','-c','source "$1"; private_node_idle_verified "$2" "$3"','setup',root/'bin/alltune2-private-link.sh',AST,node)
        except (RuntimeError, subprocess.TimeoutExpired):
            raise RuntimeError('AllTune2 cannot confirm that node '+str(node)+' is idle. Disconnect its active links, including the private audio link, and try again.') from None

def no_detached_worker(root):
    deadline=time.monotonic()+15
    while True:
        found=False
        for p in Path('/proc').iterdir():
            if not p.name.isdecimal() or int(p.name)==os.getpid():continue
            try:args=(p/'cmdline').read_bytes().split(b'\0')
            except (FileNotFoundError,ProcessLookupError):continue
            except PermissionError:continue
            if os.fsencode(root/'bin/alltune2-status-cache-refresh.php') in args:found=True;break
        if not found:return
        need(time.monotonic()<deadline,'Detached status worker has not drained');time.sleep(.2)

# Older BMTD releases wrote the active observation in the application run
# directory. Current releases use /run for the authoritative state. A complete
# orphaned legacy trio can be retained in the protected original tree, not
# carried into a new installation. Never infer inactivity from file age alone.
LEGACY_BMTD=('alltune2-bmtd.state','alltune2-bmtd.pid','alltune2-bmtd-live.ini')


def legacy_bmtd_records(root,m,*,proc_root=Path('/proc')):
    directory=root/'run'
    if not exists(directory):return {}
    m.upgrade_runtime_dir(directory)
    paths={name:directory/name for name in LEGACY_BMTD}
    if not any(exists(p) for p in paths.values()):return {}
    # The PID and live INI are still used by current releases. Require the
    # obsolete *local* state and the complete matching three-file record.
    need(all(exists(p) for p in paths.values()),'Incomplete BMTD runtime record; recovery requires review')
    records={};data={}
    for name,p in paths.items():
        st=m.protected_file(p)
        need(0<st.st_size<=(65536 if name.endswith('.ini') else 2048),'Invalid legacy BMTD record: '+name)
        raw=m.upgrade_runtime_bytes(p,limit=65536 if name.endswith('.ini') else 2048);need(os.path.samestat(st,p.lstat()) and len(raw)==st.st_size,'Legacy BMTD record changed')
        records[name]={'sha256':sha(raw),'mode':stat.S_IMODE(st.st_mode),'uid':st.st_uid,'gid':st.st_gid,'mtime_ns':st.st_mtime_ns}
        data[name]=raw
    match=re.fullmatch(rb'active=true\ntarget=[0-9]{1,7}#?\npid=([1-9][0-9]{0,9})\n?',data[LEGACY_BMTD[0]])
    need(match is not None,'Unrecognized legacy BMTD state; recovery requires review')
    pid=match[1].decode('ascii');need(data[LEGACY_BMTD[1]].strip()==match[1],'Legacy BMTD PID records disagree')
    # Even an unrelated live PID is ambiguous. Do not signal or remove it.
    need(not exists(proc_root/pid),'Recorded BMTD PID still exists; recovery requires review')
    return records


# v1.81.4 can leave a *local* read-only observation after a native
# TGIF/IPSC3 process exits unexpectedly. The authoritative recovery markers
# are under /run, not in the application directory. These exact observations
# and PID hints are not audio-recovery authority. Once the existing radio,
# private link and socket checks prove idle, retain them in the protected
# original and omit them from the upgraded tree; never unlink a global marker.
DMR_OBSERVATION_RE=re.compile(
    rb'format=alltune2-observation-v1\nactive=true\ntarget=[0-9]{1,8}#?\npid=([1-9][0-9]{0,9})\n'
)


def verified_legacy_runtime_records(root,m):
    records=legacy_bmtd_records(root,m)
    directory=root/'run'
    if not exists(directory):return records
    m.upgrade_runtime_dir(directory)
    for backend in ('tgifd','ipsc3d'):
        state=directory/('alltune2-'+backend+'.state')
        pid=directory/('alltune2-'+backend+'.pid')
        marker_pid=None
        for path in (state,pid):
            if not exists(path):continue
            st=m.protected_file(path)
            limit=128 if path==state else 16
            need(0<st.st_size<=limit,'Invalid obsolete native marker: '+path.name)
            raw=m.upgrade_runtime_bytes(path,limit=limit)
            need(os.path.samestat(st,path.lstat()) and st.st_size==len(raw),
                 'Obsolete native marker changed: '+path.name)
            if path==state:
                match=DMR_OBSERVATION_RE.fullmatch(raw)
                need(match is not None and stat.S_IMODE(st.st_mode)==0o644,
                     'Unrecognized obsolete native observation; review required: '+path.name)
                marker_pid=match[1]
            else:
                need(re.fullmatch(rb'[1-9][0-9]{0,9}\n?',raw) is not None,
                     'Invalid obsolete native PID hint: '+path.name)
                if marker_pid is not None:
                    need(raw.strip()==marker_pid,
                         'Obsolete native state and PID disagree: '+backend)
            records[path.name]={'sha256':sha(raw),'mode':stat.S_IMODE(st.st_mode),
                                'uid':st.st_uid,'gid':st.st_gid,'mtime_ns':st.st_mtime_ns}
    return records


# An installer is not a runtime-state inspector. Once the actual native processes,
# private links and UDP port ownership are independently verified idle, known
# *local* runtime artifacts from ANY backend may be retained in the protected
# previous tree and left out of the replacement. Do not parse their old payload
# as live authority, act on PIDs contained in them, or delete the originals.
# This also recovers from incomplete records after power loss or forced exit.
LOCAL_STALE_FILES=frozenset((
    *('alltune2-'+name+suffix for name in ('bmtd','tgifd','ipsc3d')
      for suffix in ('.state','.pid')),
    'alltune2-bmtd-live.ini','alltune2-m17d.state',
    'alltune2-legacy-route.json',
    *(entry for name in KINDS for entry in
      ('alltune2-'+name+'.state',name+'-recovery.json',
       name+'-effective.ini',name+'-audio.ini',name+'-preflight.ini')),
    *(name+suffix for name in ('alltune2-hblink-audio','alltune2-tgif-hblink')
      for suffix in ('.state','.pid')),
))


def verified_orphan_local_records(root,m):
    directory=root/'run'
    if not exists(directory):return {}
    m.upgrade_runtime_dir(directory)
    records={}
    for name in sorted(LOCAL_STALE_FILES):
        path=directory/name
        if not exists(path):continue
        limit=65536 if name.endswith(('.ini','.json')) else 2048
        web_owned=name=='alltune2-legacy-route.json'
        before=m.upgrade_runtime_file(path,web_owned=web_owned,limit=limit)
        data=m.upgrade_runtime_bytes(path,web_owned=web_owned,limit=limit)
        need(os.path.samestat(before,path.lstat()) and before.st_size==len(data),
             'Runtime state changed during verification: '+name)
        records[name]={'sha256':sha(data),'mode':stat.S_IMODE(before.st_mode),
                       'uid':before.st_uid,'gid':before.st_gid,'mtime_ns':before.st_mtime_ns}
    return records


# Ordinary /run state can also remain after a crashed backend. These records
# are distinct from the M17 cross-network/audio-recovery authority; never
# retire the M17 recovery token or a customized /run file automatically.
GLOBAL_STALE_FILES=frozenset((
    *('alltune2-'+name+suffix for name in ('bmtd','tgifd','ipsc3d')
      for suffix in ('.state','.pid')),
    'alltune2-bmtd-live.ini',
    *(entry for name in KINDS for entry in
      ('alltune2-'+name+'.state',name+'-recovery.json',
       name+'-effective.ini',name+'-audio.ini',name+'-preflight.ini')),
    'alltune2-bm-receive.state','alltune2-bm-receive.pid',
))


def verified_global_orphans(runtime,m):
    m.protected_dir(runtime)
    result={}
    for name in sorted(GLOBAL_STALE_FILES):
        p=runtime/name
        if not exists(p):continue
        limit=65536 if name.endswith(('.ini','.json')) else 2048
        st=m.upgrade_runtime_file(p,limit=limit)
        data=m.upgrade_runtime_bytes(p,limit=limit)
        need(os.path.samestat(st,p.lstat()) and st.st_size==len(data),
             'Global runtime state changed: '+name)
        result[name]={'sha256':sha(data),'mode':stat.S_IMODE(st.st_mode),
                      'uid':st.st_uid,'gid':st.st_gid,'mtime_ns':st.st_mtime_ns}
    return result


def archive_global_orphans(b,m,records,*,runtime=Path('/run')):
    if not records:return
    need(verified_global_orphans(runtime,m)==records,
         'Global radio state changed; recovery withheld')
    dst=b/'retired-global-state'
    dst.mkdir(mode=0o700)
    m.protected_dir(dst)
    for name,original in sorted(records.items()):
        p=runtime/name
        raw=m.upgrade_runtime_bytes(p,limit=65536 if name.endswith(('.ini','.json')) else 2048)
        meta=p.lstat()
        current={'sha256':sha(raw),'mode':stat.S_IMODE(meta.st_mode),
                 'uid':meta.st_uid,'gid':meta.st_gid,'mtime_ns':meta.st_mtime_ns}
        need(current==original,'Global recovery state changed: '+name)
        m.atomic_bytes(dst/name,raw,0o600,0,0)
        need(sha((dst/name).read_bytes())==original['sha256'],
             'Protected global recovery copy failed: '+name)
        need(os.path.samestat(meta,p.lstat()),'Global runtime file replaced: '+name)
        p.unlink()
        m.fsync_directory(runtime)


def legacy_marker_paths(root,records):
    return tuple(root/'run'/name for name in records)


def discard_staged_legacy_bmtd(stage,m,records):
    if not records:return
    need(verified_orphan_local_records(stage,m)==records,'Staged legacy BMTD record differs from verified original')
    for p in legacy_marker_paths(stage,records):p.unlink()
    m.fsync_directory(stage/'run')


def radio_preflight(root,ep,m,legacy=None,*,creating=False,allow_legacy_records=False):
    links_idle(root,ep['local_nodes']);m.radio_native_absent(roots=(root,))
    roots=(root,) if (root/'run').exists() else ()
    records=verified_orphan_local_records(root,m) if allow_legacy_records and not creating else {}
    global_stale=verified_global_orphans(Path('/run'),m) if allow_legacy_records else {}
    legacy_processes_clear(root,stale=records,global_stale=global_stale)
    m.radio_markers_clear(roots,Path('/run'),legacy_local=legacy_marker_paths(root,records),
                          upgrade_runtime=allow_legacy_records,
                          stale_global=tuple(Path('/run')/name for name in global_stale))
    out=m.radio_command(subprocess.run,['/usr/bin/ss','-H','-u','-a','-n','-p']).stdout
    main,private,listen,peer=ep_tuple(ep)
    if creating:
        for line in out.splitlines():
            f=line.split(maxsplit=5);need(len(f)>=5,'Unverified UDP inventory')
            need(f[3].rpartition(':')[2] not in (str(listen),str(peer)),'Proposed private audio port already in use')
    elif legacy is not None:
        # Verify the exact Analog Bridge main process owns the backend port;
        # the same Asterisk peer ownership verification is still mandatory.
        selected=[];remaining=[]
        for line in out.splitlines():
            f=line.split(maxsplit=5);need(len(f)>=5,'Unverified UDP inventory')
            if f[3].rpartition(':')[2]==str(listen):selected.append(f)
            else:remaining.append(line)
        need(len(selected)==1 and selected[0][0]=='UNCONN' and len(selected[0])==6,'Legacy audio socket ambiguous')
        match=re.fullmatch(r'users:\(\("[^"\n]+",pid=([1-9][0-9]*),fd=([0-9]+)\)\)',selected[0][5].strip())
        need(match is not None and int(match[1])==legacy['pid'] and legacy['pid']>0,'Legacy audio owner does not match service')
        need(Path(os.readlink('/proc/'+match[1]+'/exe')).name=='Analog_Bridge','Unexpected legacy audio executable')
        m.radio_udp_ownership('\n'.join(remaining),listen,peer,AST)
    else:m.radio_udp_ownership(out,listen,peer,AST)
    return records

def legacy_processes_clear(root,*,proc=Path('/proc'),runtime=Path('/run'),stale=None,global_stale=None):
    # HBLink/STFU-era sessions are outside the modern native process inventory.
    # Do not stop them blindly or infer inactivity from old marker timestamps.
    for directory,names in ((root/'run',('alltune2-hblink-audio','alltune2-tgif-hblink')),
                            (runtime,('alltune2-bm-receive',))):
        for name in names:
            for suffix in ('.state','.pid'):
                p=directory/(name+suffix)
                need(not exists(p) or
                     (directory==root/'run' and p.name in (stale or {})) or
                     (directory==runtime and p.name in (global_stale or {})),
                     'Unresolved legacy radio session; disconnect using the previous application before setup.')
    legacy_dirs=(root/'tgif-hblink',root/'stfu')
    helper=root/'alltune2-bm-receive.sh'
    def legacy_path(value):
        path=Path(os.fsdecode(value).removesuffix(' (deleted)'))
        return path==helper or any(path==d or d in path.parents for d in legacy_dirs)
    for entry in proc.iterdir():
        if not entry.name.isdecimal() or int(entry.name)==os.getpid():continue
        try:
            exe=os.readlink(entry/'exe');cwd=os.readlink(entry/'cwd');argv=(entry/'cmdline').read_bytes().split(b'\0')
        except (FileNotFoundError,ProcessLookupError):continue
        except PermissionError:
            try:need(entry.stat().st_uid!=0,'Legacy process inventory unavailable')
            except (FileNotFoundError,ProcessLookupError):pass
            continue
        need(not legacy_path(exe) and not legacy_path(cwd) and not any(legacy_path(arg) for arg in argv if arg.startswith(b'/')),
             'Legacy AllTune2 HBLink/STFU process is active; disconnect before setup.')


def verify_legacy_stop_scope(unit):
    # Stopping an identified socket owner is not permission to stop its
    # dependents. Reject systemd relationships that can propagate the stop.
    # Retain the old four-unit inventory only for existing rollback journals.
    properties=('RequiredBy','RequisiteOf','BoundBy','ConsistsOf',
                'PropagatesStopTo','PartOf','StopWhenUnneeded')
    raw=sc('show','--property='+','.join(properties),unit)
    rows=[line.split('=',1) for line in raw.splitlines() if '=' in line]
    props=dict(rows)
    need(len(rows)==len(properties) and set(props)==set(properties) and
         props['StopWhenUnneeded'] in ('yes','no'),
         'Cannot verify legacy audio service dependencies; no services changed')
    # PartOf is included conservatively, so later rollback/start also cannot
    # be mistaken for an isolated operation on a customized service group.
    related=sorted({name for key in properties if key!='StopWhenUnneeded'
                    for name in props[key].split()})
    need(not related,'Legacy audio service has linked systemd units ('+
         ', '.join(related)+'); no services changed. Free the existing private audio endpoint safely before retrying.')


def select_legacy_handoff(root,ep,m,options,states,report):
    """Native setups do not depend on DVSwitch's installed/service state.
    Migrate an occupied, verified legacy audio endpoint automatically.
    All radio checks are repeated before changing any services.
    """
    creating=ep['action']=='propose-new'
    try:
        stale=radio_preflight(root,ep,m,creating=creating,allow_legacy_records=True) or {}
    except RuntimeError as error:
        if creating or str(error)!='Native audio port is occupied':raise
    else:
        if options.retire_legacy:report('No legacy audio handoff needed; existing bridge services left unchanged.')
        return False,None,stale
    # A matching legacy endpoint is migrated by the existing protected
    # transaction. An occupied socket alone does not establish ownership.
    need(len(ep['local_nodes'])==2,
         'AllTune2 audio port '+str(ep['backend_listen'])+' is in use; automatic legacy migration requires exactly two local nodes.')
    legacy=observe(LEGACY_AUDIO)
    need(legacy['load']=='loaded' and legacy['active']=='active' and
         legacy['enabled'] in ('enabled','disabled'),
         'AllTune2 audio port '+str(ep['backend_listen'])+' is occupied by an unverified process or service; no services changed.')
    stale=radio_preflight(root,ep,m,legacy,allow_legacy_records=True) or {}
    verify_legacy_stop_scope(LEGACY_AUDIO)
    states[LEGACY_AUDIO]=legacy
    report('Verified existing DVSwitch audio endpoint selected for migration; only its verified socket owner is eligible for retirement.')
    return True,legacy,stale


def validate_configs(root,staged,ep,m):
    inputs,main=m.staged_config_inputs(root,staged)
    m.preflight_new_configs(root,[],inputs,main,allow_unconfigured=True)
    arch={'aarch64':'arm64','x86_64':'amd64'}.get(os.uname().machine);need(arch,'Unsupported CPU architecture')
    for kind,rel in m.BACKENDS.items():
        p=staged/rel;c=m.parse(p.read_text())
        def val(sec,key):return c.get(sec,key,fallback='').strip().strip('"\'')
        need(val('native_audio','usrp_host')=='127.0.0.1' and (val('native_audio','usrp_listen_port'),val('native_audio','usrp_send_port'))==tuple(map(str,ep_tuple(ep)[2:])),'Private audio mismatch: '+kind)
        if kind in OLD:
            need((val('private_node','mynode'),val('private_node','private_node'))==ep_tuple(ep)[:2],'Private node mismatch: '+kind)
            cmd('/usr/bin/python3','-I','-B',root/'bin/alltune2-native-config-check.py',kind,p)
        else:
            # Controller-generated targets are not permanent configuration.
            # Only an isolated parser input uses documentation addresses.
            sec={'p25d':'p25','nxdnd':'nxdn','ysfd':'ysf','dstard':'dstar'}[kind]
            if m.provisioning_placeholder(val('identity','callsign')):c['identity']['callsign']='N0CALL'
            if kind in ('p25d','nxdnd') and m.provisioning_placeholder(val('identity','source_id')):c['identity']['source_id']='1'
            c[sec]['host']='192.0.2.10'
            if kind in ('p25d','nxdnd'):c[sec].update(mode='reflector',talkgroup='12',port='41000' if kind=='p25d' else '65000')
            elif kind=='ysfd':
                # Validate the effective FCS configuration before stripping
                # its fields for ordinary YSF. The actual daemon parser is
                # used with a documentation-only address; no network I/O.
                # A genuinely undiscovered subscriber ID is allowed only in
                # a test input, as for the other optional native networks.
                # Never write this synthetic identity to the staged/live INI.
                radio_id=c.get('fcs','radio_id',fallback='')
                if m.ysfd_initial_missing('fcs','radio_id',radio_id):c['fcs']['radio_id']='1'
                for key,maximum in (('radio_id',9999999),('rx_frequency',999999999),('tx_frequency',999999999)):
                    value=c.get('fcs',key,fallback='').lstrip('0')
                    need(re.fullmatch(r'[0-9]{1,9}',value) is not None and 1<=int(value)<=maximum,
                         'Invalid YSFD fcs.'+key+'; review ysfd/config/ysfd.ini (frequencies in Hz; registered DMR subscriber ID)')
                need(re.fullmatch(r'[A-R]{2}[0-9]{2}[A-X]{2}',c.get('fcs','locator',fallback='')) is not None,
                     'Invalid YSFD fcs.locator; use an uppercase six-character Maidenhead grid in ysfd/config/ysfd.ini')
                # The existing FCS wire format accepts at most six callsign
                # characters; YSF accepts longer callsigns (e.g. suffixes).
                # Validate metadata with a test-only callsign in that case,
                # then validate ordinary YSF with the actual callsign. Keep
                # such installations usable and report the FCS limitation.
                ysf_call=c['identity']['callsign']
                if len(ysf_call)>6:c['identity']['callsign']='N0CALL'
                c[sec].update(protocol='fcs',target='FCS00334',port='62500')
                with tempfile.NamedTemporaryFile(mode='w',dir=staged.parent,prefix='validate-',suffix='.ini') as f:
                    c.write(f);f.flush();cmd(root/kind/'bin'/f'{kind}-{arch}','--validate-config',f.name)
                c['identity']['callsign']=ysf_call
                c[sec].update(protocol='ysf',target='12345',port='42000');c.remove_section('fcs')
            else:c[sec].update(protocol='dplus',target='REF030 E',port='20001')
            with tempfile.NamedTemporaryFile(mode='w',dir=staged.parent,prefix='validate-',suffix='.ini') as f:
                c.write(f);f.flush();cmd(root/kind/'bin'/f'{kind}-{arch}','--check-config' if kind=='dstard' else '--validate-config',f.name)
    return inputs,main

def mkdir(p,mode,uid=0,gid=0):
    need(p.resolve()==p,'Unsafe directory: '+p.name);p.mkdir(parents=True,exist_ok=True);need(p.is_dir() and not p.is_symlink(),'Unsafe directory: '+p.name);os.chown(p,uid,gid);os.chmod(p,mode)

# Private local files may contain only comments. XLX explicit entries use
# NAME PROTOCOL HOST, not the DPlus downloadable-list format. Preserve those
# files as private overrides, rather than treating them as remote feeds.
PRIVATE_HOST_MOVES = {
    'nxdnd/config/NXDNHostsLocal.txt',
    'dstard/config/XLX_DStar_Hosts.txt',
    'ysfd/config/FCSRooms.txt',
}

def migrate_private_host_paths(stage,m,host,gid):
    for rel in sorted(PRIVATE_HOST_MOVES):
        src=stage/rel;dst=stage/rel.replace('/config/','/hostfiles/')
        if not exists(src):continue
        m.protected_dir(src.parent);m.protected_dir(dst.parent)
        before=m.protected_file(src);old=src.read_bytes()
        need(len(old)<=host.LIMIT,'Legacy host file too large: '+src.name)
        previous=m.protected_file(dst) if exists(dst) else None
        new=dst.read_bytes() if previous is not None else None
        need(new is None or len(new)<=host.LIMIT,'Managed host file too large: '+src.name)
        # Retain source bytes if no managed copy exists. If both exist, preserve
        # precisely the old resolver priority: managed numeric overrides last;
        # XLX rows from both directories; managed FCS room groups win by code.
        def text(raw):
            try: value=raw.decode('utf-8-sig')
            except UnicodeDecodeError:raise RuntimeError('Invalid host encoding: '+src.name) from None
            need(not any(ord(c)<32 and c not in '\r\n\t' for c in value),'Invalid host control character: '+src.name)
            return value
        a=text(old);b=text(new) if new is not None else None
        if new is None: merged=old
        elif old==new:merged=new
        elif src.name=='FCSRooms.txt':
            # The resolver accepts only these room-code rows. Preserve all
            # effective legacy-only room aliases, not superseded aliases.
            def code(line):
                fields=[x.strip() for x in line.split(';')]
                return fields[0].upper() if len(fields)>=2 and re.fullmatch(r'FCS[0-9]{5}',fields[0],re.I) else None
            keys={code(line) for line in b.splitlines()}-{None}
            extra=[line for line in a.splitlines() if code(line) not in keys and code(line) is not None]
            merged=(b.rstrip('\r\n')+'\n'+'\n'.join(extra)+'\n').encode('utf-8') if extra else new
            host.parse(merged,'fcs')
        else:
            merged=(a.rstrip('\r\n')+'\n'+b).encode('utf-8')
        need(len(merged)<=host.LIMIT,'Merged host file too large: '+src.name)
        if src.name=='FCSRooms.txt' and new is None:
            # An unusable legacy-only list is retained in the original backup;
            # the staged installer must not activate it as valid host data.
            host.parse(merged,'fcs')
        if new!=merged:
            m.atomic_bytes(dst,merged,0o640,0,gid)
            stamp=max(before.st_mtime_ns,previous.st_mtime_ns if previous else 0)
            os.utime(dst,ns=(stamp,stamp))
        need(dst.read_bytes()==merged,'Host migration verification failed: '+src.name)
        src.unlink();m.fsync_directory(src.parent)

def valid_hostfile_snapshot(stage,host):
    """Record known-good managed lists before attempting any refresh."""
    out={}
    for name,(_,kind) in sorted(host.FEEDS.items()):
        directory=host.trusted_dir(stage/host.BACKENDS[kind]/'hostfiles')
        data=host.read_existing(directory/name)
        if data is None:continue
        try:host.parse(data,kind)
        except host.Invalid:continue
        out[name]=sha(data)
    return out


def verify_hostfile_readiness(stage,host,result,prior):
    """Verify refresh integrity, not external network availability.

    Setup provisions the application, including networks the user has not
    configured. An absent optional list must not deadlock an otherwise usable
    update. Never accept the loss of a previously valid list, an unverified
    commit, or an inconsistent refresh report. The runtime resolver already
    reports missing destinations without disturbing the active radio route.
    """
    missing=[]
    need(set(result)==set(host.FEEDS),'Incomplete host-list refresh report')
    for name,(_,kind) in sorted(host.FEEDS.items()):
        record=result[name]
        need(isinstance(record,dict),'Invalid host-list refresh report: '+name)
        status=record.get('status')
        directory=host.trusted_dir(stage/host.BACKENDS[kind]/'hostfiles')
        data=host.read_existing(directory/name)
        valid=False
        if data is not None:
            try:host.parse(data,kind);valid=True
            except host.Invalid:pass
        need(status in ('fresh','unchanged','updated','retained','unavailable'),
             'Unverified host-list commit: '+name)
        if status=='unavailable':
            need(name not in prior and not valid,
                 'Previously usable or unexpectedly present host list not verified: '+name)
            missing.append(name)
            continue
        need(valid,'Host-list refresh did not leave a valid file: '+name)
        if 'sha256' in record:
            need(sha(data)==record['sha256'],'Host list changed after refresh: '+name)
        if status in ('fresh','unchanged','retained') and name in prior:
            need(sha(data)==prior[name],'Unchanged or retained host list differs from its original: '+name)
    return missing


def prepare_tree(root,stage,configs,m,host,mirror,stale=None,*,pre_copied=False):
    # cp -a preserves Git, user data, original modes, ACLs, xattrs and symlinks
    # without following them. The original tree is retained by atomic rename.
    for rel in ('data','logs','run','run/status-cache'):
        p=root/rel
        if exists(p):need(p.is_dir() and p.resolve()==p,'Unsafe runtime directory: '+rel)
    if exists(root/'run'):m.upgrade_runtime_dir(root/'run')
    if not pre_copied:cmd('/bin/cp','-a','--reflink=auto','--',root,stage,timeout=240)
    m.protected_dir(stage);os.chmod(stage,0o755)
    discard_staged_legacy_bmtd(stage,m,stale or {})
    uid=pwd.getpwnam('www-data').pw_uid;gid=grp.getgrnam('www-data').gr_gid
    # The old checkout can retain an obsolete untracked service template.
    # Remove it only in the protected staged copy, never the live tree.
    obsolete=stage/'install/systemd/alltune2-reflector@.service'
    if exists(obsolete):
        rec=verified_legacy_unit_template(obsolete)
        need(rec is not None,'Unverified staged reflector unit template')
        obsolete.unlink();m.fsync_directory(obsolete.parent)
    for rel in m.RELEASE_PAYLOAD:
        p=stage/rel
        if rel in ('data/favorites.example.txt','logs/.gitkeep'):
            need(p.is_file() and not p.is_symlink(),'Unsafe inert release file');continue
        m.protected_file(p)
        for parent in p.parents:
            if parent==stage:break
            m.protected_dir(parent);os.chmod(parent,0o755)
        # Only known code/template paths; do not recursively chmod custom data.
        mode=0o755 if p.suffix=='.sh' or '/bin/' in '/'+rel and p.suffix not in ('.php',) or p.name=='setup_alltune2.sh' else 0o644
        # Keep the Git executable bit of the status-cache CLI helper.
        # It is invoked through PHP, but the release tracks it as executable.
        if rel=='bin/alltune2-status-cache-refresh.php':mode=0o755
        if rel=='tools/alltune2_set_admin_password.php':mode=0o750
        os.chown(p,0,0);os.chmod(p,mode)
    for rel in ('config.ini',*m.BACKENDS.values()):
        p=stage/rel;data=(configs/rel).read_bytes()
        if exists(p):m.protected_file(p)
        m.atomic_bytes(p,data,0o640,0,gid)
    # Keep existing favorites, logs and other data intact. New writable paths
    # are confined to their existing documented directory contract.
    mkdir(stage/'data',0o775,uid,gid);fav=stage/'data/favorites.txt'
    if not exists(fav):m.atomic_bytes(fav,(stage/'data/favorites.example.txt').read_bytes(),0o664,uid,gid)
    else:read_regular(fav,owners=(0,uid));os.chown(fav,uid,gid);os.chmod(fav,0o664)
    mkdir(stage/'logs',0o755);mkdir(stage/'run',0o755);mkdir(stage/'run/status-cache',0o775,uid,gid)
    for p in (stage/'logs').iterdir():
        need(p.is_file() and not p.is_symlink() and p.stat().st_nlink==1,'Unsafe log file')
        if p.name!='.gitkeep':os.chown(p,0,gid);os.chmod(p,0o640)
    for p in (stage/'run').iterdir():
        if p.name=='status-cache':continue
        if p.name in ('alltune2-native-lifecycle.lock','alltune2-lifecycle.generation','alltune2-legacy-route.json'):
            # The live legacy directory and its original inodes remain intact.
            # Only the private copy, after verified ingress/radio quiescence,
            # is normalized. Never chown through a symlink or hardlink.
            m.upgrade_runtime_file(p,web_owned=True,limit=0 if p.name=='alltune2-native-lifecycle.lock' else 2048)
            if p.name=='alltune2-legacy-route.json':
                raw=m.upgrade_runtime_bytes(p,web_owned=True)
                r=json.loads(raw)
                need(isinstance(r,dict) and set(r)=={'phase','mode','target','grace_until'} and r['phase']=='idle' and r['mode']==r['target']=='' and type(r['grace_until']) in (int,float) and r['grace_until']==0,'Unresolved pre-upgrade route record')
                m.atomic_bytes(p,raw,0o640,0,gid)
        else:m.protected_file(p)
    lock=stage/'run/alltune2-native-lifecycle.lock'
    if not exists(lock):m.atomic_bytes(lock,b'',0o644,0,gid)
    else:os.chown(lock,0,gid);os.chmod(lock,0o644)
    m.atomic_bytes(stage/'run/alltune2-lifecycle.generation',(secrets.token_hex(16)+'\n').encode(),0o660,0,gid)
    for p in (stage/'run/status-cache').iterdir():
        need(p.is_file() and not p.is_symlink() and p.stat().st_nlink==1,'Unsafe status-cache file')
        if p.suffix=='.json':p.unlink()
    for name in ('refresh.launch','refresh.lock'):m.atomic_bytes(stage/'run/status-cache'/name,b'',0o664,uid,gid)
    # Migrate verified old files into the managed directories without deleting
    # customized or conflicting copies. The protected original retains all bytes.
    host.prepare_cache(stage)
    for rel in sorted(m.LEGACY_RELEASE_HOSTS-PRIVATE_HOST_MOVES):
        src=stage/rel;dst=stage/rel.replace('/config/','/hostfiles/')
        if not exists(src):continue
        m.protected_file(src);data=src.read_bytes()
        kind=host.FEEDS.get(src.name, (None, {'P25HostsLocal.txt':'p25','NXDNHostsLocal.txt':'nxdn','XLX_DStar_Hosts.txt':'dplus'}.get(src.name)))[1]
        try:host.parse(data,kind)
        except host.Invalid:continue
        if not exists(dst):m.atomic_bytes(dst,data,0o640,0,gid);os.utime(dst,ns=(src.stat().st_atime_ns,src.stat().st_mtime_ns))
        if not dst.is_symlink() and dst.is_file() and dst.read_bytes()==data:src.unlink()
    prior_hosts=valid_hostfile_snapshot(stage,host)
    result=host.refresh_application(stage,mirror=mirror)
    verify_hostfile_readiness(stage,host,result,prior_hosts)
    migrate_private_host_paths(stage,m,host,gid)
    for rel in sorted(m.RELEASE_HOSTS):
        p=stage/rel
        if exists(p):
            m.protected_file(p);os.chown(p,0,gid);os.chmod(p,0o640)
    return result

def dstard_logrotate_policy(app=APP):
    """Use the exact accepted v1.81.4 D-Star log policy, not an unshipped prototype.

    Neither installed D-Star native executable has been rebuilt to write a new
    event-journal format. Preserve the previous stock copytruncate policy for
    both existing log names rather than changing log behavior during an update.
    """
    logs=str(app/'logs/dstard.log')
    events=str(app/'logs/dstard-events.log')
    return (logs+' '+events+' {\n    daily\n    rotate 1\n    missingok\n    notifempty\n    nocompress\n    copytruncate\n    su root root\n}\n').encode()


def dstard_prior_logrotate_policies(app=APP):
    """Accept known old stdout-only and private-prototype policies unchanged.

    A verified existing rule is left untouched: an upgrade must not change a
    working installation's log policy just for an unshipped D-Star writer.
    """
    logs=str(app/'logs/dstard.log')
    events=str(app/'logs/dstard-events.log')
    common=' {\n    daily\n    rotate 1\n    missingok\n    notifempty\n    nocompress\n    copytruncate\n    su root root\n}\n'
    trial=(logs+common+events+' {\n    daily\n    rotate 1\n    missingok\n    notifempty\n    nocompress\n    create 0644 root root\n    su root root\n}\n')
    return ((logs+common).encode(),trial.encode())


def system_changes(root,m,host_schedule,retire,*,system_root=Path('/')):
    out={}
    def system(path):return system_root / str(path).lstrip('/')
    def put(path,data,mode=0o644):out[path if isinstance(path,Path) else system(path)]=record_file(data,mode)
    # Retire only the identified historic AllTune2 service template. On a
    # genuine fresh install there is nothing to install or remove.
    unit=system(LEGACY_REFLECTOR_UNIT)
    if exists(unit):
        verified_legacy_unit_template(unit)
        out[unit]=None
    put('/etc/apache2/conf-available/alltune2-security.conf',(root/'install/apache/alltune2-security.conf').read_bytes())
    out[system('/etc/apache2/conf-enabled/alltune2-security.conf')]=dict(link='../conf-available/alltune2-security.conf',uid=0,gid=0)
    polling=system('/etc/apache2/conf-available/alltune2-polling.conf')
    if not exists(polling):put(polling,b'# AllTune2 polling marker\nSetEnvIf Request_URI "^/alltune2/(api/status\\.php|public/alltune2_ribbon_bar\\.php)$" dontlog_app_polling=1\n')
    link=system('/etc/apache2/conf-enabled/alltune2-polling.conf')
    if not exists(link):out[link]=dict(link='../conf-available/alltune2-polling.conf',uid=0,gid=0)
    # Shared Apache virtual-host definitions are not AllTune2-owned. Never
    # rewrite any sites-available/ or sites-enabled/ config during fresh
    # installation, historical upgrade, uninstall, or rollback. The scoped
    # AllTune2 polling marker can remain configured without editing a site;
    # this may retain harmless access-log entries, but protects Cockpit and
    # unrelated Apache applications from implicit log-policy rewrites.
    rules={'asterisk':'/usr/sbin/asterisk','bmtd':str(APP/'bmtd/alltune2-bmtd-helper.sh')+' *','tgifd':str(APP/'tgif/alltune2-tgifd-helper.sh')+' *','m17d':str(APP/'m17d/alltune2-m17d-helper.sh')+' *','ipsc3d':str(APP/'ipsc3/alltune2-ipsc3d-helper.sh')+' *'}
    for name,rule in rules.items():
        p=system('/etc/sudoers.d/alltune2-'+name);data=('www-data ALL=(root) NOPASSWD: '+rule+'\n').encode()
        if exists(p):
            lines=[l.strip() for l in read_regular(p).splitlines() if l.strip() and not l.lstrip().startswith(b'#')]
            if name=='asterisk' and lines==[b'www-data ALL=(ALL) NOPASSWD: /usr/sbin/asterisk']:
                put(p,data,0o440)  # exact old public grant; narrow to root
            else:need(lines==[data.strip()],'Customized sudoers rule requires review: '+p.name)
        else:put(p,data,0o440)
    # This stock legacy grant used to let the Dashboard restart all of ASL3.
    # It is no longer part of AllTune2. Retire only the exact owned grant;
    # customized privileges require manual review, never silent deletion.
    restart_grant=system('/etc/sudoers.d/alltune2-asterisk-service')
    if exists(restart_grant):
        lines=[line.strip() for line in read_regular(restart_grant).splitlines()
               if line.strip() and not line.lstrip().startswith(b'#')]
        need(lines==[b'www-data ALL=(root) NOPASSWD: /usr/bin/systemctl restart asterisk.service'],
             'Customized Asterisk restart privilege requires review; no system file changed')
        out[restart_grant]=None
    put('/etc/sudoers.d/alltune2-native-reflectors',(root/'install/sudoers/alltune2-native-reflectors').read_bytes(),0o440)
    for name,helper in (('bm-receive','alltune2-bm-receive.sh'),('hblink','tgif-hblink/alltune2-hblink-audio-helper.sh')):
        p=system('/etc/sudoers.d/alltune2-'+name)
        if exists(p):
            lines=[l.strip() for l in read_regular(p).splitlines() if l.strip() and not l.lstrip().startswith(b'#')]
            need(lines==[('www-data ALL=(root) NOPASSWD: '+str(APP/helper)).encode()],
                 'Customized obsolete AllTune2 grant requires review: '+p.name)
            out[p]=None

    if retire:
        for name,rule in [('mmdvm-bridge','/usr/bin/systemctl start mmdvm_bridge.service'),('ysfgateway','/usr/bin/systemctl start ysfgateway.service, /usr/bin/systemctl stop ysfgateway.service')]:
            p=system('/etc/sudoers.d/alltune2-'+name)
            if exists(p):
                lines=[l.strip() for l in p.read_text().splitlines() if l.strip() and not l.lstrip().startswith('#')]
                need(lines==['www-data ALL=(root) NOPASSWD: '+rule],'Customized legacy grant requires review: '+p.name);out[p]=None
    for name,allowed in (('bm-receive',{'/var/log/alltune2-bm-receive.log',str(APP/'logs/STFU.log')}),
                         ('stfu',{'/var/log/STFU.log','/var/log/bm-stfu.log'})):
        p=system('/etc/logrotate.d/alltune2-'+name)
        if exists(p):
            lines=[l.strip() for l in read_regular(p).decode().splitlines() if l.strip() and not l.lstrip().startswith('#')]
            if (len(lines)>=3 and lines[0].endswith('{') and lines[-1]=='}' and
                set(lines[0][:-1].split()) and set(lines[0][:-1].split())<=allowed and
                all(re.fullmatch(r'(?:size [0-9]+[kKmMgG]?|daily|rotate [0-9]+|maxage [0-9]+|compress|nocompress|delaycompress|missingok|notifempty|copytruncate|create 0644 root root|su root root)',l) for l in lines[1:-1])):
                out[p]=None
    for kind in (*OLD,*KINDS):
        p=system('/etc/logrotate.d/alltune2-'+kind)
        if kind=='dstard':
            desired=dstard_logrotate_policy(APP)
            if not exists(p):put(p,desired)
            else:
                original=read_regular(p)
                if original==desired or original in dstard_prior_logrotate_policies(APP):
                    pass  # Preserve every verified existing policy byte-for-byte.
                else:need(False,'Customized D-Star logrotate rule requires manual review; existing file preserved')
        elif not exists(p):
            path=str(APP/'logs'/f'{kind}.log')
            put(p,(path+' {\n    daily\n    rotate 1\n    missingok\n    notifempty\n    nocompress\n    copytruncate\n    su root root\n}\n').encode())
    # The existing daily authorization is retained; a missing cron entry is
    # installed only with the same authorized mirror/local-only semantics.
    if host_schedule is not None:out[system('/etc/cron.d/alltune2-hosts')]=record_file(host_schedule)
    return out

@contextlib.contextmanager
def maintenance():
    p=MAINTENANCE_LOCK;inherited=os.environ.pop('ALLTUNE2_SETUP_LOCK_FD',None)
    need(inherited is None or inherited=='7','Invalid inherited maintenance lock')
    fd=7 if inherited else os.open(p,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    try:
        st=os.fstat(fd);need(st.st_uid==0 and stat.S_ISREG(st.st_mode) and st.st_nlink==1 and not st.st_mode&0o022 and os.path.samestat(st,p.lstat()),'Invalid maintenance lock')
        os.set_inheritable(fd,False)
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('Another AllTune2 installation or maintenance task is running. Try again when it finishes.') from None
        need(os.path.samestat(st,p.lstat()),'Maintenance lock changed')
        yield
    finally:os.close(fd)

def journal(m,b,j):m.atomic_bytes(b/'journal.json',(json.dumps(j,indent=2,sort_keys=True)+'\n').encode(),0o600,0,0)

# Version 2 journals distinguish new transactions from historical recovery
# evidence. A terminated process must never be mistaken for a completed setup.
TERMINAL_PHASES=('installed','uninstalled','restored')
PENDING_PHASES=('prepared','changing-services','swapping','activated','recovering','restoring-uninstall')


def require_no_pending(m):
    if exists(BACKUPS):
        m.protected_dir(BACKUPS)
        for b in sorted(BACKUPS.iterdir()):
            # Obsolete private-development transaction formats are never
            # silently discarded or executed by the current installer.
            if b.name.startswith(('BACKEND-CONFIG-BATCH-','RELEASE-FILES-','SERVICE-STATE-')):
                m.protected_dir(b);path=b/'transaction.json';m.protected_file(path)
                try:old=json.loads(path.read_text())
                except (ValueError,OSError):raise RuntimeError('Unreadable historical recovery record: '+str(path)) from None
                need(isinstance(old,dict) and old.get('state') in ('COMMITTED','ROLLED_BACK'),
                     'Historical development recovery requires review: '+str(path))
                continue
            if not b.name.startswith(('NATIVE-SETUP-V2-','NATIVE-UNINSTALL-V2-')):continue
            m.protected_dir(b)
            path=b/'journal.json'
            if not exists(path):continue  # no journal: no transaction begun
            m.protected_file(path)
            try:j=json.loads(path.read_text())
            except (ValueError,OSError):raise RuntimeError('Unreadable installer recovery record: '+str(path)) from None
            need(isinstance(j,dict),'Invalid installer recovery record: '+str(path))
            if j.get('format')!=2:continue  # preserve older recovery history
            phase=j.get('phase')
            need(phase in (*TERMINAL_PHASES,*PENDING_PHASES),'Unknown installer recovery state: '+str(path))
            if phase not in TERMINAL_PHASES:
                raise RuntimeError('An earlier installation did not finish. Protected recovery: sudo /usr/bin/python3 -I -B '+str(b/'native_setup.py')+' --rollback')
    need(not exists(FENCE),'An earlier maintenance fence remains; recover the previous installation before retrying.')


def tree_identity(root):
    if not exists(root):return None
    st=root.lstat();need(stat.S_ISDIR(st.st_mode) and st.st_uid==0 and root.resolve()==root,'Unsafe application tree')
    head=None
    if exists(root/'.git'):
        need((root/'.git').is_dir() and not (root/'.git').is_symlink(),'Unsupported Git worktree layout')
        head=cmd('/usr/bin/git','-C',root,'rev-parse','--verify','HEAD').strip()
        need(re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',head) is not None,'Invalid application Git revision')
    return [st.st_dev,st.st_ino,head]


def committed_on_disk(b,phase):
    try:return json.loads((b/'journal.json').read_text()).get('phase')==phase
    except (OSError,ValueError,AttributeError):return False


def exchange_trees(left,right):
    # Linux renameat2 exchanges two directory names in one filesystem
    # operation. There is never a moment when the installed path is missing.
    fn=ctypes.CDLL(None,use_errno=True).renameat2
    fn.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint)
    fn.restype=ctypes.c_int
    if fn(-100,os.fsencode(left),-100,os.fsencode(right),2)!=0:
        error=ctypes.get_errno();raise OSError(error,os.strerror(error))


def check_exchange_support(m):
    # Probe the actual filesystem before touching any services.
    with tempfile.TemporaryDirectory(prefix='exchange-probe-',dir=BACKUPS) as path:
        a=Path(path)/'a';b=Path(path)/'b';a.mkdir();b.mkdir();identity=a.stat().st_ino
        try:exchange_trees(a,b)
        except (AttributeError,OSError):raise RuntimeError('This filesystem does not support a protected atomic installation. No services changed.') from None
        need(b.stat().st_ino==identity,'Atomic installation filesystem check failed')


def verify_recovery_tree(b,j):
    if j.get('format')!=2:return 'historical'  # original saved scripts handle old journals
    original=tree_identity(b/'original');live=tree_identity(APP)
    before=j['original_tree_identity'];after=j.get('staged_tree_identity')
    if j.get('operation')=='uninstall':
        if original is not None:
            need(original==before,'Protected original application changed; recovery withheld')
            need(live is None,'A new application exists; refusing to overwrite it during uninstall recovery')
            return 'uninstalled'
        need(live==before,'Original application identity changed or is missing; recovery withheld')
        return 'original-live'
    if original is not None:
        if original==before and live==after and after is not None:return 'swapped'
        if original==after and live==before and after is not None:return 'staged'
        need(False,'Application has changed since this setup; recovery withheld')
    need(live==before,'Original application identity changed or is missing; recovery withheld')
    return 'original-live'


def check_disk_budget(root,backup):
    # Conservative initial estimate for the protected copy/archive. Count
    # allocated bytes rather than following links or expanding sparse files.
    # This is an early warning, not a reservation against other writers.
    size=0;entries=0
    for directory,dirs,files in os.walk(root,followlinks=False):
        for name in (*dirs,*files):
            st=(Path(directory)/name).lstat();size+=st.st_blocks*512;entries+=1
    required=size+entries*4096+16*1024*1024
    free=shutil.disk_usage(backup).free
    v=os.statvfs(backup)
    need(free>=required and (v.f_files==0 or v.f_favail>=entries+128),
         'Not enough free disk space for a protected installation. Free some space and run setup again.')


def package_preflight(m,options):
    # Check existing radio/port ownership before apt can reload a service.
    # Repeat the full checks in setup after package processing.
    require_no_pending(m)
    m.protected_dir(APP);m.protected_dir(APP.parent)
    need(observe('asterisk.service')['active']=='active','Asterisk is not active')
    BACKUPS.mkdir(mode=0o700,parents=True,exist_ok=True);m.protected_dir(BACKUPS)
    check_disk_budget(APP,BACKUPS)
    with tempfile.TemporaryDirectory(prefix='package-preflight-',dir=BACKUPS) as path:
        ep=plan_endpoint(APP,Path(path),options,m)
        select_legacy_handoff(APP,ep,m,options,{},lambda message:None)


def interrupted(signum,frame):
    # Python's default SIGTERM exits without executing transaction recovery.
    raise InterruptedError('Installation interrupted; protected recovery required')


def emit_setup_success():
    # The accepted minimal normal install/update contract; never append
    # feature warnings, package summaries, host status, or recovery notices.
    print('AllTune2 installation completed successfully.',flush=True)
    print('Dashboard: '+dashboard_url(),flush=True)
    print('To enable optional dashboard login and set your administrator password:')
    print('sudo /var/www/html/alltune2/setup_alltune2.sh --set-admin-password')

def dashboard_url():
    try:addresses=cmd('/bin/hostname','-I').split()
    except (OSError,RuntimeError,subprocess.TimeoutExpired):addresses=[]
    valid=[]
    for address in addresses:
        try:ip=ipaddress.ip_address(address)
        except ValueError:continue
        if not (ip.is_unspecified or ip.is_loopback or ip.is_link_local or ip.is_multicast):valid.append(ip)
    ip=next((x for x in valid if x.version==4),valid[0] if valid else None)
    host='localhost' if ip is None else (str(ip) if ip.version==4 else '['+str(ip)+']')
    return 'http://'+host+'/alltune2/public/'

def fence_data(m):
    # Scope temporary HTTP denial to AllTune2's canonical filesystem and
    # URL paths. A blanket LocationMatch "^/" also denied Cockpit and other
    # unrelated sites during the preparatory Apache reload: never do that.
    # This does NOT make the later shared Apache graceful-stop non-disruptive;
    # its service-wide effects remain an explicit installation release gate.
    return m.ingress_fence_bytes((APP,),('/alltune2',))

def fence(m, *, validate=True):
    data=fence_data(m)
    if exists(FENCE):need(snapshot(FENCE)==record_file(data),'Unknown installation fence')
    else:m.atomic_bytes(FENCE,data,0o644,0,0)
    if validate:cmd('/usr/sbin/apache2ctl','configtest')

def unfence(m):
    if exists(FENCE):need(snapshot(FENCE)==record_file(fence_data(m)),'Unknown installation fence');FENCE.unlink();m.fsync_directory(FENCE.parent)
    cmd('/usr/sbin/apache2ctl','configtest')

def scoped_apache_reload(m, *, fenced):
    """Drain only Apache's previous workers using a graceful reload.

    AllTune2 requests are denied by its own temporary ingress fence; other
    Apache sites remain served by the replacement worker generation. No stop,
    restart, or mutation of unrelated sites or ASL3 is performed. Fail closed
    if the existing in-process PHP/prefork model cannot be verified.
    """
    state=observe(APACHE)
    need(state['load']=='loaded' and state['active']=='active' and state['pid']>0,
         'Shared Apache must already be active for a non-disruptive AllTune2 transaction')
    cmd('/usr/sbin/apache2ctl','configtest')
    m.validate_apache_modules(cmd('/usr/sbin/apache2ctl','-M'))
    includes=cmd('/usr/sbin/apache2ctl','-t','-D','DUMP_INCLUDES')
    included=any(row.strip().endswith('/'+FENCE.name) for row in includes.splitlines())
    if fenced:
        need(snapshot(FENCE)==record_file(fence_data(m)) and included,
             'AllTune2-only Apache maintenance fence is not verifiably included')
    else:
        need(not exists(FENCE) and not included,
             'AllTune2 maintenance fence still included; refusing public release')
    def parent():
        current=observe(APACHE)
        need(current['load']=='loaded' and current['active']=='active' and current['pid']>0,
             'Shared Apache parent disappeared during scoped reload')
        return current['pid']
    need(bool(m.apache_worker_pids()),'Active Apache process inventory unavailable')
    m.prepare_apache_drain(m.apache_worker_pids,parent,lambda:sc('reload',APACHE),timeout=30)
    need(observe(APACHE)['active']=='active','Apache inactive after scoped reload')
    m.SystemdServices().ready(APACHE,APP)
    return True


def release_scoped_apache(m):
    """After an atomic swap, publish only the verified ready Apache config.

    If a reload cannot be verified, restore the on-disk fence for explicit
    recovery; never force-stop a shared web server.
    """
    need(observe(APACHE)['active']=='active','Apache inactive; scoped release withheld')
    try:
        unfence(m)
        scoped_apache_reload(m,fenced=False)
    except BaseException:
        # Syntax may be broken by our own just-published config. Keep the
        # protected fence on disk without repeating the same failing test.
        fence(m,validate=False)
        raise


def restore_prepared_scoped_apache(m,prior):
    need(prior['active']=='active' and observe(APACHE)['active']=='active',
         'Original shared Apache state cannot be verified; protected recovery required')
    # The fence may be absent on disk after an interruption between unlink
    # and graceful reload; a live Apache parent does not prove its loaded
    # configuration is unfenced. Reconcile the actual worker generation.
    release_scoped_apache(m)


def recover_prepared_ingress(m, prior):
    # A prepared failure can happen after the fence was loaded, or after
    # SIGWINCH. Do not equate systemd's active state with usable HTTP.
    # On Debian graceful-stop removes the pidfile; never reload a parent
    # already in its irreversible shutdown loop.
    if prior['active']=='inactive':
        need(observe(APACHE)['active']=='inactive','Unexpected Apache activation during setup')
        unfence(m);return
    # No application or radio mutation occurred. Restore the original
    # Apache configuration on disk now, even if shutdown is still pending.
    # This also permits an ordinary subsequent service start.
    unfence(m)
    deadline=time.monotonic()+30
    while True:
        try:state=observe(APACHE)
        except RuntimeError:
            need(time.monotonic()<deadline,'Apache service transition not verified; original configuration restored, resume protected recovery')
            time.sleep(.25);continue
        if state['active']=='inactive':
            set_active(APACHE,'active');m.SystemdServices().ready(APACHE,APP);return
        need(state['active']=='active','Unexpected Apache state during setup recovery')
        raw=cmd('/usr/sbin/apache2ctl','-t','-D','DUMP_RUN_CFG')
        match=re.search(r'^PidFile: "([^"\n]+)"',raw,re.M)
        need(match is not None,'Apache PID file configuration unavailable; resume protected recovery')
        try:running_pid=int(Path(match.group(1)).read_text().strip())
        except (FileNotFoundError,ValueError):running_pid=0
        if running_pid and running_pid==state['pid']:
            sc('reload',APACHE);m.SystemdServices().ready(APACHE,APP);return
        need(time.monotonic()<deadline,'Apache graceful shutdown still pending; original configuration restored, resume protected recovery')
        time.sleep(.25)

def verify_web_access(m, root=APP):
    # Check effective privileges, not just chmod/chown or sudoers syntax.
    # sudo -l with a command checks authorization without executing it.
    prefix=('/usr/sbin/runuser','-u','www-data','--')
    for rel in ('config.ini',*m.BACKENDS.values(),'public/index.php','public/assets/js/app.js','api/connect.php','api/status.php'):
        cmd(*prefix,'/usr/bin/test','-r',root/rel)
    for rel in ('data/favorites.txt','data','run/status-cache','run/alltune2-lifecycle.generation'):
        cmd(*prefix,'/usr/bin/test','-w',root/rel)
    for rel in ('config.ini','api/connect.php','api/status.php','bin/alltune2-native-config-check.py','install/native_setup.py','run/alltune2-native-lifecycle.lock'):
        cmd(*prefix,'/usr/bin/test','!', '-w',root/rel)
    grants=[('/usr/sbin/asterisk','-rx','core show version')]
    # The status API relies on an ALL-network read-only snapshot, not just
    # the four per-network inventory commands. Verify its exact web-user
    # sudoers authorization before accepting a fresh install or upgrade.
    grants.append(('/usr/bin/python3','-I',str(root/'bin/alltune2-reflector-request.py'),'all','snapshot'))
    for kind,relative in (('bmtd','bmtd'),('tgifd','tgif'),('m17d','m17d'),('ipsc3d','ipsc3')):
        grants.append((str(root/relative/f'alltune2-{kind}-helper.sh'),'status'))
    for kind in KINDS:
        request=('/usr/bin/python3','-I',str(root/'bin/alltune2-reflector-request.py'),kind)
        grants.extend([request+('inventory',),request+('stop',),request+('preflight','101'),request+('connect','101')])
    for grant in grants:
        try:cmd(*prefix,'/usr/bin/sudo','-n','-l','--',*grant)
        except RuntimeError:raise RuntimeError('Required www-data sudoers authorization missing: '+' '.join(grant)) from None

def verify_status_api(root):
    """Execute the real read-only status endpoint as Apache's user.
    Use an isolated PHP session and prevent a detached cache refresh during
    verification. Native/controller readiness is checked separately.
    """
    uid=pwd.getpwnam('www-data').pw_uid;gid=grp.getgrnam('www-data').gr_gid
    lock=root/'run/status-cache/refresh.lock'
    fd=os.open(lock,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        st=os.fstat(fd)
        need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_uid==uid and os.path.samestat(st,lock.lstat()),'Invalid status refresh lock')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with tempfile.TemporaryDirectory(prefix='alltune2-install-status-',dir='/run') as session:
            os.chown(session,uid,gid);os.chmod(session,0o700)
            output=cmd('/usr/sbin/runuser','-u','www-data','--','/usr/bin/php','-d','session.save_path='+session,'-d','display_errors=stderr',root/'api/status.php',timeout=120)
        try:status=json.loads(output)
        except ValueError:raise RuntimeError('Dashboard status API did not return valid JSON') from None
        need(isinstance(status,dict) and status.get('ok') is True and isinstance(status.get('system'),dict) and isinstance(status.get('networks'),dict) and {'brandmeister','tgif','ipsc3','m17','p25','nxdn','ysf','dstar','allstar'}<=set(status['networks']),
             'Dashboard status API response is incomplete')
    finally:os.close(fd)

def verify_ready(m,ep):
    verify_web_access(m,APP)
    m.radio_idle_observation((APP,),APP/'bin/alltune2-private-link.sh',RPT,*ep_tuple(ep))
    manager=m.SystemdServices()
    # No resident reflector controller is installed in the on-demand release.
    for u in UNITS:need(observe(u)['load']=='not-found','Legacy reflector unit remains: '+u)
    php=r'''require $argv[1].'/app/Support/LifecycleAuthority.php';require $argv[1].'/app/Support/ReflectorNative.php';if(!\App\Support\LifecycleAuthority::acquire(10))exit(2);try{foreach(['P25Native','NxdnNative','YsfNative','DstarNative'] as $n){$c='App\\Support\\'.$n;$x=$c::run('inventory');if(!$c::validInventory($x)||$x['active']||$x['recovery_pending'])exit(3);}}finally{\App\Support\LifecycleAuthority::release();}'''
    cmd('/usr/sbin/runuser','-u','www-data','--','/usr/bin/php','-r',php,APP,timeout=45)
    d=json.loads(cmd('/usr/sbin/runuser','-u','www-data','--','/usr/bin/sudo','-n',APP/'bmtd/alltune2-bmtd-helper.sh','lifecycle-inventory'))
    fields={'BM':'bmtd_running','TGIF':'tgif_running','IPSC3':'ipsc3d_running','M17':'running'}
    need(set(d)==set(fields) and all(d[k].get('ok') is True and all(d[k].get(x) is False for x in ('active','recovery_pending',f)) for k,f in fields.items()),'Established native inventories unverified')
    verify_status_api(APP)

APACHE_OWNED_CONFIGS=frozenset(
    '/etc/apache2/'+directory+'/alltune2-'+name+'.conf'
    for directory in ('conf-available','conf-enabled')
    for name in ('security','polling'))


def restore_own_apache_config_before_recovery(m,j):
    """Restore only exact journaled AllTune2 Apache files if syntax is broken.

    This occurs after protected tree, journal, integration and idle-radio
    checks, before any reload. Disk-only restoration cannot change the
    configuration already loaded by running Apache workers. An unrelated or
    modified configuration still fails closed; never edit a shared vhost.
    """
    try:
        cmd('/usr/sbin/apache2ctl','configtest')
    except RuntimeError:
        repairs=[]
        for name,before in j['system_before'].items():
            if name not in APACHE_OWNED_CONFIGS:continue
            p=Path(name);current=snapshot(p)
            need(current in (before,j['system_after'][name]),
                 'Apache integration changed since setup: '+p.name)
            if current!=before:repairs.append((p,before,current))
        # If none of our own files changed, there is nothing safe to repair.
        if not repairs:raise
        for p,before,current in repairs:
            need(snapshot(p)==current,'Apache integration changed during recovery: '+p.name)
            publish(m,p,before)
        cmd('/usr/sbin/apache2ctl','configtest')


def rollback(m,b,j):
    need(not j.get('rpt_changed'), 'ASL3-mutating legacy recovery is prohibited; use original protected recovery script')
    if j['phase']=='restored':return
    if j.get('global_stale_records'):
        archive=b/'retired-global-state'
        for name,record in j['global_stale_records'].items():
            stored=archive/name
            if exists(stored):
                m.protected_file(stored)
                need(sha(stored.read_bytes())==record['sha256'],
                     'Protected stale global record changed: '+name)
            else:
                path=Path('/run')/name
                need(exists(path) and sha(m.upgrade_runtime_bytes(path,
                     limit=65536 if name.endswith(('.ini','.json')) else 2048))==record['sha256'],
                     'Missing archived or original global runtime state: '+name)
    tree_state=verify_recovery_tree(b,j)
    uninstalling=j.get('operation')=='uninstall'
    if uninstalling and exists(b/'original'):
        need(not exists(APP),'A new application exists; refusing to overwrite it during uninstall recovery')
        verify_uninstall_recovery_archive(b,j)
    if uninstalling and j['phase']=='uninstalled':need(exists(b/'original'),'Uninstall recovery tree missing')
    if uninstalling and j['phase']=='restoring-uninstall' and not exists(b/'original'):
        # Recovery can itself be interrupted after moving the protected tree
        # back. Only resume on that exact directory, never a new checkout.
        m.protected_dir(APP)
        st=APP.stat()
        need([st.st_dev,st.st_ino]==j.get('restore_tree_identity'),'Restored application identity changed; refusing recovery')
    if j['phase']=='prepared':
        # Keep old protected journals compatible with their original full
        # Apache drain. Only new scoped-reload journals take the new path.
        if j.get('ingress_mode')=='scoped-reload':
            restore_prepared_scoped_apache(m,j['services'][APACHE])
        else:recover_prepared_ingress(m,j['services'][APACHE])
        j['phase']='restored';journal(m,b,j);return
    for name,before in j['system_before'].items():
        p=Path(name);need(snapshot(p) in (before,j['system_after'][name]),'System integration changed since setup: '+p.name)
    def recovery_radio_idle():
        root=APP if exists(APP) else b/'original'
        nodes=list(j['endpoint']['local_nodes'])
        need(not j.get('rpt_changed'), 'Legacy recovery requires original protected recovery script; ASL3 writes prohibited')
        m.radio_native_absent(roots=(root,));links_idle(root,nodes)
        if (root/'run').exists():
            records={}
            if not uninstalling and j.get('legacy_bmtd_records') and (tree_state in ('staged','original-live') or (tree_state=='historical' and (not exists(b/'original') or root==b/'original'))):
                records=verified_orphan_local_records(root,m)
                need(records==j['legacy_bmtd_records'],'Original obsolete native records changed; recovery withheld')
            global_stale=verified_global_orphans(Path('/run'),m) if (not uninstalling and j.get('global_stale_records')) else {}
            if records or global_stale:legacy_processes_clear(root,stale=records,global_stale=global_stale)
            else:legacy_processes_clear(root)
            m.radio_markers_clear((root,),Path('/run'),legacy_local=legacy_marker_paths(root,records),upgrade_runtime=not uninstalling,
                                  stale_global=tuple(Path('/run')/name for name in global_stale))
        else:legacy_processes_clear(root)
    # Refuse a manual recovery with active radio before changing Apache.
    recovery_radio_idle()
    if j.get('format')==2:
        j['phase']='recovering';journal(m,b,j)
    # If activation published a broken Apache configuration, validating it
    # again before restoring the known original can deadlock recovery. Only
    # bypass that validation when there is independently verified NO live
    # Apache process. A running server still needs the full protected drain.
    ingress=observe(APACHE)
    if ingress['active'] in ('inactive','failed'):
        need(ingress['pid']==0 and not m.apache_worker_pids(),
             'Apache still has processes; recovery requires a verified drain')
        need(observe(APACHE)==ingress and not m.apache_worker_pids(),
             'Apache state changed during recovery')
        fence(m,validate=False)
    else:
        if j.get('ingress_mode')=='scoped-reload':
            restore_own_apache_config_before_recovery(m,j)
            fence(m)
            scoped_apache_reload(m,fenced=True)
        else:
            fence(m)
            m.SystemdServices().drain_ingress()
    no_detached_worker(APP)
    recovery_radio_idle()
    for u in UNITS:
        s=observe(u)
        if s['load']=='loaded':
            set_active(u,'inactive')
            if s['enabled']=='enabled':set_enabled(u,'disabled')
    for name,before in j['system_before'].items():
        p=Path(name);need(snapshot(p) in (before,j['system_after'][name]),'System integration changed since setup: '+p.name)
    tree_state=verify_recovery_tree(b,j)
    if j.get('format')==2 and not uninstalling:
        if tree_state=='swapped':
            exchange_trees(APP,b/'original');m.fsync_directory(APP.parent);m.fsync_directory(b)
            tree_state=verify_recovery_tree(b,j)
        if tree_state=='staged':
            # An interruption before the exchange (or after the reverse
            # exchange) left the non-live tree here. Retain it privately.
            os.rename(b/'original',b/('post-setup-'+secrets.token_hex(4)));m.fsync_directory(b)
    elif exists(b/'original'):
        if uninstalling:
            need(not exists(APP),'A new application exists; refusing to overwrite it during uninstall recovery')
            st=(b/'original').stat()
            j['restore_tree_identity']=[st.st_dev,st.st_ino]
            j['phase']='restoring-uninstall';journal(m,b,j)
        elif exists(APP):
            saved=b/('post-setup-'+secrets.token_hex(4));os.rename(APP,saved)
        os.rename(b/'original',APP);m.fsync_directory(APP.parent);m.fsync_directory(b)
    for name,before in j['system_before'].items():publish(m,Path(name),before)
    sc('daemon-reload')
    for u in (*[u for u in LEGACY if u in j['services']],*UNITS):
        prior=j['services'][u];cur=observe(u)
        if prior['load']=='loaded':
            if prior['enabled'] in ('enabled','disabled'):set_enabled(u,prior['enabled'])
            set_active(u,prior['active'])
        else:need(cur['load']=='not-found','Previously absent service remains installed: '+u)
    if uninstalling:
        for u in UNITS:
            if j['services'][u]['active']=='active':m.SystemdServices().ready(u,APP)
        cmd('/usr/sbin/logrotate','-d','/etc/logrotate.conf')
    cmd('/usr/sbin/visudo','-c')
    if j.get('ingress_mode')=='scoped-reload':
        need(j['services'][APACHE]['active']=='active',
             'Unexpected original Apache state in scoped transaction')
        release_scoped_apache(m)
    else:
        unfence(m)
        if j['services'][APACHE]['active']=='active':
            set_active(APACHE,'active')
            if uninstalling:m.SystemdServices().ready(APACHE,APP)
        else:set_active(APACHE,'inactive')
    for u,prior in j['services'].items():need(stable(observe(u))==prior,'Service restoration not verified: '+u)
    j['phase']='restored';journal(m,b,j)
    print('Previous application and integration restored. Backup retained:',b,flush=True)

# Rotate only successful normal setup backups explicitly created under this
# policy. Older releases, incomplete transactions and uninstall backups are
# never automatically removed. Keep three complete successful setup backups.
SETUP_BACKUPS_TO_KEEP=3


def rotate_setup_backups(m,current,report):
    # Called under the maintenance lock, only after the durable commit and
    # staging cleanup. Any uncertain record is retained, not repaired/deleted.
    require_no_pending(m)
    def eligible(b):
        try:
            m.protected_dir(b)
            need(not b.stat().st_mode&0o077,'Recovery directory is not private')
            m.protected_file(b/'journal.json')
            j=json.loads((b/'journal.json').read_text())
            if (j.get('format')!=2 or j.get('phase')!='installed' or
                j.get('operation','setup')!='setup' or
                j.get('retention_policy')!=1 or j.get('rpt_changed') is not False or
                any(u in j.get('services',{}) for u in LEGACY) or
                type(j.get('completed_ns')) is not int or j['completed_ns']<=0):return None
            if set(p.name for p in b.iterdir())-{'original','journal.json','native_setup.py','migrator.py','setup.log','rpt.candidate','retired-global-state'}:return None
            for name in ('native_setup.py','migrator.py','setup.log'):m.protected_file(b/name)
            if tree_identity(b/'original')!=j.get('original_tree_identity'):return None
            if j.get('original_tree_identity')==j.get('staged_tree_identity'):return None
            no_app_mounts(b)
            return j
        except (OSError,RuntimeError,ValueError,AttributeError,TypeError):return None
    active=eligible(current)
    if active is None or tree_identity(APP)!=active.get('staged_tree_identity'):return
    verified=[]
    for b in BACKUPS.iterdir():
        if not re.fullmatch(r'NATIVE-SETUP-V2-[a-zA-Z0-9_]+',b.name):continue
        j=eligible(b)
        if j is not None:verified.append((j['completed_ns'],b,j))
    # Ambiguous time ordering (including a clock going backwards) must not
    # cause the current backup or a more recent recovery point to be removed.
    verified.sort(key=lambda item:item[0],reverse=True)
    if not verified or verified[0][1]!=current or len({x[0] for x in verified})!=len(verified):return
    for _,b,j in verified[SETUP_BACKUPS_TO_KEEP:]:
        # Recheck just before retirement; never follow a symlink or mount.
        if eligible(b)!=j:continue
        if j['staged_tree_identity']==tree_identity(APP):continue
        need(shutil.rmtree.avoids_symlink_attacks,'Safe backup removal unavailable')
        retired=BACKUPS/('.retired-setup-'+secrets.token_hex(12))
        os.rename(b,retired);m.fsync_directory(BACKUPS)
        try:
            shutil.rmtree(retired);m.fsync_directory(BACKUPS)
            report('Removed superseded successful setup backup: '+b.name)
        except OSError:
            report('Retired backup cleanup incomplete; retained at '+str(retired))


def recover_prior_setup_if_safe(m):
    # Normal reruns should recover their own unfinished v2 transaction instead
    # of making a user search for an internal Python rollback command. Reuse
    # the immutable, root-protected rollback program and journal that the
    # previous setup saved; any ambiguity still stops without alteration.
    # The normal shell entry checks recovery before setup creates BACKUPS.
    # A first installation has no transaction directory. Still check for an
    # orphan ingress fence; never interpret a dangling symlink as absence.
    if not exists(BACKUPS):
        require_no_pending(m)
        return
    m.protected_dir(BACKUPS)
    pending=[]
    for b in sorted(BACKUPS.iterdir()):
        if not b.name.startswith(('NATIVE-SETUP-V2-','NATIVE-UNINSTALL-V2-')):continue
        m.protected_dir(b)
        path=b/'journal.json'
        if not exists(path):continue
        m.protected_file(path)
        try:j=json.loads(path.read_text())
        except (OSError,ValueError):raise RuntimeError('Unreadable setup recovery record: '+str(path)) from None
        need(isinstance(j,dict),'Invalid installer recovery record: '+str(path))
        if j.get('format')!=2:continue
        need(j.get('phase') in (*TERMINAL_PHASES,*PENDING_PHASES),
             'Unknown installer recovery phase: '+str(path))
        if j['phase'] in PENDING_PHASES:pending.append((b,j))
    need(len(pending)<=1,'Multiple unfinished installer transactions; automatic recovery withheld')
    if pending:
        b,j=pending[0]
        need(b.name.startswith('NATIVE-SETUP-V2-') and j.get('operation','setup')=='setup',
             'Interrupted uninstall requires the original protected recovery procedure')
        need(not j.get('rpt_changed'),
             'Earlier transaction changed ASL3; automatic ASL3 recovery is prohibited. Protected recovery: '+str(b))
        for file in ('native_setup.py','migrator.py'):
            m.protected_file(b/file)
        previous=load('previous_setup_recovery',b/'native_setup.py')
        previous_m=load('previous_setup_migrator',b/'migrator.py')
        try:
            with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
                previous.rollback(previous_m,b,j)
        except Exception as exc:
            reason=str(exc) if type(exc) is RuntimeError else type(exc).__name__
            raise RuntimeError('Earlier setup could not be safely recovered: '+reason+
                               '; protected recovery: '+str(b)) from None
    require_no_pending(m)


def git_stage_command(stage,*args,timeout=120):
    """All writes to Git metadata take place in the protected candidate copy."""
    try:
        result=subprocess.run(['/usr/bin/git','-C',str(stage),'-c','core.hooksPath=/dev/null',
            '-c','core.fsmonitor=false','-c','core.fileMode=false','-c','maintenance.auto=false',
            '-c','gc.auto=0','-c','submodule.recurse=false',*map(str,args)],capture_output=True,timeout=timeout,
            env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C','HOME':'/root','GIT_TERMINAL_PROMPT':'0'})
    except subprocess.TimeoutExpired:
        raise RuntimeError('Git update timed out; live application unchanged') from None
    if result.returncode:
        # Do not print remote credentials or the output of a potentially private diff.
        raise RuntimeError('Git '+str(args[0])+' failed in protected staging (exit '+str(result.returncode)+'); live application not overwritten')
    return result.stdout


def validate_git_layout(stage,m):
    gitdir=stage/'.git';m.protected_dir(gitdir)
    for marker in ('commondir','gitdir','objects/info/alternates','objects/info/http-alternates'):
        need(not exists(gitdir/marker),'Unsupported shared or alternate Git object store')
    for directory,dirs,files in os.walk(gitdir,followlinks=False):
        for name in dirs:
            m.protected_dir(Path(directory)/name)
        for name in files:
            st=(Path(directory)/name).lstat()
            need(stat.S_ISREG(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022,
                 'Unsafe Git metadata file: '+name)
    for args,expected in ((('rev-parse','--show-toplevel'),stage),
                          (('rev-parse','--absolute-git-dir'),gitdir),
                          (('rev-parse','--path-format=absolute','--git-common-dir'),gitdir)):
        need(git_stage_command(stage,*args).rstrip(b'\n')==os.fsencode(expected),
             'Unsupported Git worktree layout; live application unchanged')


def stage_git_update(root,stage,m,*,reference=None):
    """Fetch and fast-forward a full private copy; no reset/stash/pull on APP.

    A second copy, made while the normal ingress/radio fence is held, uses
    the exact already-fetched commit. The original checkout is the existing
    setup journal's original tree, not a post-pull approximation.
    """
    m.protected_dir(root);m.protected_dir(root/'.git');no_app_mounts(root)
    need(not exists(stage),'Protected Git staging destination already exists')
    need(not exists(root/'.git/index.lock'),'Git operation in progress')
    cmd('/bin/cp','-a','--reflink=auto','--',root,stage,timeout=240)
    m.protected_dir(stage);validate_git_layout(stage,m)
    for marker in ('index.lock','MERGE_HEAD','CHERRY_PICK_HEAD','REVERT_HEAD','rebase-merge','rebase-apply','sequencer'):
        need(not exists(stage/'.git'/marker),'Finish the existing Git operation before updating AllTune2')
    def git(*args,**kw):return git_stage_command(stage,*args,**kw)
    need(git('symbolic-ref','--short','HEAD').strip()==b'main','Protected update requires the main Git branch')
    before=git('rev-parse','--verify','HEAD').strip()
    if reference is None:
        git('fetch','--no-tags','--no-recurse-submodules','origin','refs/heads/main',timeout=180)
        target=git('rev-parse','--verify','FETCH_HEAD').strip()
    else:
        target=git_stage_command(reference,'rev-parse','--verify','HEAD').strip()
        git('fetch','--no-tags','--no-recurse-submodules',reference,'refs/heads/main',timeout=180)
        need(git('rev-parse','--verify','FETCH_HEAD').strip()==target,'Prepared Git target changed')
    need(re.fullmatch(rb'[0-9a-f]{40}|[0-9a-f]{64}',target) is not None,'Invalid Git target')
    target=target.decode('ascii')
    git('merge-base','--is-ancestor',before.decode('ascii'),target)
    # Preserve local user data that older revisions tracked but the target
    # intentionally untracks. Never use reset or restore on the live tree.
    private={'config.ini','data/favorites.txt',*m.BACKENDS.values(),*m.LEGACY_RELEASE_HOSTS,*m.RELEASE_HOSTS}
    def paths(*args):return {os.fsdecode(x) for x in git(*args).split(b'\0') if x}
    tracked=paths('ls-files','-z');incoming=paths('ls-tree','-r','--name-only','-z',target)
    need(not incoming.intersection(private),'Incoming revision tracks private AllTune2 data; update refused')
    changed=paths('diff','--name-only','-z','HEAD','--')
    need(changed<=private,'Local tracked application changes require review; no live files replaced')
    keep=sorted(tracked.intersection(private));saved=[]
    for rel in keep:
        old=root/rel
        if exists(old):
            st=old.lstat();need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and old.resolve()==old,
                'Unsafe private data in historical Git checkout: '+rel)
            saved.append(rel)
        git('restore','--source=HEAD','--staged','--worktree','--',rel)
    git('merge','--ff-only','--no-overwrite-ignore','--no-edit',target)
    need(git('rev-parse','--verify','HEAD').strip()==target.encode('ascii'),'Git fast-forward target not verified')
    git('update-ref','refs/remotes/origin/main',target)
    for rel in saved:
        dest=stage/rel
        need(not exists(dest) and dest.parent.resolve()==dest.parent,'Private data destination conflicts with incoming release: '+rel)
        dest.parent.mkdir(parents=True,exist_ok=True)
        cmd('/bin/cp','-a','--',root/rel,dest)
    return stage


def run_git_update(m,options,*,reference=None,preflight_only=False):
    """Select candidate code before touching live ingress or files."""
    m.protected_dir(APP);m.protected_dir(APP.parent)
    BACKUPS.mkdir(mode=0o700,parents=True,exist_ok=True);m.protected_dir(BACKUPS)
    recover_prior_setup_if_safe(m)
    check_disk_budget(APP,BACKUPS)
    with tempfile.TemporaryDirectory(prefix='git-update-preparation-',dir=BACKUPS,ignore_cleanup_errors=True) as tmp:
        work=Path(tmp);candidate=stage_git_update(APP,work/'candidate',m,reference=reference)
        for rel in ('install/native_setup.py','bin/alltune2-backend-config-migrate.py','bin/alltune2-host-lists.py',
                    'bin/ysf_target.py','bin/dstar_target.py'):
            m.protected_dir((candidate/rel).parent);m.protected_file(candidate/rel)
        # The existing entry point imports the installed host-list helpers.
        # Isolate the candidate's own resolver modules as well as its setup
        # and migrator: importing a newer updater must not reuse old helpers.
        prior_modules={name:sys.modules.pop(name,None) for name in ('ysf_target','dstar_target')}
        sys.path.insert(0,str(candidate/'bin'))
        try:
            engine=load('candidate_setup',candidate/'install/native_setup.py')
            need(getattr(engine,'GIT_UPDATE_PROTOCOL',None)==1,
                 'Incoming installer does not support protected Git updates; no live files changed')
            new_m=engine.load('candidate_migrator',candidate/'bin/alltune2-backend-config-migrate.py')
            new_h=engine.load('candidate_host_lists',candidate/'bin/alltune2-host-lists.py')
            options.update_source=candidate
            # The selected release's own setup drives the existing journal and
            # rollback. A future release is not installed with obsolete rules.
            if preflight_only:
                # Missing dependencies must not cause the installed, older
                # endpoint parser to reject a valid incoming update. No live
                # files or services are changed by this preflight. Setup will
                # independently reselect and fully validate its candidate.
                engine.package_preflight(new_m,options)
            else:
                engine.setup(new_m,new_h,options)
        finally:
            sys.path.remove(str(candidate/'bin'))
            for name,module in prior_modules.items():
                sys.modules.pop(name,None)
                if module is not None:sys.modules[name]=module


GIT_UPDATE_PROTOCOL=1


def setup(m,host,options):
    m.protected_dir(APP);m.protected_dir(APP.parent)
    BACKUPS.mkdir(mode=0o700,parents=True,exist_ok=True);m.protected_dir(BACKUPS)
    need(APP.stat().st_dev==BACKUPS.stat().st_dev,'Application and protected backup must be on the same filesystem')
    recover_prior_setup_if_safe(m)
    release_root=getattr(options,'update_source',None) or APP
    payload_check(release_root,m)
    for rel in m.RELEASE_PAYLOAD:
        if rel not in ('data/favorites.example.txt','logs/.gitkeep'):m.protected_file(release_root/rel)
    need(not exists(APP/'.git/index.lock'),'Git operation in progress')
    no_app_mounts(APP)
    check_disk_budget(APP,BACKUPS)
    check_exchange_support(m)
    original_identity=tree_identity(APP)
    # Validate the runtime linker on this host before changing services.
    arch=os.uname().machine
    names={'aarch64':('bmtd/bin/bmtd','tgif/bin/tgifd','ipsc3/bin/ipsc3d-arm64','m17d/bin/m17d-arm64',*(f'{k}/bin/{k}-arm64' for k in KINDS)), 'x86_64':('bmtd/bin/bmtdamd','tgif/bin/tgifdamd','ipsc3/bin/ipsc3d-amd64','m17d/bin/m17amd64',*(f'{k}/bin/{k}-amd64' for k in KINDS))}
    need(arch in names,'Unsupported CPU architecture')
    for rel in names[arch]:
        r=subprocess.run(['/usr/bin/ldd',str(release_root/rel)],capture_output=True,text=True,timeout=15,check=False,env={'PATH':'/usr/bin:/bin','LC_ALL':'C'})
        need('not found' not in r.stdout+r.stderr and (r.returncode==0 or 'not a dynamic executable' in r.stderr),'Runtime library check failed: '+rel)
    cmd('/usr/sbin/visudo','-c');cmd('/usr/sbin/apache2ctl','configtest');m.validate_apache_modules(cmd('/usr/sbin/apache2ctl','-M'))
    need(observe('asterisk.service')['active']=='active','Asterisk is not active')
    need(observe('cron.service')['active']=='active','Cron is not active; enable/start cron before setup')
    states={u:observe(u) for u in (APACHE,*UNITS)}
    need(states[APACHE]['load']=='loaded' and states[APACHE]['active']=='active' and states[APACHE]['pid']>0 and
         all(s['active'] in ('active','inactive') for s in states.values()),
         'Shared Apache must already be running for a non-disruptive AllTune2 installation')
    preflight_reflector_unit_ownership(states)
    b=Path(tempfile.mkdtemp(prefix='NATIVE-SETUP-V2-',dir=BACKUPS))
    verbose=os.environ.get('INSTALLER_MODE','quiet')=='verbose'
    log=b/'setup.log'
    # Keep routine diagnostics private, including staging reports. The backup
    # directory is root-only; this log must not enter the web tree.
    with log.open('x',encoding='utf-8') as f:
        f.write('AllTune2 native setup\n')
    def report(message):
        with log.open('a',encoding='utf-8') as f:
            f.write(message.rstrip('\n')+'\n')
        if verbose:print(message,flush=True)
    def stage_config(destination,source=release_root):
        output=io.StringIO()
        try:
            with contextlib.redirect_stdout(output):
                m.stage_known_configs(source,destination,verified_endpoint=ep)
        finally:
            if output.getvalue():
                report(output.getvalue())
    report('Protected setup directory: '+str(b))
    j=None;begun=False
    try:
        ep=plan_endpoint(APP,b,options,m);creating=False
        retire,legacy,stale=select_legacy_handoff(APP,ep,m,options,states,report)
        global_stale=verified_global_orphans(Path('/run'),m)
        if stale or global_stale:
            report('Verified inactive runtime state will be retained in protected recovery, not carried into the installation.')
        cfg=b/'configs';stage_config(cfg)
        validate_configs(release_root,cfg,ep,m)
        mirror=host.mirror_base(options.host_mirror) if options.host_mirror else host.configured_mirror(app=APP)
        current=host.read_schedule(app=APP)
        schedule=None
        if current is None or options.host_mirror:
            minute,hour=current[:2] if current else (secrets.randbelow(60),secrets.randbelow(24))
            schedule=(host.HOST_SCHEDULE_MARKER+'\n'+f'{minute} {hour} * * * root /usr/bin/python3 -B {APP}/bin/alltune2-host-lists.py'+(' --mirror '+mirror if mirror else '')+' --quiet\n').encode('ascii')
        after=system_changes(release_root,m,schedule,retire);before={p:snapshot(p) for p in after}
        for name in ('native_setup.py','migrator.py'):
            p=HERE/'native_setup.py' if name=='native_setup.py' else release_root/'bin/alltune2-backend-config-migrate.py';m.atomic_bytes(b/name,p.read_bytes(),0o600,0,0)
        j=dict(format=2,ingress_mode='scoped-reload',original_tree_identity=original_identity,phase='prepared',endpoint=ep,services={u:stable(s) for u,s in states.items()},system_before={str(p):v for p,v in before.items()},system_after={str(p):v for p,v in after.items()},rpt_changed=False,legacy_bmtd_records=stale,global_stale_records=global_stale)
        journal(m,b,j);begun=True;fence(m);scoped_apache_reload(m,fenced=True);no_detached_worker(APP)
        check_plan(ep);need((radio_preflight(APP,ep,m,legacy,creating=creating,allow_legacy_records=True) or {})==stale,'Obsolete native records changed during setup')
        authority=m.upgrade_runtime_authority(APP) if exists(APP/'run/alltune2-native-lifecycle.lock') else contextlib.nullcontext()
        with authority:
            need((radio_preflight(APP,ep,m,legacy,creating=creating,allow_legacy_records=True) or {})==stale,'Obsolete native records changed during setup')
            if retire:
                need(observe(LEGACY_AUDIO)==states[LEGACY_AUDIO],
                     'Legacy audio service state changed during setup: '+LEGACY_AUDIO)
                verify_legacy_stop_scope(LEGACY_AUDIO)
            need(verified_global_orphans(Path('/run'),m)==global_stale,
                 'Global native recovery records changed during setup')
            j['phase']='changing-services';journal(m,b,j)
            archive_global_orphans(b,m,global_stale)
            for u in UNITS:
                if states[u]['load']=='loaded':
                    set_active(u,'inactive')
                    set_enabled(u,'disabled')
            if retire:
                report('Verified legacy audio handoff; existing DVSwitch configuration retained.')
                # Recheck immediately before the only legacy service action.
                need(observe(LEGACY_AUDIO)==states[LEGACY_AUDIO],
                     'Legacy audio service state changed during setup: '+LEGACY_AUDIO)
                verify_legacy_stop_scope(LEGACY_AUDIO)
                set_active(LEGACY_AUDIO,'inactive')
                if states[LEGACY_AUDIO]['enabled']=='enabled':set_enabled(LEGACY_AUDIO,'disabled')
            need((radio_preflight(APP,ep,m,creating=creating,allow_legacy_records=True) or {})==stale,'Obsolete native records changed during setup')
            # Re-stage after ingress is stopped, so we never overwrite a
            # private configuration changed during the preparation window.
            stage=b/'staged'
            if release_root!=APP:
                stage_git_update(APP,stage,m,reference=release_root)
            final_source=stage if release_root!=APP else APP
            final=b/'final-configs';stage_config(final,final_source);validate_configs(final_source,final,ep,m)
            ysf_final=m.parse((final/'ysfd/config/ysfd.ini').read_text())
            fcs_id_missing=m.ysfd_initial_missing('fcs','radio_id',ysf_final.get('fcs','radio_id',fallback=''))
            fcs_call=ysf_final.get('identity','callsign',fallback='')
            fcs_call_too_long=not m.provisioning_placeholder(fcs_call) and len(fcs_call)>6
            if release_root!=APP:
                result=prepare_tree(APP,stage,final,m,host,mirror,stale,pre_copied=True)
            else:
                result=prepare_tree(APP,stage,final,m,host,mirror,stale)
            payload_check(stage,m)
            for rel in sorted(m.RELEASE_PAYLOAD):
                if rel.endswith('.php'):cmd('/usr/bin/php','-l',stage/rel)
            check_plan(ep);need((radio_preflight(APP,ep,m,creating=creating,allow_legacy_records=True) or {})==stale,'Obsolete native records changed during setup')
            for p,v in before.items():need(snapshot(p)==v,'System integration changed during setup: '+p.name)
            need(tree_identity(APP)==original_identity and not exists(APP/'.git/index.lock'),'Application Git revision changed during setup')
            j['staged_tree_identity']=tree_identity(stage)
            j['phase']='swapping';journal(m,b,j)
            # Park the verified new tree at its protected exchange path.
            # Before exchange this contains the new tree; afterwards the old.
            os.rename(stage,b/'original');m.fsync_directory(b)
            exchange_trees(APP,b/'original');m.fsync_directory(APP.parent);m.fsync_directory(b)
        for p,v in after.items():publish(m,p,v)
        sc('daemon-reload');cmd('/usr/sbin/visudo','-c');cmd('/usr/sbin/apache2ctl','configtest');cmd('/usr/sbin/logrotate','-d','/etc/logrotate.conf')
        for u in UNITS:need(observe(u)['load']=='not-found','Retired reflector unit unexpectedly present: '+u)
        verify_ready(m,ep)
        j['phase']='activated';journal(m,b,j);release_scoped_apache(m)
        j['phase']='installed';j['retention_policy']=1;j['completed_ns']=time.time_ns();journal(m,b,j)
    except BaseException as error:
        reason=failure_reason(error)
        # The user sees ONE final error from main(), not duplicated diagnostics,
        # success-style messages, or rollback chatter. The root-only log keeps
        # the complete recovery transcript.
        try:
            with log.open('a',encoding='utf-8') as f:f.write('SETUP STOPPED: '+reason+'\n')
        except OSError:pass
        if begun and not committed_on_disk(b,'installed'):
            recovery_output=io.StringIO()
            try:
                with contextlib.redirect_stdout(recovery_output),contextlib.redirect_stderr(recovery_output):
                    rollback(m,b,j)
            except BaseException as recovery_error:
                detail=failure_reason(recovery_error)
                try:
                    with log.open('a',encoding='utf-8') as f:
                        f.write(recovery_output.getvalue()+'\nROLLBACK FAILED: '+detail+'\n')
                except OSError:pass
                raise RuntimeError(reason+'; rollback failed: '+detail+'; protected recovery: '+str(b)) from None
            try:
                with log.open('a',encoding='utf-8') as f:f.write(recovery_output.getvalue())
            except OSError:pass
        # Preflight can fail after creating its private workspace but before
        # recording any transaction. It has not swapped application trees or
        # published system files. An empty recovery point is not a backup:
        # remove it so routine failed retries do not accumulate dead folders.
        # If even a partial journal exists, preserve the workspace untouched
        # for protected recovery instead of assuming nothing was committed.
        if (not begun and b.parent==BACKUPS and b.name.startswith('NATIVE-SETUP-V2-')
                and not exists(b/'journal.json') and b.is_dir() and not b.is_symlink()
                and shutil.rmtree.avoids_symlink_attacks):
            try:
                shutil.rmtree(b)
                m.fsync_directory(BACKUPS)
            except (RuntimeError,OSError,ValueError) as cleanup_error:
                raise RuntimeError(reason+'; unused preparation cleanup failed; '
                                   'inspect '+str(b)) from None
        raise

    # The transaction is now committed. Diagnostics, cleanup or a broken
    # terminal must never undo an otherwise successful installation.
    for p in (b/'configs',b/'final-configs'):
        try:
            if p.exists():shutil.rmtree(p)
        except OSError:pass  # protected staging remains available
    try:
        rotate_setup_backups(m,b,report)
    except (OSError,RuntimeError,ValueError,AttributeError,TypeError) as error:
        try:report('Backup retention skipped: '+type(error).__name__)
        except OSError:pass
    try:
        report('PASS: eight backend configurations, request-scoped reflector inventories and Apache verified.')
        for name,rec in result.items():
            if rec['status'] in ('unavailable','retained','commit-unverified'):report('Host list: '+name+' '+rec['status']+' (last good data retained if present)')
        report('Protected rollback: sudo /usr/bin/python3 -I -B '+str(b/'native_setup.py')+' --rollback')
    except OSError:pass
    # Configuration-only notices belong in protected diagnostics, never at
    # the end of a successful normal install/update.
    try:
        if fcs_id_missing:report('Optional FCS: radio_id not configured.')
        if fcs_call_too_long:report('Optional FCS: callsign exceeds six characters.')
    except OSError:pass  # optional postcommit diagnostics must never turn success into failure
    emit_setup_success()

def no_app_mounts(root):
    # Never move an application that contains a mounted filesystem, including
    # a bind mount on the same device. Decode kernel mountinfo path escapes.
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        fields=line.split();need(len(fields)>=6,'Cannot verify mounted filesystems')
        path=Path(re.sub(r'\\([0-7]{3})',lambda m:chr(int(m[1],8)),fields[4]))
        need(path!=root and root not in path.parents,'Mounted filesystem inside application: '+str(path))


def uninstall_records(root,m,host,work,*,system_root=Path('/')):
    # Only exact AllTune2-managed integration paths, never glob deletion.
    # Generate standard records using existing setup policy; no files written.
    defaults=system_changes(root,m,None,False,system_root=work/'unused-system')
    default_by_rel={p.relative_to(work/'unused-system'):r for p,r in defaults.items()}
    paths=set(m.RELEASE_SYSTEM)|{'etc/apache2/conf-enabled/alltune2-security.conf','etc/apache2/conf-enabled/alltune2-polling.conf','etc/cron.d/alltune2-hosts'}
    out={}
    def meaningful(data):return [line.strip() for line in data.decode('utf-8').splitlines() if line.strip() and not line.lstrip().startswith('#')]
    for rel in sorted(paths):
        p=system_root/rel
        if not exists(p):continue
        m.protected_dir(p.parent);rec=snapshot(p);expected=default_by_rel.get(Path(rel))
        if rel=='etc/systemd/system/alltune2-reflector@.service':
            need(rec==verified_legacy_unit_template(p),'Modified legacy reflector template; uninstall withheld')
        elif rel=='etc/cron.d/alltune2-hosts':
            need(host.read_schedule(schedule=p,app=root) is not None,'Unknown host schedule')
        elif '/conf-enabled/' in rel:
            need(rec.get('link')=='../conf-available/'+p.name,'Customized Apache link requires review: '+p.name)
        elif p.name=='alltune2-polling.conf':
            # A previous installation may share this filter with Cockpit or
            # AllStar View. Preserve it if its content is not exclusively ours.
            if 'data' not in rec or expected is None or meaningful(base64.b64decode(rec['data']))!=meaningful(base64.b64decode(expected['data'])):continue
        elif '/sudoers.d/' in rel:
            if expected is None:
                legacy={'alltune2-mmdvm-bridge':'/usr/bin/systemctl start mmdvm_bridge.service','alltune2-ysfgateway':'/usr/bin/systemctl start ysfgateway.service, /usr/bin/systemctl stop ysfgateway.service','alltune2-asterisk-service':'/usr/bin/systemctl restart asterisk.service'}
                need(p.name in legacy,'Unknown legacy sudoers file');expected=record_file(('www-data ALL=(root) NOPASSWD: '+legacy[p.name]+'\n').encode(),0o440)
            need('data' in rec and meaningful(base64.b64decode(rec['data']))==meaningful(base64.b64decode(expected['data'])),'Customized sudoers file requires review: '+p.name)
        elif '/logrotate.d/' in rel:
            need('data' in rec,'Unexpected logrotate file')
            kind=p.name.removeprefix('alltune2-')
            if kind=='dstard':
                data=base64.b64decode(rec['data'])
                need(data in (dstard_logrotate_policy(root),*dstard_prior_logrotate_policies(root)),
                     'Customized D-Star logrotate rule requires manual review; uninstall withheld')
            else:
                lines=meaningful(base64.b64decode(rec['data']));need(len(lines)>=3 and lines[0].endswith('{') and lines[-1]=='}','Customized logrotate file requires review: '+p.name)
                allowed={str(root/'logs'/f'{kind}.log')}
                logs=set(lines[0][:-1].split());need(bool(logs) and logs<=allowed,'Non-AllTune2 logrotate path: '+p.name)
                need(not any(re.search(r'\b(?:prerotate|postrotate|firstaction|lastaction|preremove|include|olddir)\b',line) for line in lines[1:-1]),'Customized logrotate action requires review: '+p.name)
        else:
            need(rec==expected,'Customized system integration requires review: '+p.name)
        out[str(p)]=rec
    # If the polling config is shared or unknown, leave its enabled link as well.
    poll=str(system_root/'etc/apache2/conf-available/alltune2-polling.conf')
    if poll not in out:out.pop(str(system_root/'etc/apache2/conf-enabled/alltune2-polling.conf'),None)
    return out


def archive_digest(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def uninstall_tar(backup,root,mode):
    # Tar's comparison differences are written to stdout, not necessarily
    # stderr. Retain both privately rather than hiding the reason for failure.
    a=backup/'application.tar'
    args=['/bin/tar','--acls','--xattrs','--numeric-owner',mode,str(a),'-C',str(root)]
    if mode=='-cpf':args.append('.')
    try:
        result=subprocess.run(args,capture_output=True,timeout=300,check=False,
                              env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C','HOME':'/root'})
    except subprocess.TimeoutExpired as exc:
        output=(exc.stdout or b'')+b'\n'+(exc.stderr or b'');reason='timed out'
    else:
        if result.returncode==0:return
        output=result.stdout+b'\n'+result.stderr;reason='exit '+str(result.returncode)
    with tempfile.NamedTemporaryFile(prefix='archive-failure-',suffix='.log',dir=backup,delete=False) as f:
        f.write(output);f.flush();os.fsync(f.fileno());detail=f.name
    raise RuntimeError('Uninstall archive '+('creation' if mode=='-cpf' else 'comparison')+
                       ' failed ('+reason+'); protected details: '+detail)


def verify_uninstall_archive(backup,root,j):
    a=backup/'application.tar'
    need(a.is_file() and a.resolve()==a and archive_digest(a)==j.get('application_sha256'),'Uninstall archive checksum mismatch')
    uninstall_tar(backup,root,'-df')


def verify_uninstall_recovery_archive(b,j):
    # The durable journal can precede an interrupted archive operation. The
    # original complete directory has not been deleted or copied over. Its
    # device, inode and Git HEAD must already match verify_recovery_tree().
    # Old journals and successfully archived trees retain strict verification.
    if j.get('uninstall_archive_pending') is True:
        need(j['phase'] in ('swapping','recovering','restoring-uninstall'),
             'Unexpected incomplete uninstall archive state')
        return
    verify_uninstall_archive(b,b/'original',j)


def protect_uninstall_tree(m,b,j):
    # Isolate the original by same-filesystem rename BEFORE archiving. Live
    # path log writers/rotation must not invalidate a backup of private data.
    # No file is deleted or excluded; the exact original remains recoverable
    # even if tar fails or power is lost before the archive is complete.
    need(tree_identity(APP)==j['original_tree_identity'] and not exists(APP/'.git/index.lock'),
         'Application Git revision changed during uninstall')
    j['phase']='swapping';j['uninstall_archive_pending']=True;journal(m,b,j)
    original=b/'original'
    os.rename(APP,original);m.fsync_directory(APP.parent);m.fsync_directory(b)
    a=b/'application.tar';uninstall_tar(b,original,'-cpf')
    with a.open('rb') as f:os.fsync(f.fileno())
    j['application_sha256']=archive_digest(a)
    verify_uninstall_archive(b,original,j)
    m.atomic_bytes(b/'application.tar.sha256',(j['application_sha256']+'  application.tar\n').encode(),0o600,0,0)
    j['uninstall_archive_pending']=False;journal(m,b,j)


def uninstall(m,host):
    m.protected_dir(APP);m.protected_dir(APP.parent);m.protected_file(APP/'config.ini')
    require_no_pending(m)
    need(not exists(APP/'.git/index.lock'),'Git operation in progress')
    no_app_mounts(APP)
    payload_check(APP,m)
    # Reuse the same preflight and recovery mechanisms as normal setup.
    cmd('/usr/sbin/visudo','-c');cmd('/usr/sbin/apache2ctl','configtest');m.validate_apache_modules(cmd('/usr/sbin/apache2ctl','-M'))
    cmd('/usr/sbin/logrotate','-d','/etc/logrotate.conf')
    states={u:observe(u) for u in (APACHE,*UNITS)}
    need(states[APACHE]['load']=='loaded' and states[APACHE]['active']=='active' and states[APACHE]['pid']>0,
         'Shared Apache must already be active for non-disruptive uninstall')
    # Normally all four are absent; also permit a verified legacy installation
    # to uninstall safely without deleting customized operator services.
    preflight_reflector_unit_ownership(states)
    print('This will uninstall AllTune2 and its managed integration. Private data will be backed up. ASL3, DVSwitch and Cockpit will be preserved.',flush=True)
    try:confirm=input('Type UNINSTALL to proceed: ')
    except EOFError:confirm=''
    if confirm!='UNINSTALL':print('Uninstall cancelled; no changes made.');return
    BACKUPS.mkdir(mode=0o700,parents=True,exist_ok=True);m.protected_dir(BACKUPS)
    need(APP.stat().st_dev==BACKUPS.stat().st_dev,'Application and backup must be on the same filesystem')
    check_disk_budget(APP,BACKUPS)
    original_identity=tree_identity(APP)
    b=Path(tempfile.mkdtemp(prefix='NATIVE-UNINSTALL-V2-',dir=BACKUPS))
    # Existing installations must have an established endpoint. Uninstall does
    # not create, remove or edit an Asterisk node, or query any online service.
    ep=plan_endpoint(APP,b,argparse.Namespace(),m)
    need(ep['action']=='reuse-existing','Existing private audio endpoint not verified')
    radio_preflight(APP,ep,m)
    before=uninstall_records(APP,m,host,b)
    for name,p in (('native_setup.py',HERE/'native_setup.py'),('migrator.py',APP/'bin/alltune2-backend-config-migrate.py')):m.atomic_bytes(b/name,p.read_bytes(),0o600,0,0)
    j=dict(format=2,ingress_mode='scoped-reload',original_tree_identity=original_identity,operation='uninstall',phase='prepared',endpoint=ep,services={u:stable(s) for u,s in states.items()},system_before=before,system_after={p:None for p in before},rpt_changed=False)
    journal(m,b,j)
    print('Protected recovery directory: '+str(b),flush=True)
    print('Recovery: sudo /usr/bin/python3 -I -B '+str(b/'native_setup.py')+' --rollback',flush=True)
    try:
        fence(m);scoped_apache_reload(m,fenced=True);no_detached_worker(APP)
        with m.config_authority(APP):
            check_plan(ep);radio_preflight(APP,ep,m);no_app_mounts(APP)
            need(not exists(APP/'.git/index.lock'),'Git operation in progress')
            for name,rec in before.items():need(snapshot(Path(name))==rec,'System integration changed: '+Path(name).name)
            j['phase']='changing-services';journal(m,b,j)
            for u in UNITS:
                if states[u]['load']=='loaded':
                    set_active(u,'inactive');set_enabled(u,'disabled')
            radio_preflight(APP,ep,m)
            # Keep the intact original in protected recovery before making its
            # independent archive. Integration remains untouched until verified.
            for name,rec in before.items():need(snapshot(Path(name))==rec,'System integration changed: '+Path(name).name)
            protect_uninstall_tree(m,b,j)
        # Remove links and cron before their targets; never change shared sites.
        for name in sorted(before,key=lambda s:('/conf-enabled/' not in s and '/cron.d/' not in s,s)):
            p=Path(name);need(snapshot(p)==before[name],'System integration changed: '+p.name);publish(m,p,None)
        sc('daemon-reload')
        cmd('/usr/sbin/visudo','-c');cmd('/usr/sbin/logrotate','-d','/etc/logrotate.conf')
        for u in UNITS:need(observe(u)['load']=='not-found','Reflector service remains installed: '+u)
        need(not exists(APP) and all(not exists(Path(p)) for p in before),'Uninstall verification failed')
        j['phase']='activated';journal(m,b,j);release_scoped_apache(m)
        j['phase']='uninstalled';journal(m,b,j)
    except BaseException:
        if not committed_on_disk(b,'uninstalled'):
            try:rollback(m,b,j)
            except BaseException as e:print('Recovery stopped; retain fence and protected directory:',b,'(',str(e) if type(e) is RuntimeError else type(e).__name__,')',file=sys.stderr)
        raise
    print('AllTune2 uninstalled successfully. Private data and recovery files retained in '+str(b),flush=True)
    print('ASL3, its private audio node, DVSwitch, shared packages and Cockpit were not removed or reconfigured.',flush=True)


def main():
    os.umask(0o077);need(os.geteuid()==0,'Run as root')
    signal.signal(signal.SIGTERM,interrupted)
    signal.signal(signal.SIGHUP,interrupted)
    p=argparse.ArgumentParser(description='AllTune2 native installer');p.add_argument('--host-mirror');p.add_argument('--update',action='store_true');p.add_argument('--retire-legacy',action='store_true');p.add_argument('--uninstall',action='store_true');p.add_argument('--rollback',action='store_true');p.add_argument('--check-payload',action='store_true');p.add_argument('--check-recovery',action='store_true',help=argparse.SUPPRESS);p.add_argument('--preflight-packages',action='store_true',help=argparse.SUPPRESS);args=p.parse_args()
    if args.uninstall:need(sys.argv[1:]==['--uninstall'],'Unexpected uninstall arguments')
    need(not (args.update and (args.uninstall or args.rollback or args.check_payload)), 'Unexpected update arguments')
    if args.rollback:
        need(HERE.parent==BACKUPS and HERE.name.startswith(('NATIVE-SETUP-','NATIVE-UNINSTALL-')),'Use the protected rollback script');m=load('migrator',HERE/'migrator.py');m.protected_dir(HERE);m.protected_file(HERE/'journal.json')
        with maintenance():rollback(m,HERE,json.loads((HERE/'journal.json').read_text()))
    else:
        bootstrap=args.update and HERE!=APP/'install'
        root=HERE.parent if args.check_payload or bootstrap else APP
        if bootstrap:
            need(root.is_relative_to(BACKUPS) and root!=BACKUPS and HERE==root/'install',
                 'Use a protected Git checkout under /var/backups/alltune2 for historical update bootstrap')
            for directory in (HERE,root,*[p for p in root.parents if p.is_relative_to(BACKUPS)]):
                st=directory.lstat();need(stat.S_ISDIR(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022 and directory.resolve()==directory,'Unsafe protected update checkout')
        m=load('migrator',root/'bin/alltune2-backend-config-migrate.py')
        if args.check_payload:payload_check(root,m);print('PASS: eight native backends, 16 ELF executables and release inventory');return
        need(HERE==APP/'install' or bootstrap,'Run the normal installed setup script');sys.path.insert(0,str(root/'bin'));host=load('host_lists',root/'bin/alltune2-host-lists.py')
        with maintenance():
            if args.check_recovery:recover_prior_setup_if_safe(m)
            elif args.preflight_packages:
                if args.update:
                    if bootstrap:validate_git_layout(root,m)
                    run_git_update(m,args,reference=root if bootstrap else None,preflight_only=True)
                else:package_preflight(m,args)
            elif args.uninstall:uninstall(m,host)
            elif args.update:
                if bootstrap:validate_git_layout(root,m)
                run_git_update(m,args,reference=root if bootstrap else None)
            else:setup(m,host,args)

if __name__=='__main__':
    try:main()
    except KeyboardInterrupt:
        raise SystemExit('SETUP STOPPED: interrupted by operator') from None
    except (Exception,SystemExit) as e:
        if isinstance(e,SystemExit):raise
        raise SystemExit('SETUP STOPPED: '+failure_reason(e)) from None
