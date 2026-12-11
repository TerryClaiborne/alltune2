#!/usr/bin/env python3
"""Normal native setup on ASL3. Stage first; protect the complete old tree.
No RF operations, no bridge INI edits, no runtime API changes.
"""
import argparse, base64, contextlib, fcntl, grp, hashlib, importlib.util, json
import io, os, pwd, re, secrets, shutil, stat, struct, subprocess, sys, tempfile, time
from pathlib import Path

APP=Path('/var/www/html/alltune2')
BACKUPS=Path('/var/backups/alltune2')
RPT=Path('/etc/asterisk/rpt.conf')
AST='/usr/sbin/asterisk'
FENCE=Path('/etc/apache2/conf-enabled/zzzz-alltune2-install-fence.conf')
APACHE='apache2.service'
KINDS=('p25d','nxdnd','ysfd','dstard')
UNITS=tuple('alltune2-reflector@'+k+'.service' for k in KINDS)
LEGACY=('mmdvm_bridge.service','analog_bridge.service','md380-emu.service','ysfgateway.service')
HERE=Path(__file__).resolve().parent
OLD=('bmtd','tgifd','ipsc3d','m17d')

def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    mod=importlib.util.module_from_spec(spec);sys.modules[name]=mod;spec.loader.exec_module(mod);return mod

def need(ok,message):
    if not ok:raise RuntimeError(message)

def exists(p):return os.path.lexists(p)
def sha(data):return hashlib.sha256(data).hexdigest()
def cmd(*args,timeout=60):
    r=subprocess.run(list(map(str,args)),text=True,capture_output=True,timeout=timeout,check=False,
                     env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C','HOME':'/root','PYTHONDONTWRITEBYTECODE':'1'})
    need(r.returncode==0,'Command failed: '+Path(args[0]).name+' '+(str(args[1]) if len(args)>1 else ''))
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
    args=['/bin/bash','-c','source "$1"; shift; private_audio_plan "$@"','setup',root/'bin/alltune2-private-link.sh','plan',RPT,'--installer-plan',work/'rpt.candidate']
    values=m.flat_values((root/'config.ini').read_text()) if (root/'config.ini').exists() else {}
    for key,opt in [('MYNODE','--main'),('DVSWITCH_NODE','--private')]:
        if str(values.get(key,'')).isdigit():args.extend([opt,values[key]])
    if options.create_private:
        need(not str(values.get('DVSWITCH_NODE','')).isdigit(),'Existing configured private node cannot be replaced automatically')
        n,l,p=options.create_private;args.extend(['--create','--private',n,'--listen',l,'--peer',p])
    elif not str(values.get('DVSWITCH_NODE','')).isdigit():
        args.append('--auto-create')
    try:ep=json.loads(cmd(*args))
    except RuntimeError:raise RuntimeError('ASL3 private audio discovery failed. Use --plan-native-asterisk to inspect the topology; a new node requires --create-private NODE BACKEND_PORT ASTERISK_PORT.') from None
    need(ep['action'] in ('reuse-existing','propose-new'),'Invalid endpoint plan')
    return ep

def ep_tuple(ep):return ep['main'],ep['private'],ep['backend_listen'],ep['asterisk_listen']

def check_plan(ep):
    for name,digest in ep['source_hashes'].items():
        p=Path(name);need(p.resolve()==p and p.is_file() and sha(p.read_bytes())==digest,'ASL configuration changed during setup')

def links_idle(root,nodes):
    for node in nodes:cmd('/bin/bash','-c','source "$1"; private_node_idle_verified "$2" "$3"','setup',root/'bin/alltune2-private-link.sh',AST,node)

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


def legacy_marker_paths(root,records):
    return tuple(root/'run'/name for name in records)


def discard_staged_legacy_bmtd(stage,m,records):
    if not records:return
    need(legacy_bmtd_records(stage,m)==records,'Staged legacy BMTD record differs from verified original')
    for p in legacy_marker_paths(stage,records):p.unlink()
    m.fsync_directory(stage/'run')


def radio_preflight(root,ep,m,legacy=None,*,creating=False,allow_legacy_records=False):
    links_idle(root,ep['local_nodes']);m.radio_native_absent()
    roots=(root,) if (root/'run').exists() else ()
    records=legacy_bmtd_records(root,m) if allow_legacy_records and not creating else {}
    m.radio_markers_clear(roots,Path('/run'),legacy_local=legacy_marker_paths(root,records),upgrade_runtime=allow_legacy_records)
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
            elif kind=='ysfd':c[sec].update(protocol='ysf',target='12345',port='42000');c.remove_section('fcs')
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

def prepare_tree(root,stage,configs,m,host,mirror):
    # cp -a preserves Git, user data, original modes, ACLs, xattrs and symlinks
    # without following them. The original tree is retained by atomic rename.
    for rel in ('data','logs','run','run/status-cache'):
        p=root/rel
        if exists(p):need(p.is_dir() and p.resolve()==p,'Unsafe runtime directory: '+rel)
    if exists(root/'run'):m.upgrade_runtime_dir(root/'run')
    cmd('/bin/cp','-a','--reflink=auto','--',root,stage,timeout=240)
    m.protected_dir(stage);os.chmod(stage,0o755)
    uid=pwd.getpwnam('www-data').pw_uid;gid=grp.getgrnam('www-data').gr_gid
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
    result=host.refresh_application(stage,mirror=mirror)
    migrate_private_host_paths(stage,m,host,gid)
    for rel in sorted(m.RELEASE_HOSTS):
        p=stage/rel
        if exists(p):
            m.protected_file(p);os.chown(p,0,gid);os.chmod(p,0o640)
    return result

def system_changes(root,m,host_schedule,retire,*,system_root=Path('/')):
    out={}
    def system(path):return system_root / str(path).lstrip('/')
    def put(path,data,mode=0o644):out[path if isinstance(path,Path) else system(path)]=record_file(data,mode)
    put('/etc/systemd/system/alltune2-reflector@.service',(root/'install/systemd/alltune2-reflector@.service').read_bytes())
    put('/etc/apache2/conf-available/alltune2-security.conf',(root/'install/apache/alltune2-security.conf').read_bytes())
    out[system('/etc/apache2/conf-enabled/alltune2-security.conf')]=dict(link='../conf-available/alltune2-security.conf',uid=0,gid=0)
    polling=system('/etc/apache2/conf-available/alltune2-polling.conf')
    if not exists(polling):put(polling,b'# AllTune2 polling marker\nSetEnvIf Request_URI "^/alltune2/(api/status\\.php|public/alltune2_ribbon_bar\\.php)$" dontlog_app_polling=1\n')
    link=system('/etc/apache2/conf-enabled/alltune2-polling.conf')
    if not exists(link):out[link]=dict(link='../conf-available/alltune2-polling.conf',uid=0,gid=0)
    # Preserve existing custom access-log directives; only ordinary default
    # CustomLog lines acquire the existing shared polling marker.
    for p in {system('/etc/apache2/sites-available/000-default.conf'),system('/etc/apache2/sites-available/default-ssl.conf'),*(x.resolve() for x in system('/etc/apache2/sites-enabled').glob('*.conf'))}:
        if not p.exists():continue
        need(p.parent in (system('/etc/apache2/sites-available'),system('/etc/apache2/sites-enabled')),'Unexpected Apache site target')
        before=snapshot(p);need(before and 'data' in before,'Unexpected Apache site file')
        text=base64.b64decode(before['data']).decode()
        new=re.sub(r'(?m)^(\s*)CustomLog\s+\$\{APACHE_LOG_DIR\}/access\.log\s+combined[ \t]*$',lambda m: m[1]+"CustomLog ${APACHE_LOG_DIR}/access.log combined \"expr=!(reqenv('dontlog_app_polling') == '1' || (reqenv('dontlog_app_polling_200') == '1' && %{REQUEST_STATUS} == 200))\"",text)
        if new!=text:out[p]=record_file(new.encode(),before['mode'],before['uid'],before['gid'])
    rules={'asterisk':'/usr/sbin/asterisk','asterisk-service':'/usr/bin/systemctl restart asterisk.service','bmtd':str(APP/'bmtd/alltune2-bmtd-helper.sh')+' *','tgifd':str(APP/'tgif/alltune2-tgifd-helper.sh')+' *','m17d':str(APP/'m17d/alltune2-m17d-helper.sh')+' *','ipsc3d':str(APP/'ipsc3/alltune2-ipsc3d-helper.sh')+' *'}
    for name,rule in rules.items():
        p=system('/etc/sudoers.d/alltune2-'+name);data=('www-data ALL=(root) NOPASSWD: '+rule+'\n').encode()
        if exists(p):need(data.strip() in read_regular(p).splitlines(),'Customized sudoers rule requires review: '+p.name)
        else:put(p,data,0o440)
    put('/etc/sudoers.d/alltune2-native-reflectors',(root/'install/sudoers/alltune2-native-reflectors').read_bytes(),0o440)
    if retire:
        for name,rule in [('mmdvm-bridge','/usr/bin/systemctl start mmdvm_bridge.service'),('ysfgateway','/usr/bin/systemctl start ysfgateway.service, /usr/bin/systemctl stop ysfgateway.service')]:
            p=system('/etc/sudoers.d/alltune2-'+name)
            if exists(p):
                lines=[l.strip() for l in p.read_text().splitlines() if l.strip() and not l.lstrip().startswith('#')]
                need(lines==['www-data ALL=(root) NOPASSWD: '+rule],'Customized legacy grant requires review: '+p.name);out[p]=None
    for kind in (*OLD,*KINDS):
        p=system('/etc/logrotate.d/alltune2-'+kind)
        if not exists(p):
            path=str(APP/'logs'/f'{kind}.log')+(' '+str(APP/'logs/dstard-events.log') if kind=='dstard' else '');put(p,(path+' {\n    daily\n    rotate 1\n    missingok\n    notifempty\n    nocompress\n    copytruncate\n    su root root\n}\n').encode())
    # The existing daily authorization is retained; a missing cron entry is
    # installed only with the same authorized mirror/local-only semantics.
    if host_schedule is not None:out[system('/etc/cron.d/alltune2-hosts')]=record_file(host_schedule)
    return out

@contextlib.contextmanager
def maintenance():
    p=Path('/run/lock/alltune2-maintenance.lock');fd=os.open(p,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        st=os.fstat(fd);need(st.st_uid==0 and stat.S_ISREG(st.st_mode) and st.st_nlink==1 and not st.st_mode&0o022 and os.path.samestat(st,p.lstat()),'Invalid maintenance lock')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);yield
    finally:os.close(fd)

def journal(m,b,j):m.atomic_bytes(b/'journal.json',(json.dumps(j,indent=2,sort_keys=True)+'\n').encode(),0o600,0,0)

def fence_data(m):
    # Setup already requires a fully stopped shared Apache service before
    # mutation. Block new requests briefly while old workers finish, rather
    # than let unrelated new long-lived requests enter during the drain.
    return m.ingress_fence_bytes((APP,),('/alltune2',))+b'''<LocationMatch "^/">
    <If "true">
        AuthMerging And
        Require all denied
    </If>
</LocationMatch>
'''

def fence(m):
    data=fence_data(m)
    if exists(FENCE):need(snapshot(FENCE)==record_file(data),'Unknown installation fence')
    else:m.atomic_bytes(FENCE,data,0o644,0,0)
    cmd('/usr/sbin/apache2ctl','configtest')

def unfence(m):
    if exists(FENCE):need(snapshot(FENCE)==record_file(fence_data(m)),'Unknown installation fence');FENCE.unlink();m.fsync_directory(FENCE.parent)
    cmd('/usr/sbin/apache2ctl','configtest')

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
    grants=[('/usr/sbin/asterisk','-rx','core show version'),('/usr/bin/systemctl','restart','asterisk.service')]
    for kind,relative in (('bmtd','bmtd'),('tgifd','tgif'),('m17d','m17d'),('ipsc3d','ipsc3')):
        grants.append((str(root/relative/f'alltune2-{kind}-helper.sh'),'status'))
    for kind in KINDS:
        request=('/usr/bin/python3','-I',str(root/'bin/alltune2-reflector-request.py'),kind)
        grants.extend([request+('inventory',),request+('stop',),request+('preflight','101'),request+('connect','101')])
    for grant in grants:
        try:cmd(*prefix,'/usr/bin/sudo','-n','-l','--',*grant)
        except RuntimeError:raise RuntimeError('Required www-data sudoers authorization missing: '+' '.join(grant)) from None

def verify_ready(m,ep):
    verify_web_access(m,APP)
    m.radio_idle_observation((APP,),APP/'bin/alltune2-private-link.sh',RPT,*ep_tuple(ep))
    manager=m.SystemdServices()
    for u in UNITS:manager.ready(u,APP)
    php=r'''require $argv[1].'/app/Support/LifecycleAuthority.php';require $argv[1].'/app/Support/ReflectorNative.php';if(!\App\Support\LifecycleAuthority::acquire(10))exit(2);try{foreach(['P25Native','NxdnNative','YsfNative','DstarNative'] as $n){$c='App\\Support\\'.$n;$x=$c::run('inventory');if(!$c::validInventory($x)||$x['active']||$x['recovery_pending'])exit(3);}}finally{\App\Support\LifecycleAuthority::release();}'''
    cmd('/usr/sbin/runuser','-u','www-data','--','/usr/bin/php','-r',php,APP,timeout=45)
    d=json.loads(cmd('/usr/sbin/runuser','-u','www-data','--','/usr/bin/sudo','-n',APP/'bmtd/alltune2-bmtd-helper.sh','lifecycle-inventory'))
    fields={'BM':'bmtd_running','TGIF':'tgif_running','IPSC3':'ipsc3d_running','M17':'running'}
    need(set(d)==set(fields) and all(d[k].get('ok') is True and all(d[k].get(x) is False for x in ('active','recovery_pending',f)) for k,f in fields.items()),'Established native inventories unverified')

def rollback(m,b,j):
    if j['phase']=='restored':return
    uninstalling=j.get('operation')=='uninstall'
    if uninstalling and exists(b/'original'):
        need(not exists(APP),'A new application exists; refusing to overwrite it during uninstall recovery')
        verify_uninstall_archive(b,b/'original',j)
    if uninstalling and j['phase']=='uninstalled':need(exists(b/'original'),'Uninstall recovery tree missing')
    if uninstalling and j['phase']=='restoring-uninstall' and not exists(b/'original'):
        # Recovery can itself be interrupted after moving the protected tree
        # back. Only resume on that exact directory, never a new checkout.
        m.protected_dir(APP)
        st=APP.stat()
        need([st.st_dev,st.st_ino]==j.get('restore_tree_identity'),'Restored application identity changed; refusing recovery')
    if j['phase']=='prepared':
        # No radio service or application changes have started.
        recover_prepared_ingress(m,j['services'][APACHE])
        j['phase']='restored';journal(m,b,j);return
    for name,before in j['system_before'].items():
        p=Path(name);need(snapshot(p) in (before,j['system_after'][name]),'System integration changed since setup: '+p.name)
    fence(m);m.SystemdServices().drain_ingress();no_detached_worker(APP)
    # Only stop services after observing idle and absence of native processes.
    root=APP if exists(APP) else b/'original'
    nodes=list(j['endpoint']['local_nodes'])
    if j.get('rpt_changed') and sha(RPT.read_bytes())==j['endpoint']['candidate_sha256']:nodes.append(j['endpoint']['private'])
    m.radio_native_absent();links_idle(root,nodes)
    if (root/'run').exists():
        records={}
        if not uninstalling and j.get('legacy_bmtd_records') and (not exists(b/'original') or root==b/'original'):
            records=legacy_bmtd_records(root,m)
            need(records==j['legacy_bmtd_records'],'Original legacy BMTD records changed; recovery withheld')
        m.radio_markers_clear((root,),Path('/run'),legacy_local=legacy_marker_paths(root,records),upgrade_runtime=not uninstalling)
    for u in UNITS:
        s=observe(u)
        if s['load']=='loaded':
            set_active(u,'inactive')
            if s['enabled']=='enabled':set_enabled(u,'disabled')
    for name,before in j['system_before'].items():
        p=Path(name);need(snapshot(p) in (before,j['system_after'][name]),'System integration changed since setup: '+p.name)
    if exists(b/'original'):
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
    if j.get('rpt_changed'):
        need(sha(RPT.read_bytes()) in (j['endpoint']['rpt_sha256'],j['endpoint']['candidate_sha256']),'Asterisk configuration changed since setup')
        original=base64.b64decode(j['rpt_before']['data']);s=j['rpt_before']
        m.atomic_bytes(RPT,original,s['mode'],s['uid'],s['gid']);sc('restart','asterisk.service')
    for u in (UNITS if uninstalling else (*LEGACY,*UNITS)):
        prior=j['services'][u];cur=observe(u)
        if prior['load']=='loaded':
            if prior['enabled'] in ('enabled','disabled'):set_enabled(u,prior['enabled'])
            set_active(u,prior['active'])
        else:need(cur['load']=='not-found','Previously absent service remains installed: '+u)
    if uninstalling:
        for u in UNITS:
            if j['services'][u]['active']=='active':m.SystemdServices().ready(u,APP)
        cmd('/usr/sbin/logrotate','-d','/etc/logrotate.conf')
    cmd('/usr/sbin/visudo','-c');unfence(m)
    if j['services'][APACHE]['active']=='active':
        set_active(APACHE,'active')
        if uninstalling:m.SystemdServices().ready(APACHE,APP)
    for u,prior in j['services'].items():need(stable(observe(u))==prior,'Service restoration not verified: '+u)
    j['phase']='restored';journal(m,b,j)
    print('Previous application and integration restored. Backup retained:',b,flush=True)

def setup(m,host,options):
    m.protected_dir(APP);m.protected_dir(APP.parent)
    BACKUPS.mkdir(mode=0o700,parents=True,exist_ok=True);m.protected_dir(BACKUPS)
    need(APP.stat().st_dev==BACKUPS.stat().st_dev,'Application and protected backup must be on the same filesystem')
    need(not exists(FENCE),'Previous installation fence remains; resolve recovery first')
    payload_check(APP,m)
    for rel in m.RELEASE_PAYLOAD:
        if rel not in ('data/favorites.example.txt','logs/.gitkeep'):m.protected_file(APP/rel)
    need(not exists(APP/'.git/index.lock'),'Git operation in progress')
    # Validate the runtime linker on this host before changing services.
    arch=os.uname().machine
    names={'aarch64':('bmtd/bin/bmtd','tgif/bin/tgifd','ipsc3/bin/ipsc3d-arm64','m17d/bin/m17d-arm64',*(f'{k}/bin/{k}-arm64' for k in KINDS)), 'x86_64':('bmtd/bin/bmtdamd','tgif/bin/tgifdamd','ipsc3/bin/ipsc3d-amd64','m17d/bin/m17amd64',*(f'{k}/bin/{k}-amd64' for k in KINDS))}
    need(arch in names,'Unsupported CPU architecture')
    for rel in names[arch]:
        r=subprocess.run(['/usr/bin/ldd',str(APP/rel)],capture_output=True,text=True,timeout=15,check=False,env={'PATH':'/usr/bin:/bin','LC_ALL':'C'})
        need('not found' not in r.stdout+r.stderr and (r.returncode==0 or 'not a dynamic executable' in r.stderr),'Runtime library check failed: '+rel)
    cmd('/usr/sbin/visudo','-c');cmd('/usr/sbin/apache2ctl','configtest');m.validate_apache_modules(cmd('/usr/sbin/apache2ctl','-M'))
    need(observe('asterisk.service')['active']=='active','Asterisk is not active')
    need(observe('cron.service')['active']=='active','Cron is not active; enable/start cron before setup')
    states={u:observe(u) for u in (APACHE,*UNITS,*LEGACY)}
    need(states[APACHE]['active'] in ('active','inactive') and all(s['active'] in ('active','inactive') for s in states.values()),'Failed service requires review before setup')
    b=Path(tempfile.mkdtemp(prefix='NATIVE-SETUP-',dir=BACKUPS))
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
    stage_reports=[]
    def stage_config(destination):
        output=io.StringIO()
        try:
            with contextlib.redirect_stdout(output):
                m.stage_known_configs(APP,destination,verified_endpoint=ep)
        finally:
            if output.getvalue():
                report(output.getvalue())
                raw=output.getvalue().lstrip()
                if raw.startswith('{'):stage_reports.append(json.JSONDecoder().raw_decode(raw)[0])
    report('Protected setup directory: '+str(b))
    j=None;begun=False
    try:
        ep=plan_endpoint(APP,b,options,m);creating=ep['action']=='propose-new'
        active_legacy=[u for u in LEGACY if states[u]['active']=='active'];retire=options.retire_legacy
        if active_legacy or any(states[u]['enabled']=='enabled' for u in LEGACY):
            # The normal git-pull upgrade of an existing four-backend AllTune2
            # installation authorizes moving its configured private audio path.
            # A fresh checkout alongside a separately managed DVSwitch system
            # still needs explicit --retire-legacy. Socket ownership and idle
            # checks below remain mandatory in either case.
            if not retire and (APP/'config.ini').is_file() and all((APP/m.BACKENDS[k]).is_file() for k in OLD):
                previous=m.flat_values((APP/'config.ini').read_text())
                retire=(previous.get('MYNODE')==ep['main'] and previous.get('DVSWITCH_NODE')==ep['private'] and not creating)
                if retire:report('Existing AllTune2 upgrade: verified private endpoint selected for legacy handoff.')
            need(retire and not creating and len(ep['local_nodes'])==2 and states['analog_bridge.service']['active']=='active','Legacy bridge services still installed or active. Explicit --retire-legacy and verified exclusive endpoint ownership are required.')
            legacy=states['analog_bridge.service']
        else:legacy=None
        if creating:
            need(len(ep['local_nodes'])==1,'Creation requires exactly one existing local node')
            need(sha((b/'rpt.candidate').read_bytes())==ep['candidate_sha256'],'Invalid Asterisk proposal')
        stale=radio_preflight(APP,ep,m,legacy,creating=creating,allow_legacy_records=True) or {}
        if stale:report('Verified obsolete local BMTD records; retain in protected original and omit from upgraded tree.')
        cfg=b/'configs';stage_config(cfg)
        validate_configs(APP,cfg,ep,m)
        mirror=host.mirror_base(options.host_mirror) if options.host_mirror else host.configured_mirror(app=APP)
        current=host.read_schedule(app=APP)
        schedule=None
        if current is None or options.host_mirror:
            minute,hour=current[:2] if current else (secrets.randbelow(60),secrets.randbelow(24))
            schedule=(host.HOST_SCHEDULE_MARKER+'\n'+f'{minute} {hour} * * * root /usr/bin/python3 -B {APP}/bin/alltune2-host-lists.py'+(' --mirror '+mirror if mirror else '')+' --quiet\n').encode('ascii')
        after=system_changes(APP,m,schedule,retire);before={p:snapshot(p) for p in after}
        for name in ('native_setup.py','migrator.py'):
            p=HERE/'native_setup.py' if name=='native_setup.py' else APP/'bin/alltune2-backend-config-migrate.py';m.atomic_bytes(b/name,p.read_bytes(),0o600,0,0)
        j=dict(format=1,phase='prepared',endpoint=ep,services={u:stable(s) for u,s in states.items()},system_before={str(p):v for p,v in before.items()},system_after={str(p):v for p,v in after.items()},rpt_changed=False,legacy_bmtd_records=stale)
        if creating:
            s=RPT.lstat();need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and RPT.resolve()==RPT and not s.st_mode&0o002 and not os.listxattr(RPT),'Unsafe Asterisk configuration metadata')
            j['rpt_before']=record_file(RPT.read_bytes(),stat.S_IMODE(s.st_mode),s.st_uid,s.st_gid)
        journal(m,b,j);begun=True;fence(m);m.SystemdServices().drain_ingress();no_detached_worker(APP)
        check_plan(ep);need((radio_preflight(APP,ep,m,legacy,creating=creating,allow_legacy_records=True) or {})==stale,'Legacy BMTD records changed during setup')
        authority=m.upgrade_runtime_authority(APP) if exists(APP/'run/alltune2-native-lifecycle.lock') else contextlib.nullcontext()
        with authority:
            need((radio_preflight(APP,ep,m,legacy,creating=creating,allow_legacy_records=True) or {})==stale,'Legacy BMTD records changed during setup')
            j['phase']='changing-services';journal(m,b,j)
            for u in UNITS:
                if states[u]['load']=='loaded':set_active(u,'inactive')
            if retire:
                for u in LEGACY:
                    if states[u]['load']=='loaded':
                        set_active(u,'inactive')
                        if states[u]['enabled']=='enabled':set_enabled(u,'disabled')
            need((radio_preflight(APP,ep,m,creating=creating,allow_legacy_records=True) or {})==stale,'Legacy BMTD records changed during setup')
            # Re-stage after ingress is stopped, so we never overwrite a
            # private configuration changed during the preparation window.
            final=b/'final-configs';stage_config(final);validate_configs(APP,final,ep,m)
            stage=b/'staged';result=prepare_tree(APP,stage,final,m,host,mirror)
            discard_staged_legacy_bmtd(stage,m,stale)
            payload_check(stage,m)
            for path in stage.rglob('*.php'):
                if '.git' not in path.parts and not path.is_symlink():cmd('/usr/bin/php','-l',path)
            check_plan(ep);need((radio_preflight(APP,ep,m,creating=creating,allow_legacy_records=True) or {})==stale,'Legacy BMTD records changed during setup')
            for p,v in before.items():need(snapshot(p)==v,'System integration changed during setup: '+p.name)
            if creating:
                j['rpt_changed']=True;journal(m,b,j);s=j['rpt_before']
                m.atomic_bytes(RPT,(b/'rpt.candidate').read_bytes(),s['mode'],s['uid'],s['gid']);sc('restart','asterisk.service')
                deadline=time.monotonic()+30
                while True:
                    try:m.radio_idle_observation((stage,),stage/'bin/alltune2-private-link.sh',RPT,*ep_tuple(ep));break
                    except RuntimeError:
                        if time.monotonic()>=deadline:raise
                        time.sleep(1)
            j['phase']='swapping';journal(m,b,j);os.rename(APP,b/'original');os.rename(stage,APP);m.fsync_directory(APP.parent);m.fsync_directory(b)
        for p,v in after.items():publish(m,p,v)
        sc('daemon-reload');cmd('/usr/sbin/visudo','-c');cmd('/usr/sbin/apache2ctl','configtest');cmd('/usr/sbin/logrotate','-d','/etc/logrotate.conf')
        for u in UNITS:set_enabled(u,'enabled');set_active(u,'active')
        verify_ready(m,ep)
        j['phase']='activated';journal(m,b,j);unfence(m);set_active(APACHE,'active');m.SystemdServices().ready(APACHE,APP)
        j['phase']='installed';journal(m,b,j)
        # The old tree and original system data are retained; remove private
        # staging duplicates only after verified activation.
        for p in (b/'configs',b/'final-configs'):
            if p.exists():shutil.rmtree(p)
        report('PASS: eight backend configurations, four controllers and Apache verified.')
        for name,rec in result.items():
            if rec['status'] in ('unavailable','retained','commit-unverified'):report('Host list: '+name+' '+rec['status']+' (last good data retained if present)')
        unavailable=[name for name,rec in sorted(result.items()) if rec['status'] in ('unavailable','commit-unverified')]
        report('Protected rollback: sudo /usr/bin/python3 -I -B '+str(b/'native_setup.py')+' --rollback')
        print('AllTune2 installation completed successfully.',flush=True)
        if stale:print('Obsolete local BMTD records retained in protected backup: '+str(b/'original'/'run'),flush=True)
        print('Dashboard: http://'+(cmd('/bin/hostname','-I').split() or ['localhost'])[0]+'/alltune2/public/')
        print('sudo /var/www/html/alltune2/setup_alltune2.sh --set-admin-password')
        if unavailable:
            print('WARNING: reflector host lists unavailable or unverified: '+', '.join(unavailable)+'. Affected destinations may not be usable until valid host lists are supplied. See docs/configuration.md and '+str(log),flush=True)
        if stage_reports:
            incomplete=[kind for kind,rec in stage_reports[-1].items() if rec.get('unfilled_fields')]
            if incomplete:print('Configuration still needs operator input: '+', '.join(incomplete)+'. See docs/configuration.md and the protected setup log: '+str(log))
    except BaseException as error:
        try:report('SETUP STOPPED: '+(str(error) if type(error) is RuntimeError else type(error).__name__))
        except OSError:pass  # diagnostics must not prevent protected recovery
        print('Protected setup diagnostics: '+str(log),file=sys.stderr,flush=True)
        if begun:
            try:rollback(m,b,j)
            except BaseException as e:print('Recovery stopped; retain fence and protected directory:',b,'(',str(e) if type(e) is RuntimeError else type(e).__name__,')',file=sys.stderr)
        else:print('Preflight stopped before application or service changes; protected directory:',b,file=sys.stderr)
        raise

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
        if rel=='etc/cron.d/alltune2-hosts':
            need(host.read_schedule(schedule=p,app=root) is not None,'Unknown host schedule')
        elif '/conf-enabled/' in rel:
            need(rec.get('link')=='../conf-available/'+p.name,'Customized Apache link requires review: '+p.name)
        elif p.name=='alltune2-polling.conf':
            # A previous installation may share this filter with Cockpit or
            # AllStar View. Preserve it if its content is not exclusively ours.
            if 'data' not in rec or expected is None or meaningful(base64.b64decode(rec['data']))!=meaningful(base64.b64decode(expected['data'])):continue
        elif '/sudoers.d/' in rel:
            if expected is None:
                legacy={'alltune2-mmdvm-bridge':'/usr/bin/systemctl start mmdvm_bridge.service','alltune2-ysfgateway':'/usr/bin/systemctl start ysfgateway.service, /usr/bin/systemctl stop ysfgateway.service'}
                need(p.name in legacy,'Unknown legacy sudoers file');expected=record_file(('www-data ALL=(root) NOPASSWD: '+legacy[p.name]+'\n').encode(),0o440)
            need('data' in rec and meaningful(base64.b64decode(rec['data']))==meaningful(base64.b64decode(expected['data'])),'Customized sudoers file requires review: '+p.name)
        elif '/logrotate.d/' in rel:
            need('data' in rec,'Unexpected logrotate file')
            lines=meaningful(base64.b64decode(rec['data']));need(len(lines)>=3 and lines[0].endswith('{') and lines[-1]=='}','Customized logrotate file requires review: '+p.name)
            kind=p.name.removeprefix('alltune2-');allowed={str(root/'logs'/f'{kind}.log')}
            if kind=='dstard':allowed.add(str(root/'logs/dstard-events.log'))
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


def verify_uninstall_archive(backup,root,j):
    a=backup/'application.tar'
    need(a.is_file() and a.resolve()==a and archive_digest(a)==j.get('application_sha256'),'Uninstall archive checksum mismatch')
    cmd('/bin/tar','--acls','--xattrs','--numeric-owner','-df',a,'-C',root,timeout=300)


def uninstall(m,host):
    m.protected_dir(APP);m.protected_dir(APP.parent);m.protected_file(APP/'config.ini')
    need(not exists(FENCE),'Previous installation fence remains; resolve recovery first')
    need(not exists(APP/'.git/index.lock'),'Git operation in progress')
    no_app_mounts(APP)
    payload_check(APP,m)
    # Reuse the same preflight and recovery mechanisms as normal setup.
    cmd('/usr/sbin/visudo','-c');cmd('/usr/sbin/apache2ctl','configtest');m.validate_apache_modules(cmd('/usr/sbin/apache2ctl','-M'))
    cmd('/usr/sbin/logrotate','-d','/etc/logrotate.conf')
    states={u:observe(u) for u in (APACHE,*UNITS)}
    need(all(s['load']=='loaded' and s['active'] in ('active','inactive') and s['enabled'] in ('enabled','disabled') for s in states.values()),'Expected installed native services; incomplete installation requires recovery')
    unit_file='/etc/systemd/system/alltune2-reflector@.service'
    for u in UNITS:
        props=dict(line.split('=',1) for line in sc('show','--property=FragmentPath,DropInPaths',u).splitlines() if '=' in line)
        need(props=={'FragmentPath':unit_file,'DropInPaths':''},'Customized reflector service requires review: '+u)
    print('This will uninstall AllTune2 and its managed integration. Private data will be backed up. ASL3, DVSwitch and Cockpit will be preserved.',flush=True)
    try:confirm=input('Type UNINSTALL to proceed: ')
    except EOFError:confirm=''
    if confirm!='UNINSTALL':print('Uninstall cancelled; no changes made.');return
    BACKUPS.mkdir(mode=0o700,parents=True,exist_ok=True);m.protected_dir(BACKUPS)
    need(APP.stat().st_dev==BACKUPS.stat().st_dev,'Application and backup must be on the same filesystem')
    b=Path(tempfile.mkdtemp(prefix='NATIVE-UNINSTALL-',dir=BACKUPS))
    # Existing installations must have an established endpoint. Uninstall does
    # not create, remove or edit an Asterisk node, or query any online service.
    ep=plan_endpoint(APP,b,argparse.Namespace(create_private=None),m)
    need(ep['action']=='reuse-existing','Existing private audio endpoint not verified')
    radio_preflight(APP,ep,m)
    before=uninstall_records(APP,m,host,b)
    for name,p in (('native_setup.py',HERE/'native_setup.py'),('migrator.py',APP/'bin/alltune2-backend-config-migrate.py')):m.atomic_bytes(b/name,p.read_bytes(),0o600,0,0)
    j=dict(format=1,operation='uninstall',phase='prepared',endpoint=ep,services={u:stable(s) for u,s in states.items()},system_before=before,system_after={p:None for p in before},rpt_changed=False)
    journal(m,b,j)
    print('Protected recovery directory: '+str(b),flush=True)
    print('Recovery: sudo /usr/bin/python3 -I -B '+str(b/'native_setup.py')+' --rollback',flush=True)
    try:
        fence(m);m.SystemdServices().drain_ingress();no_detached_worker(APP)
        with m.config_authority(APP):
            check_plan(ep);radio_preflight(APP,ep,m);no_app_mounts(APP)
            need(not exists(APP/'.git/index.lock'),'Git operation in progress')
            for name,rec in before.items():need(snapshot(Path(name))==rec,'System integration changed: '+Path(name).name)
            j['phase']='changing-services';journal(m,b,j)
            for u in UNITS:
                set_active(u,'inactive');set_enabled(u,'disabled')
            radio_preflight(APP,ep,m)
            # Archive after idle controllers have stopped, so a final log
            # flush cannot invalidate the verified backup. No user data or
            # system integration is removed until this comparison succeeds.
            a=b/'application.tar';cmd('/bin/tar','--acls','--xattrs','--numeric-owner','-cpf',a,'-C',APP,'.',timeout=300)
            j['application_sha256']=archive_digest(a);verify_uninstall_archive(b,APP,j)
            m.atomic_bytes(b/'application.tar.sha256',(j['application_sha256']+'  application.tar\n').encode(),0o600,0,0)
            # Retain the original entire tree by same-filesystem rename, rather
            # than recursively deleting user data. Restore from this exact tree.
            for name,rec in before.items():need(snapshot(Path(name))==rec,'System integration changed: '+Path(name).name)
            j['phase']='swapping';journal(m,b,j);os.rename(APP,b/'original');m.fsync_directory(APP.parent);m.fsync_directory(b)
            verify_uninstall_archive(b,b/'original',j)
        # Remove links and cron before their targets; never change shared sites.
        for name in sorted(before,key=lambda s:('/conf-enabled/' not in s and '/cron.d/' not in s,s)):
            p=Path(name);need(snapshot(p)==before[name],'System integration changed: '+p.name);publish(m,p,None)
        sc('daemon-reload')
        cmd('/usr/sbin/visudo','-c');cmd('/usr/sbin/logrotate','-d','/etc/logrotate.conf')
        for u in UNITS:need(observe(u)['load']=='not-found','Reflector service remains installed: '+u)
        need(not exists(APP) and all(not exists(Path(p)) for p in before),'Uninstall verification failed')
        j['phase']='activated';journal(m,b,j);unfence(m)
        if states[APACHE]['active']=='active':set_active(APACHE,'active');m.SystemdServices().ready(APACHE,APP)
        j['phase']='uninstalled';journal(m,b,j)
        print('AllTune2 uninstalled successfully. Private data and recovery files retained in '+str(b),flush=True)
        print('ASL3, its private audio node, DVSwitch, shared packages and Cockpit were not removed or reconfigured.',flush=True)
    except BaseException:
        try:rollback(m,b,j)
        except BaseException as e:print('Recovery stopped; retain fence and protected directory:',b,'(',str(e) if type(e) is RuntimeError else type(e).__name__,')',file=sys.stderr)
        raise


def main():
    os.umask(0o077);need(os.geteuid()==0,'Run as root')
    p=argparse.ArgumentParser(description='AllTune2 native installer');p.add_argument('--host-mirror');p.add_argument('--retire-legacy',action='store_true');p.add_argument('--create-private',nargs=3,metavar=('NODE','BACKEND_PORT','ASTERISK_PORT'));p.add_argument('--uninstall',action='store_true');p.add_argument('--rollback',action='store_true');p.add_argument('--check-payload',action='store_true');args=p.parse_args()
    if args.uninstall:need(sys.argv[1:]==['--uninstall'],'Unexpected uninstall arguments')
    if args.rollback:
        need(HERE.parent==BACKUPS and HERE.name.startswith(('NATIVE-SETUP-','NATIVE-UNINSTALL-')),'Use the protected rollback script');m=load('migrator',HERE/'migrator.py');m.protected_dir(HERE);m.protected_file(HERE/'journal.json')
        with maintenance():rollback(m,HERE,json.loads((HERE/'journal.json').read_text()))
    else:
        root=HERE.parent if args.check_payload else APP
        m=load('migrator',root/'bin/alltune2-backend-config-migrate.py')
        if args.check_payload:payload_check(root,m);print('PASS: eight native backends, 16 ELF executables and release inventory');return
        need(HERE==APP/'install','Run the normal installed setup script');sys.path.insert(0,str(APP/'bin'));host=load('host_lists',APP/'bin/alltune2-host-lists.py')
        with maintenance():
            if args.uninstall:uninstall(m,host)
            else:setup(m,host,args)

if __name__=='__main__':
    try:main()
    except (Exception,SystemExit) as e:
        if isinstance(e,SystemExit):raise
        raise SystemExit('SETUP STOPPED: '+(str(e) if type(e) is RuntimeError else type(e).__name__)) from None
