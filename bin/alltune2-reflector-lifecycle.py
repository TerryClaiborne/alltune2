#!/usr/bin/env python3
"""Native reflector lifecycle controller (P25, NXDN, YSF, D-Star).
Staged native-only integration: no bridge service manipulation, no production
hardware override. Run one instance per existing socket contract initially.
The installer must establish the native-only audio endpoint before activation.
"""
import importlib.util, array, configparser, fcntl, io, json, os, re, select, signal, socket, stat, struct, subprocess, sys, time, tempfile, platform, secrets
from pathlib import Path

BASE=Path(__file__).resolve().parents[1]
AST='/usr/sbin/asterisk'
RPT=Path('/etc/asterisk/rpt.conf')
MODES={'p25d':'P25','nxdnd':'NXDN','ysfd':'YSF','dstard':'DSTAR'}

def configure(backend):
    global NAME, LABEL, RUN, LOCK, HELPER, LOG, EVENTS, JOURNAL, OBS, EFFECTIVE, AUDIO_OBS, RUNTIME, STATUS, SOCK, BACKEND, CONFIG
    if backend not in MODES: raise ValueError('Unsupported native reflector backend')
    NAME=backend; LABEL=MODES[NAME]
    RUN=BASE/'run'; LOCK=RUN/'alltune2-native-lifecycle.lock'; HELPER=BASE/'bin/alltune2-private-link.sh'
    LOG=BASE/'logs'/f'{NAME}.log'; EVENTS=BASE/'logs'/f'{NAME}-events.log'
    JOURNAL=RUN/f'{NAME}-recovery.json'; OBS=RUN/f'alltune2-{NAME}.state'; EFFECTIVE=RUN/f'{NAME}-effective.ini'; AUDIO_OBS=RUN/f'{NAME}-audio.ini'
    RUNTIME=Path('/run')/f'alltune2-{NAME}'; STATUS=RUNTIME/f'{NAME}-status.json'; SOCK=RUNTIME/f'{NAME}-control.sock'
    arch={'aarch64':'arm64','x86_64':'amd64'}.get(platform.machine())
    if arch is None: raise RuntimeError('Unsupported native architecture')
    BACKEND=BASE/NAME/'bin'/f'{NAME}-{arch}'; CONFIG=BASE/NAME/'config'/f'{NAME}.ini'

def cmd(*args, timeout=10, check=True):
    p=subprocess.run(args,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout)
    if check and p.returncode: raise RuntimeError(f'{Path(args[0]).name} {args[1] if len(args)>1 else ""} failed ({p.returncode}): {(p.stderr.strip() or p.stdout.strip())[:300]}')
    return p.stdout.strip() if check else p

def ini(path):
    c=configparser.ConfigParser(interpolation=None,inline_comment_prefixes=(';','#'))
    with path.open() as f: c.read_file(f)
    return c

def val(c,s,k): return c[s][k].strip().strip('"\'')

def number(s,maximum):
    if not re.fullmatch(r'[0-9]+',s) or not 0<int(s)<=maximum: raise RuntimeError('Invalid numeric configuration')
    return int(s)

def helper(fn,*args):
    return cmd('/bin/bash','-c','source "$1"; shift; "$@"', 'native-private-link',str(HELPER),fn,*map(str,args),timeout=35,check=False)

def require(test,message):
    if not test: raise RuntimeError(message)

def idle(node): return helper('private_node_idle_verified',AST,node).returncode==0

def linked(node,peer,direction): return helper('private_link_established',AST,node,peer,direction).returncode==0

def owners(port):
    return [s for s in cmd('/usr/bin/ss','-H','-u','-a','-n','-p').splitlines() if len(s.split())>=4 and s.split()[3].rsplit(':',1)[-1]==str(port)]

def owned(port,name,pid=None):
    rows=owners(port)
    if len(rows)!=1: return False
    found=re.findall(r'\("([^"\n]+)",pid=(\d+),fd=\d+\)',rows[0])
    if len(found)!=1 or found[0][0]!=name: return False
    observed=int(found[0][1])
    if pid is not None and observed!=pid: return False
    # Verify the executable as well as the kernel comm and PID.
    expected=AST if name=='asterisk' else str(BACKEND) if name==BACKEND.name else None
    if expected is None: return True # retained YSF Parrot name check only
    try: return os.readlink(f'/proc/{observed}/exe')==os.path.realpath(expected)
    except (FileNotFoundError,ProcessLookupError,PermissionError): return False

def waitfor(predicate,seconds,message):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        if predicate(): return
        time.sleep(.2)
    require(predicate(),message)

def atomic(path, value, mode=0o600):
    fd, name=tempfile.mkstemp(prefix='.'+path.name+'-',dir=path.parent)
    try:
        with os.fdopen(fd,'w') as f:
            f.write(value); f.flush(); os.fchmod(f.fileno(),mode); os.fsync(f.fileno())
        os.replace(name,path)
        d=os.open(path.parent,os.O_DIRECTORY)
        try: os.fsync(d)
        finally: os.close(d)
    finally:
        if os.path.exists(name): os.unlink(name)

def erase(path):
    path.unlink(missing_ok=True)
    d=os.open(path.parent,os.O_DIRECTORY)
    try: os.fsync(d)
    finally: os.close(d)

def trusted_dir(p):
    s=p.lstat(); return stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022 and p.resolve()==p

def trusted_file(p):
    s=p.lstat(); return stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_nlink==1 and not s.st_mode&0o022

def ticks(pid):
    return Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[19]

def backend_detail():
    if LOG.exists():
        with LOG.open('rb') as f:
            f.seek(max(0,LOG.stat().st_size-16384)); lines=f.read().decode(errors='replace').splitlines()
        for line in reversed(lines):
            if line.startswith('ERROR: '): return line[7:][:300]
            if re.fullmatch(r'(?:DPLUS|DEXTRA|DCS|DSTAR)_[A-Z_]+',line) and line not in ('DSTAR_READY',): return line[:300]
    return f'{NAME.upper()} exited or readiness was not observed; see backend log'

def boot_id(): return Path('/proc/sys/kernel/random/boot_id').read_text().strip()

def acquire_lock():
    fd=os.open(LOCK,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        require(protected_coord_file(os.fstat(fd),0o644),'Invalid shared lifecycle lock')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        require(os.path.samestat(LOCK.lstat(),os.fstat(fd)),'Shared lifecycle lock changed')
        return fd
    except BaseException:
        os.close(fd); raise

def protected_coord_file(s,mode):
    return stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_nlink==1 and stat.S_IMODE(s.st_mode)==mode

def advance_generation():
    # Same fixed inode and flock contract as PHP. No directory write privilege
    # is required by the web process; truncated tokens fail closed on read.
    path=RUN/'alltune2-lifecycle.generation'
    fd=os.open(path,os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        require(protected_coord_file(os.fstat(fd),0o660) and os.path.samestat(path.lstat(),os.fstat(fd)), 'Invalid generation inode')
        value=(secrets.token_hex(16)+'\n').encode()
        os.ftruncate(fd,0)
        require(os.write(fd,value)==len(value),'Incomplete generation publication')
        os.fsync(fd)
    finally: os.close(fd)

def target_helper():
    module={'ysfd':'ysf_target','dstard':'dstar_target'}[NAME]
    path=BASE/'bin'/f'{module}.py'
    require(trusted_file(path),'Untrusted native target resolver')
    spec=importlib.util.spec_from_file_location(module,path)
    m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m);return m

def safe_target(raw):
    if NAME in ('p25d','nxdnd'): return number(raw,0xffffff if NAME=='p25d' else 65535)
    if NAME=='ysfd':
        require(isinstance(raw,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_. /:-]{0,259}',raw) and raw==raw.strip(),'Invalid YSF destination')
        return raw
    try: target_helper().parse(raw)
    except ValueError as e: raise RuntimeError(str(e)) from None
    return raw

LEGACY_HOST_CACHE=Path('/var/lib/alltune2/hosts')

def host_directory():
    return CONFIG.parent.parent/'hostfiles'

def managed_file(name):
    # No download on the connection path. A missing/untrusted cache falls back
    # to the installed files. The refresh process is the only cache writer.
    for directory in (host_directory(), LEGACY_HOST_CACHE):
        p=directory/name
        try:
            if all(trusted_dir(d) for d in (directory.parent,directory)) and trusted_file(p) and p.stat().st_size <= 4*1024*1024:
                return p
        except (OSError,RuntimeError): pass
    return None

def list_paths(name):
    local=CONFIG.parent/name
    remote=managed_file(name)
    return tuple(p for p in (local,remote) if p is not None and p.is_file())

def merged_rows(name,reader,key):
    # Original records provide fallback coverage; freshly managed records win
    # on the same identifier. Explicit local overrides win over both.
    # Preserve duplicates within each source so ambiguous IDs remain rejected.
    rows={}
    for path in (*list_paths(name),CONFIG.parent/(Path(name).stem+'Local.txt'),host_directory()/(Path(name).stem+'Local.txt')):
        if not path.is_file() or not path.stat().st_size: continue
        group={}
        for row in reader(path): group.setdefault(key(row),[]).append(row)
        rows.update(group)
    return [r for group in rows.values() for r in group]

def hosts():
    out={}
    stem='P25' if NAME=='p25d' else 'NXDN'; maximum=0xffffff if NAME=='p25d' else 65535
    for f in (*list_paths(stem+'Hosts.txt'),CONFIG.parent/(stem+'HostsLocal.txt'),host_directory()/(stem+'HostsLocal.txt')):
        if not f.is_file(): continue
        for line in f.read_text(errors='replace').splitlines():
            x=line.split('#',1)[0].split()
            if len(x)>=3 and x[0].isdigit() and x[2].isdigit() and 0<int(x[0])<=maximum and 0<int(x[2])<=65535: out[int(x[0])]=(x[1],int(x[2]))
    return out

def config_for(tg):
    require(trusted_file(CONFIG),'Untrusted native configuration file')
    c=ini(CONFIG); require(val(c,'native_audio','usrp_host')=='127.0.0.1','Native USRP address must be loopback')
    # Missing registration is not a destination failure. Reject it before
    # host lookup, DNS, or any change to the current audio owner. Keep idle
    # controller startup independent of credentials for unused networks.
    call=c.get('identity','callsign',fallback='').strip().strip('\"\'').strip().upper()
    require(re.fullmatch(r'[A-Z0-9/]{3,10}',call) is not None and any(ch.isdigit() for ch in call)
            and call not in {'N0CALL','TEST01','YOURCALL'},'Station callsign not configured')
    if NAME in ('p25d','nxdnd'):
        source=c.get('identity','source_id',fallback='').strip().strip('\"\'').strip()
        require(re.fullmatch(r'[0-9]{1,8}',source) is not None and
                1<=int(source)<=(0xffffff if NAME=='p25d' else 65535),
                'Registered source ID not configured or invalid')
        if tg==10: host,port,mode='127.0.0.1',41000 if NAME=='p25d' else 65000,'local_parrot'
        else:
            h=hosts(); require(tg in h,f'{LABEL} TG {tg} not found in native host lists')
            host,port=h[tg]; mode='reflector'
            require(re.fullmatch(r'[A-Za-z0-9.:-]+',host) is not None,'Invalid reflector host')
            try: socket.getaddrinfo(host,port,socket.AF_INET,socket.SOCK_DGRAM)
            except socket.gaierror as e: raise RuntimeError(f'{LABEL} reflector DNS resolution failed: {e}') from e
        c['p25' if NAME=='p25d' else 'nxdn'].update(mode=mode,host=host,port=str(port),talkgroup=str(tg))
    elif NAME=='ysfd':
        m=target_helper()
        if m.is_local_parrot(tg): d=m.resolve(tg)
        else: d=m.resolve(tg,merged_rows('YSFHosts.txt',m.read_ysf_hosts,lambda row: row[0]),merged_rows('FCSRooms.txt',m.read_fcs_rooms,lambda row: row[0]))
        if d.protocol!='parrot':
            try: addresses=socket.getaddrinfo(d.host,d.port,socket.AF_INET,socket.SOCK_DGRAM)
            except socket.gaierror as e: raise RuntimeError('YSF reflector DNS resolution failed: '+str(e)) from e
            local={x['local'] for link in json.loads(cmd('/usr/sbin/ip','-j','-4','addr','show')) for x in link.get('addr_info',[]) if x.get('family')=='inet'}
            for addr in addresses:
                if addr[4][0] in local or addr[4][0].startswith('127.'):
                    require(owned(d.port,'YSFParrot'),'YSF destination is local, but not a verified YSF Parrot listener')
        c['ysf'].update(protocol=d.protocol,host=d.host,port=str(d.port),target=d.wire_target)
        if d.protocol!='fcs':c.remove_section('fcs')
        mode=d.protocol
    else:
        m=target_helper();dest=m.resolve(tg,m.read_lists(CONFIG.parent, managed_file, local_root=host_directory()))
        try: addresses=socket.getaddrinfo(dest.host,dest.port,socket.AF_INET,socket.SOCK_DGRAM)
        except socket.gaierror as e: raise RuntimeError('D-Star reflector DNS resolution failed: '+str(e)) from e
        local={x.get('local') for iface in json.loads(cmd('/usr/sbin/ip','-j','address','show')) for x in iface.get('addr_info',[]) if x.get('family')=='inet'}
        require(bool(addresses) and all(a[4][0] not in local and not a[4][0].startswith('127.') for a in addresses),'D-Star destination is a local endpoint')
        c['dstar'].update(protocol=dest.protocol,host=dest.host,port=str(dest.port),target=dest.wire_target)
        mode=dest.protocol
    b=io.StringIO(); c.write(b)
    path=RUN/f'{NAME}-preflight.ini'; atomic(path,b.getvalue())
    try: cmd(str(BACKEND),'--check-config' if NAME=='dstard' else '--validate-config',str(path))
    finally: erase(path)
    return b.getvalue(),mode

def managed_processes(name=None):
    # Use the same exact-path inventory as the first four native backends.
    # A deleted managed executable remains an owner until its process exits.
    name=NAME if name is None else name
    require(name in MODES,'Unsupported native reflector backend')
    helper_path=BASE/'bin/alltune2-dmr-process.py'
    require(trusted_file(helper_path),'Untrusted native process inventory helper')
    spec=importlib.util.spec_from_file_location('reflector_process_inventory',helper_path)
    mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    paths={os.path.realpath(BASE/name/'bin'/f'{name}-{arch}') for arch in ('arm64','amd64')}
    return sorted(pid for pid,path in mod.process_paths() if path in paths)


def processes_absent(name=None):
    return not managed_processes(name)


# The bootstrap cannot exec the native process before the parent durably
# records its PID/start ticks. A dead parent closes the gate without granting
# permission. No inherited web/lifecycle descriptor reaches the native child.
LAUNCH_GATE = '''import os, sys
fd = int(sys.argv[1])
try:
    release = os.read(fd, 1)
finally:
    os.close(fd)
if release != b"1":
    sys.exit(125)
os.execv(sys.argv[2], sys.argv[2:])
'''


def launch_recorded(argv, output, commit_identity):
    reader, writer=os.pipe2(os.O_CLOEXEC)
    child=None
    try:
        child=subprocess.Popen(['/usr/bin/python3','-I','-B','-c',LAUNCH_GATE,str(reader),*argv],
                               stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.STDOUT,
                               close_fds=True,pass_fds=(reader,),start_new_session=True)
        os.close(reader); reader=None
        commit_identity(child.pid,ticks(child.pid))
        require(os.write(writer,b'1')==1,'Native launch gate not released')
        return child
    except BaseException:
        # Close the gate first; if commit was interrupted the bootstrap exits
        # without exec. If interrupted after release, the identity is durable.
        os.close(writer); writer=None
        if child is not None:
            try: child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill(); child.wait(timeout=5)
        raise
    finally:
        if reader is not None: os.close(reader)
        if writer is not None: os.close(writer)

def peer_absent():
    for peer in MODES:
        if peer==NAME: continue
        for name in (f'{peer}-recovery.json',f'alltune2-{peer}.state',f'{peer}-effective.ini',f'{peer}-audio.ini'):
            p=RUN/name;require(not p.exists() and not p.is_symlink(),peer+' ownership or recovery remains')
        require(processes_absent(peer),peer+' process or inventory failure')
    # The original four still have their accepted inventory contract. This
    # is an observation, not permission to launch or stop another backend.
    inventory=json.loads(cmd('/usr/bin/python3',str(BASE/'bin/alltune2-dmr-process.py'),'inventory'))
    expected={'BM':'bmtd_running','TGIF':'tgif_running','IPSC3':'ipsc3d_running','M17':'running'}
    require(isinstance(inventory,dict) and set(inventory)==set(expected) and all(isinstance(inventory[k],dict) and set(inventory[k])=={'ok','active','recovery_pending',field} and inventory[k]['ok'] is True and all(inventory[k][x] is False for x in ('active','recovery_pending',field)) for k,field in expected.items()),'Other native owner or recovery obligation present')

def endpoints():
    mpath=BASE/'m17d/config/m17d.ini'
    require(trusted_file(mpath) and trusted_file(CONFIG),'Untrusted endpoint configuration')
    m=ini(mpath); c=ini(CONFIG)
    node=str(number(val(m,'private_node','mynode'),999999999)); private=str(number(val(m,'private_node','private_node'),999999999))
    listen=number(val(c,'native_audio','usrp_listen_port'),65535); peer=number(val(c,'native_audio','usrp_send_port'),65535)
    require(node!=private and listen!=peer,'Local node or port conflict')
    require(val(c,'native_audio','usrp_host')=='127.0.0.1' and val(m,'native_audio','usrp_host')=='127.0.0.1','USRP must be loopback')
    require(listen==number(val(m,'native_audio','usrp_listen_port'),65535) and peer==number(val(m,'native_audio','usrp_send_port'),65535),'Audio ports differ from established native ports')
    checked=helper('private_audio_plan','verify',RPT,'--main',node,'--private',private,'--listen',listen,'--peer',peer)
    require(checked.returncode==0,'Configured private node or USRP endpoint not verified')
    return {'main':node,'private':private,'listen':listen,'peer':peer}

def idle_audio(j):
    require(not owners(j['listen']),'USRP receive port is occupied; native audio takeover withheld')
    require(owned(j['peer'],'asterisk'),'Asterisk USRP peer ownership unverified')

def preflight():
    peer_absent(); require(processes_absent(),'Existing native process or process inventory failure')
    j=endpoints(); require(private_absent(j['main'],j['private']),'Private pair not verified absent; unrelated main-node links are allowed')
    idle_audio(j)
    return dict(j,format=1,backend=NAME,boot=boot_id(),link_attempted=False,pid=0,ticks='',target=0)

def validate_journal(j):
    expected={'main','private','listen','peer','format','backend','boot','link_attempted','pid','ticks','target'}
    require(isinstance(j,dict) and set(j)==expected and type(j['format']) is int and j['format']==1 and j['backend']==NAME,'Unrecognized recovery journal; migration/recovery required')
    require(all(j[k]==v and type(j[k]) is type(v) for k,v in endpoints().items()),'Recovery endpoint configuration changed; recovery withheld')
    require(type(j['link_attempted']) is bool and type(j['pid']) is int and j['pid']>=0 and isinstance(j['ticks'],str) and ((j['pid']==0 and j['ticks']=='') or (j['pid']>0 and bool(re.fullmatch(r'[0-9]+',j['ticks'])))),'Invalid recorded process identity')
    require(isinstance(j['boot'],str) and bool(j['boot']) and (type(j['target']) is int or isinstance(j['target'],str)),'Invalid recovery record')
    return j

def record(j): atomic(JOURNAL,json.dumps(j)+'\n')

def publish(j,mode):
    text=f'format=alltune2-observation-v1\nactive=true\ntarget={j["target"]}\npid={j["pid"]}\nstart_ticks={j["ticks"]}\nmode={mode}\n'
    if NAME in ('ysfd','dstard'): text+=f'wire_target={val(ini(EFFECTIVE),"ysf" if NAME=="ysfd" else "dstar","target")}\n'
    atomic(OBS,text,0o644)

def private_absent(main,private):
    return (helper('private_link_state',AST,main,private).stdout.strip()=='absent'
            and helper('private_link_state',AST,private,main).stdout.strip()=='absent'
            and idle(private))

def pair(j):
    # The released direct-table helper also verifies Local Monitor (which
    # app_rpt may omit from the recursive node list). Do not require T.
    return linked(j['main'],j['private'],'OUT') and linked(j['private'],j['main'],'IN')

def kill_recorded(j):
    pid=j['pid']
    if not pid: return
    try: fd=os.pidfd_open(pid)
    except ProcessLookupError: return
    try:
        # Pin the process identity before checking it; never signal a reused PID.
        p=Path(f'/proc/{pid}')
        try:
            if ticks(pid)!=j['ticks']: return
            if (p/'stat').read_text().rsplit(')',1)[1].split()[0]=='Z': return
            argv=(p/'cmdline').read_bytes().split(b'\0')
            require(os.readlink(p/'exe')==os.path.realpath(BACKEND) and argv[:3]==[os.fsencode(BACKEND),b'--config',os.fsencode(EFFECTIVE)],'Recorded native PID does not match executable; recovery withheld')
            signal.pidfd_send_signal(fd,signal.SIGTERM)
        except (FileNotFoundError,ProcessLookupError): return
        poll=select.poll(); poll.register(fd,select.POLLIN)
        require(bool(poll.poll(5000)),'Recorded native process did not stop; recovery withheld')
    finally: os.close(fd)

class Controller:
    def __init__(self):
        self.j=None; self.p=None; self.target=0; self.mode=''; self.phase='idle'; self.message='IDLE - NO CONNECTIONS'; self.last_check=0; self.log_offset=0; self.rx=False; self.tx=False; self.last_status_write=0; self.last_status_value=None; self.rx_source="UNKNOWN"; self.tx_source="UNKNOWN"; self.event_starts={}
    def status(self,phase,message):
        self.phase=phase; self.message=message
        value={'phase':phase,'message':message,'target':str(self.target) if self.target else '', 'mode':self.mode,'rx':self.rx if phase=='active' else False,'tx':self.tx if phase=='active' else False,'pid':self.p.pid if self.p and self.p.poll() is None and phase=='active' else 0}
        now=time.monotonic()
        if value!=self.last_status_value or now-self.last_status_write>=1:
            atomic(STATUS,json.dumps(dict(value,updated=time.time()))+'\n',0o644); self.last_status_value=value; self.last_status_write=now
    def retire_current(self, require_success=False):
        if self.p is None: return
        if self.p.poll() is None:
            self.p.terminate()
            try: self.p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                if require_success: raise
                self.p.kill(); self.p.wait(timeout=5)
        if require_success: require(self.p.returncode==0,f'{LABEL} old target stop failed')
        self.p=None

    def recover(self, reason=''):
        erase(OBS); erase(AUDIO_OBS); self.rx=self.tx=False
        self.status('stopping','VERIFYING IDLE AUDIO PATH')
        try:
            if self.j is not None:
                j=validate_journal(self.j)
                peer_absent()
                if j['boot']==boot_id():
                    self.retire_current()
                    kill_recorded(j)
                    require(processes_absent(),'Unrecorded native process or process inventory failure; recovery withheld')
                    if j['link_attempted']: require(helper('private_link_retire_pair',AST,j['main'],j['private']).returncode==0,'Private link retirement unverified')
                else:
                    # The old PID/ticks are not valid authority in a new boot.
                    require(self.p is None and processes_absent(),'Prior-boot recovery has a live process; recovery withheld')
                require(private_absent(j['main'],j['private']),'Private pair absence not verified; recovery withheld')
                idle_audio(j)
            else:
                require(self.p is None and not JOURNAL.exists() and not JOURNAL.is_symlink(),'Missing recovery authority')
            erase(EFFECTIVE); erase(JOURNAL)
            self.j=None; self.target=0; self.mode=''
            self.status('idle',('ERROR: '+reason+'; AUDIO PATH RESTORED') if reason else f'DISCONNECTED: {LABEL}')
            return True
        except Exception as e:
            self.status('recovery',f'ERROR: {reason+"; " if reason else ""}AUDIO RECOVERY UNVERIFIED: {e}')
            return False
    def startup(self):
        erase(OBS); erase(AUDIO_OBS)
        if JOURNAL.exists() or JOURNAL.is_symlink():
            self.status('recovery',f'ERROR: PRIOR {LABEL} RECOVERY PENDING')
            try:
                require(trusted_file(JOURNAL) and JOURNAL.stat().st_size<=4096,'Untrusted recovery journal')
                self.j=validate_journal(json.loads(JOURNAL.read_text()))
                advance_generation(); self.recover('Previous controller stopped unexpectedly')
            except Exception as e: self.status('recovery','ERROR: AUDIO RECOVERY UNVERIFIED: '+str(e))
        elif not processes_absent(): self.status('recovery',f'ERROR: UNRECORDED {LABEL} PROCESS; MANUAL RECOVERY REQUIRED')
        elif EFFECTIVE.exists() or EFFECTIVE.is_symlink(): self.status('recovery','ERROR: UNRECORDED EFFECTIVE CONFIGURATION; RECOVERY REQUIRED')
        else: self.status('idle','IDLE - NO CONNECTIONS')
    def launch(self,settings,mode,tg):
        j=self.j; idle_audio(j); atomic(EFFECTIVE,settings,0o644 if NAME in ('p25d','nxdnd') else 0o600)
        c=configparser.ConfigParser(interpolation=None);c.read_string(settings)
        if NAME in ('ysfd','dstard'):
            audio=configparser.ConfigParser(interpolation=None);audio['native_audio']=dict(c['native_audio']);buf=io.StringIO();audio.write(buf);atomic(AUDIO_OBS,buf.getvalue(),0o644)
        # Retain one previous log for diagnostics; new target never inherits old activity.
        if LOG.exists(): os.replace(LOG,LOG.with_suffix('.previous.log'))
        if NAME=='dstard':
            if EVENTS.exists(): os.replace(EVENTS,EVENTS.with_suffix('.previous.log'))
            with EVENTS.open('xb') as e: os.fchmod(e.fileno(),0o644)
            self.rx_source='UNKNOWN';self.tx_source=val(c,'identity','callsign');self.event_starts={}
        with LOG.open('xb') as f:
            os.fchmod(f.fileno(),0o644)
            def commit_identity(pid,start_ticks):
                j.update(pid=pid,ticks=start_ticks,target=tg); record(j)
            self.p=launch_recorded([str(BACKEND),'--config',str(EFFECTIVE)],f,commit_identity)
        def ready():
            require(self.p.poll() is None,backend_detail())
            lines=LOG.read_text(errors='replace').splitlines()
            if NAME=='dstard': require('DSTAR_RECEIVE_ONLY' not in lines,'D-Star reflector granted read-only authorization; transmit not authorized')
            return f'{LABEL}_READY' in lines and owned(j['listen'],BACKEND.name,self.p.pid)
        waitfor(ready,13 if NAME=='dstard' else 8,f'{LABEL} readiness or USRP ownership not confirmed')
        if not j['link_attempted']:
            require(private_absent(j['main'],j['private']),'Private pair changed during startup')
            j['link_attempted']=True; record(j)
            cmd(AST,'-rx',f'rpt cmd {j["main"]} ilink 3 {j["private"]}')
        waitfor(lambda:pair(j),8,'Private link not confirmed')
        require(self.p.poll() is None,backend_detail())
        require(owned(j['listen'],BACKEND.name,self.p.pid) and owned(j['peer'],'asterisk'),'USRP ownership changed during private link setup')
        self.target=tg; self.mode=mode; self.rx=self.tx=False; self.log_offset=0
        publish(j,mode); self.status('active',f'CONNECTED: {"D-STAR" if NAME=="dstard" else LABEL} TARGET {tg}'); self.last_check=time.monotonic()
    def connect(self,tg):
        require(self.phase in ('idle','active'),f'{LABEL} lifecycle is busy or recovery is pending')
        if self.phase=='active' and self.target==tg:
            require(self.p is not None and self.p.poll() is None and pair(self.j) and owned(self.j['listen'],BACKEND.name,self.p.pid) and owned(self.j['peer'],'asterisk'),f'Current {LABEL} connection no longer verified'); return
        settings,mode=config_for(tg)
        candidate=configparser.ConfigParser(interpolation=None); candidate.read_string(settings)
        ep=endpoints()
        require(number(val(candidate,'native_audio','usrp_listen_port'),65535)==ep['listen'] and number(val(candidate,'native_audio','usrp_send_port'),65535)==ep['peer'] and val(candidate,'native_audio','usrp_host')=='127.0.0.1','Candidate USRP endpoints differ from verified configuration')
        if self.phase=='active':
            require(self.p is not None and self.p.poll() is None and pair(self.j) and owned(self.j['listen'],BACKEND.name,self.p.pid) and owned(self.j['peer'],'asterisk'),f'Current {LABEL} audio path not verified')
            validate_journal(self.j); peer_absent()
            require(number(val(candidate,'native_audio','usrp_listen_port'),65535)==self.j['listen'] and number(val(candidate,'native_audio','usrp_send_port'),65535)==self.j['peer'],'USRP ports changed; disconnect before changing audio endpoints')
            erase(OBS); self.status('starting',f'RETUNING {LABEL} TO {tg}')
            try:
                self.retire_current(require_success=True)
                require(processes_absent() and not owners(self.j['listen']),f'Previous {LABEL} process or USRP port not released')
                self.j.update(pid=0,ticks=''); record(self.j)
                self.launch(settings,mode,tg)
            except Exception as e: self.recover(str(e)); raise RuntimeError(self.message)
            return
        require(not JOURNAL.exists() and not JOURNAL.is_symlink(),f'Prior {LABEL} recovery exists')
        try:
            self.j=preflight()
            require(all(self.j[k]==v for k,v in ep.items()),'Audio endpoint configuration changed during preflight')
            record(self.j)
        except Exception:
            if JOURNAL.exists():
                self.status('recovery','ERROR: RECOVERY RECORD WRITE NOT VERIFIED; NATIVE CONTROL BLOCKED')
            else: self.j=None
            raise
        self.status('starting',f'CONNECTING {LABEL} TARGET {tg}')
        try:
            idle_audio(self.j)
            self.launch(settings,mode,tg)
        except Exception as e: self.recover(str(e)); raise RuntimeError(self.message)
    def maintenance(self, startup=False):
        # Background work must share the same short-lived physical lock as
        # request handlers. In particular, never retire an app_rpt link during
        # the released Local Monitor/Transceive replacement sequence.
        try: fd=acquire_lock()
        except BlockingIOError:
            # An established idle controller may publish its own local state
            # while another process holds radio authority (e.g. installer
            # commit). This does not inspect, acquire or mutate radio state.
            # Startup and active/recovery transitions still require the lock.
            if not startup and self.phase=='idle': self.status(self.phase,self.message)
            return False
        try:
            if startup: self.startup()
            else: self.monitor()
            return True
        finally: os.close(fd)
    def monitor(self):
        if self.phase!='active':
            self.status(self.phase,self.message); return
        if self.p is None or self.p.poll() is not None:
            advance_generation(); self.recover(backend_detail()); return
        try:
            # Bound log growth: end and recover rather than lose the active session history.
            require(LOG.stat().st_size<=16*1024*1024,f'{LABEL} activity log safety limit reached')
            with LOG.open('rb') as f:
                f.seek(self.log_offset); chunk=f.read(65536); n=chunk.rfind(b'\n')+1
                self.log_offset+=n
            for line in chunk[:n].splitlines():
                if NAME=='dstard' and line.startswith(b'RX_SOURCE '):
                    source=line[10:].decode('ascii',errors='replace').strip(); self.rx_source=source if re.fullmatch(r'[A-Z0-9/ -]{1,8}',source) else 'UNKNOWN'
                elif line in (b'RX_START',b'RX_END',b'TX_START',b'TX_END'):
                    direction,event=line.decode().split('_'); begin=event=='START'; now=time.monotonic()
                    if direction=='RX':self.rx=begin
                    else:self.tx=begin
                    if NAME!='dstard': continue
                    ts=time.strftime('%Y-%m-%d %H:%M:%S',time.gmtime()); source=self.rx_source if direction=='RX' else self.tx_source
                    if begin:
                        self.event_starts[direction]=now; detail=f'src={source}'
                    else:
                        started=self.event_starts.pop(direction,None); detail=f'duration={max(0,now-started):.2f}' if started is not None else 'duration=unknown'
                    with EVENTS.open('a') as f:f.write(f'{ts} DSTAR {direction} {"BEGIN" if begin else "END"} {detail}\n')
            if time.monotonic()-self.last_check>=2:
                require(owned(self.j['listen'],BACKEND.name,self.p.pid) and owned(self.j['peer'],'asterisk') and pair(self.j),f'{LABEL} private link or USRP ownership lost')
                self.last_check=time.monotonic()
            self.status('active',self.message)
        except Exception as e:
            advance_generation(); self.recover(str(e))
    def command(self,r):
        require(isinstance(r,dict),'Invalid request')
        action=r.get('action')
        if action=='preflight':
            require(set(r)=={'action','target'} and isinstance(r['target'],str),'Invalid preflight request')
            tg=safe_target(r['target']); config_for(tg)
            return {'ok':True,'target':str(tg)}
        if action=='inventory':
            require(set(r)=={'action'},'Invalid inventory request')
            running=self.p is not None and self.p.poll() is None
            if not running: require(processes_absent(),f'Unrecorded {NAME.upper()} process or process inventory failure')
            return {'ok':True,'active':self.phase=='active' and running,f'{NAME}_running':running,
                    'recovery_pending':self.phase=='recovery' or (JOURNAL.exists() and not (self.phase=='active' and running)),
                    'target':str(self.target) if self.target else '', 'message':self.message}
        if action=='connect':
            require(set(r)=={'action','target'} and isinstance(r['target'],str),'Invalid connect request')
            self.connect(safe_target(r['target']))
        elif action=='stop':
            require(set(r)=={'action'},'Invalid stop request')
            if self.phase=='recovery':
                require(self.j is not None,'Manual recovery verification required')
                require(self.recover(),'Recovery remains unverified')
            elif self.phase=='active': require(self.recover(),'Recovery remains unverified')
            else: require(self.phase=='idle','Lifecycle transition in progress')
        else: raise RuntimeError(f'Unsupported {LABEL} control action')
        return {'ok':True,'message':self.message}

class RecordedProcess:
    """Read-only process handle for a child launched by an earlier request.

    Never signal using a bare PID. Retirement must go through kill_recorded.
    An exit code is not available to a non-parent; do not fabricate one.
    """
    def __init__(self,j): self.j=dict(j); self.pid=j['pid']
    def poll(self):
        if self.j['boot']!=boot_id(): return 1
        try:
            p=Path(f'/proc/{self.pid}')
            fields=(p/'stat').read_text().rsplit(')',1)[1].split()
            if fields[0] in ('Z','X','x') or fields[19]!=self.j['ticks']: return 1
            if os.readlink(p/'exe')!=os.path.realpath(BACKEND): return 1
            argv=(p/'cmdline').read_bytes().split(b'\0')
            if argv[:3]!=[os.fsencode(BACKEND),b'--config',os.fsencode(EFFECTIVE)]: return 1
            return None
        except (FileNotFoundError,ProcessLookupError): return 1


def present(path):
    try: path.lstat(); return True
    except FileNotFoundError: return False


def read_observation():
    require(trusted_file(OBS) and OBS.stat().st_size<=4096,'Untrusted native session observation')
    values={}
    for line in OBS.read_text().splitlines():
        key,sep,value=line.partition('=')
        require(sep and key not in values,'Invalid native session observation')
        values[key]=value
    require(set(values)=={'format','active','target','pid','start_ticks','mode'}|({'wire_target'} if NAME in ('ysfd','dstard') else set()),'Invalid native session observation fields')
    return values



# R9: No monitor, watcher, or persisted PTT state.  Accept current activity
# only from the exact, uninterrupted stdout file of a validated live backend.
# A replaced/copied/truncated/incomplete log cannot prove an END event and
# therefore never authorizes a positive keyed indication.  This observation
# is not an Asterisk watchdog or an RF/keying safety interlock.
ACTIVITY_LOG_LIMIT = 1024 * 1024
ACTIVITY_OPEN_LIMIT_SECONDS = 180


def activity_from_log(pid, log_path, ready_label):
    """Return (RX, TX, verified) from a bounded, process-attached event stream.

    This function MUST only be called after RecordedProcess.poll(), current
    journal identity, UDP port ownership and Asterisk pair have been verified.
    The process stdout FD and filesystem pathname must name the SAME inode.
    The session's one-time READY marker must remain present; copytruncate,
    rename and log replacement fail closed rather than reuse partial events.
    """
    try:
        st = log_path.lstat()
        if not (trusted_file(log_path) and st.st_size <= ACTIVITY_LOG_LIMIT and st.st_size > 0):
            return False, False, False
        out = os.stat(f'/proc/{pid}/fd/1')
        if not os.path.samestat(st, out):
            return False, False, False
        fd = os.open(log_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            original = os.fstat(fd)
            if not os.path.samestat(st, original) or original.st_size != st.st_size:
                return False, False, False
            # Snapshot the entire current session, never a tail lacking BEGIN.
            with os.fdopen(fd, 'rb') as f:
                fd = None
                contents = f.read(ACTIVITY_LOG_LIMIT + 1)
                after = os.fstat(f.fileno())
            if not (len(contents) == st.st_size and len(contents) <= ACTIVITY_LOG_LIMIT
                    and contents.endswith(b'\n') and original.st_size == after.st_size
                    and os.path.samestat(original, log_path.lstat())
                    and os.path.samestat(original, os.stat(f'/proc/{pid}/fd/1'))):
                return False, False, False
        finally:
            if fd is not None:
                os.close(fd)
        rx = tx = False
        ready = False
        for line in contents.splitlines():
            if line == ready_label.encode('ascii'):
                if ready: return False, False, False
                ready = True
            if line in (b'RX_START', b'RX_END', b'TX_START', b'TX_END'):
                if not ready: return False, False, False
                direction, action = line.decode('ascii').split('_')
                if direction == 'RX':
                    if rx == (action == 'START'): return False, False, False
                    rx = action == 'START'
                else:
                    if tx == (action == 'START'): return False, False, False
                    tx = action == 'START'
            elif line.startswith((b'RX_', b'TX_')) and not line.startswith((
                    b'RX_SOURCE ', b'RX_MODE ', b'RX_TIMING ', b'TX_MODE ',
                    b'TX_QUEUE_OVERFLOW', b'TX_DEADLINE_MISSED')):
                # Do not mistake a damaged/truncated event token for silence.
                return False, False, False
        if not ready: return False, False, False
        # Without timestamped per-frame evidence, a long-open START is only
        # the last observed transition, NOT proof of current live PTT.  The
        # filesystem log was last modified while the session existed, and
        # very old open starts must be explicitly reported as unavailable.
        if (rx or tx) and (time.time() - st.st_mtime > ACTIVITY_OPEN_LIMIT_SECONDS
                           or st.st_mtime > time.time() + 1):
            return False, False, False
        return rx, tx, True
    except (OSError, ValueError, UnicodeError):
        return False, False, False


class RequestController(Controller):
    """Bounded command handler. No idle worker and no maintenance thread.

    Reconstruct from authoritative journal + committed observation on each
    request. A partial launch or lost route remains recovery-pending; only
    explicit stop/recovery can retire it. Never run startup() on a request.
    """
    def status(self,phase,message):
        # Observations are durable under the existing protected run directory,
        # not a systemd RuntimeDirectory heartbeat. PHP integration follows.
        self.phase=phase; self.message=message
        pid=self.p.pid if phase=='active' and self.p is not None and self.p.poll() is None else 0
        value={'phase':phase,'message':message,'target':str(self.target) if self.target else '',
               'mode':self.mode,'rx':False,'tx':False,'pid':pid,'boot':boot_id(),
               'start_ticks':self.j['ticks'] if pid and self.j else '', 'updated':time.time()}
        atomic(RUN/f'{NAME}-status.json',json.dumps(value)+'\n',0o644)

    def restore(self):
        # Inventory of an unused backend must not require its configuration,
        # hostfiles, Asterisk peer, or any controller socket.
        self.running=bool(managed_processes())
        artifacts=(OBS,EFFECTIVE,AUDIO_OBS)
        if not present(JOURNAL):
            if self.running or any(present(p) for p in artifacts):
                self.phase='recovery'; self.message=f'Unrecorded {LABEL} ownership; manual recovery required'
            return
        self.phase='recovery'; self.message=f'Prior {LABEL} recovery pending'
        try:
            require(trusted_file(JOURNAL) and JOURNAL.stat().st_size<=4096,'Untrusted recovery journal')
            self.j=validate_journal(json.loads(JOURNAL.read_text()))
            j=self.j
            if j['boot']!=boot_id() or not j['pid'] or not j['link_attempted'] or not present(OBS): return
            target=safe_target(str(j['target']))
            require(target==j['target'],'Noncanonical recorded target')
            o=read_observation()
            require(o['format']=='alltune2-observation-v1' and o['active']=='true' and o['target']==str(target) and o['pid']==str(j['pid']) and o['start_ticks']==j['ticks'],'Committed observation does not match recovery journal')
            require(trusted_file(EFFECTIVE),'Untrusted effective configuration')
            c=ini(EFFECTIVE)
            section={'p25d':'p25','nxdnd':'nxdn','ysfd':'ysf','dstard':'dstar'}[NAME]
            mode=val(c,section,'mode' if NAME in ('p25d','nxdnd') else 'protocol')
            require(mode==o['mode'],'Committed observation mode mismatch')
            if NAME in ('ysfd','dstard'):
                require(o['wire_target']==val(c,section,'target') and trusted_file(AUDIO_OBS),'Committed wire target or audio observation mismatch')
            else: require(val(c,section,'talkgroup')==str(target),'Committed talkgroup mismatch')
            process=RecordedProcess(j)
            require(managed_processes()==[j['pid']] and process.poll() is None,'Recorded native process not verified')
            require(owned(j['listen'],BACKEND.name,j['pid']) and owned(j['peer'],'asterisk') and pair(j),'Private link or USRP ownership lost')
            self.p=process; self.target=target; self.mode=mode; self.phase='active'
            self.message=f'CONNECTED: {"D-STAR" if NAME=="dstard" else LABEL} TARGET {target}'
        except Exception as e:
            self.message=f'{LABEL} recovery pending: {str(e)[:350]}'

    def retire_current(self,require_success=False):
        if isinstance(self.p,RecordedProcess):
            # Non-parent cannot waitpid or know the original exit code. The
            # pinned TERM + verified disappearance and port check are the
            # authority; never report a fabricated successful exit code.
            kill_recorded(self.j)
            require(processes_absent(),'Recorded native process retirement not verified')
            self.p=None
        else: super().retire_current(require_success)

    def inspect(self):
        """Read-only, current request's verified state (never a saved heartbeat).

        No file, socket, Asterisk link, process or generation is changed here.
        A failed route/process check produces recovery, never apparent idle.
        A verified backend stdout event stream can show current *reported*
        keying.  Unverified activity is UNKNOWN, never an asserted unkey.
        """
        self.restore()
        active=self.phase=='active' and self.p is not None and self.j is not None
        rx=tx=verified=False
        if active and isinstance(self.p, RecordedProcess):
            rx,tx,verified=activity_from_log(self.j['pid'],LOG,f'{LABEL}_READY')
        return {'phase':self.phase,'message':self.message,
                'target':str(self.target) if active else '',
                'mode':self.mode if active else '',
                'pid':self.j['pid'] if active else 0,
                'start_ticks':self.j['ticks'] if active else '',
                'rx':rx,'tx':tx,'activity_verified':verified if active else True,
                'updated':time.time()}

    def command(self,r):
        if r.get('action')=='inventory':
            require(set(r)=={'action'},'Invalid inventory request')
            self.restore()
            # Keep the established API contract, including a real running
            # process in recovery; never advertise unrecorded ownership as idle.
            if self.j is None and self.phase=='recovery':
                return {'ok':False,'message':self.message}
            return {'ok':True,'active':self.phase=='active','%s_running'%NAME:self.running,
                    'recovery_pending':self.phase=='recovery','target':str(self.target) if self.target else '', 'message':self.message}
        if r.get('action')=='preflight': return super().command(r)
        self.restore()
        if r.get('action')=='stop' and self.phase=='idle':
            require(set(r)=={'action'},'Invalid stop request')
            return {'ok':True,'message':self.message}
        return super().command(r)


def legacy_controller_clear():
    # Prevent two independent radio owners while preserving the original
    # controller lock inode. Never remove or modify the old coordination file.
    old_lock=RUN/f'{NAME}-controller.lock'; fd=None
    try:
        if present(old_lock):
            fd=os.open(old_lock,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            require(protected_coord_file(os.fstat(fd),0o600) and os.path.samestat(old_lock.lstat(),os.fstat(fd)),'Untrusted legacy controller lock')
            try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError as e: raise RuntimeError('Legacy reflector controller still running; migration required') from e
    finally:
        if fd is not None: os.close(fd)


def dispatch_request(kind,r,authority_fd):
    os.umask(0o077)
    configure(kind)
    require(os.geteuid()==0 and authorized_request(os.getpid(),os.geteuid()),'Shared lifecycle authority not verified')
    validate_authority_fd(authority_fd)
    require(all(trusted_dir(p) for p in (BASE,RUN,LOG.parent,BASE/'bin')) and trusted_file(HELPER),'Untrusted native directories or link helper')
    legacy_controller_clear()
    if r.get('action') in ('connect','preflight'):
        require(all(trusted_dir(p) for p in (BASE/NAME,BASE/NAME/'bin',BASE/NAME/'config')) and trusted_file(BACKEND) and trusted_file(CONFIG),'Untrusted or unconfigured native backend')
    return RequestController().command(r)


def dispatch_snapshot(authority_fd):
    """One read-only full status on the existing exclusive PHP lifecycle lock.

    No unit, socket or worker is started. An alarm bounds route verification
    so dashboard polling cannot indefinitely delay real connect/stop actions.
    """
    os.umask(0o077)
    configure('p25d')
    require(os.geteuid()==0 and authorized_request(os.getpid(),os.geteuid()),'Shared lifecycle authority not verified')
    validate_authority_fd(authority_fd)
    require(all(trusted_dir(p) for p in (BASE,RUN,BASE/'logs',BASE/'bin')) and trusted_file(HELPER),'Untrusted native observation directories or helper')
    def expired(signum,frame):
        raise TimeoutError('Read-only reflector snapshot exceeded observation budget')
    former=signal.signal(signal.SIGALRM,expired)
    signal.setitimer(signal.ITIMER_REAL,2.0)
    try:
        statuses={}
        for name,key in (('p25d','p25'),('nxdnd','nxdn'),('ysfd','ysf'),('dstard','dstar')):
            configure(name)
            legacy_controller_clear()
            statuses[key]=RequestController().inspect()
        return {'ok':True,'boot':boot_id(),'statuses':statuses}
    finally:
        signal.setitimer(signal.ITIMER_REAL,0)
        signal.signal(signal.SIGALRM,former)


def lock_owner_pids(rows, device, inode):
    owners=set()
    for line in rows.splitlines():
        fields=line.split()
        # Ignore queued waiters ("->") and nonexclusive locks.
        if len(fields)!=8 or fields[1:4]!=['FLOCK','ADVISORY','WRITE']: continue
        try:
            major,minor,ino=fields[5].split(':')
            if (int(major,16),int(minor,16),int(ino))==(os.major(device),os.minor(device),inode):
                owners.add(int(fields[4]))
        except ValueError: continue
    return owners

def ancestor_pids(pid):
    seen=set()
    while pid>0 and pid not in seen and len(seen)<64:
        seen.add(pid)
        try: pid=int(Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[1])
        except (FileNotFoundError, ProcessLookupError, ValueError, IndexError): return set()
    return seen

def authorized_request(peer_pid,peer_uid):
    if peer_uid!=0: return False
    st=LOCK.lstat()
    if not protected_coord_file(st,0o644): return False
    owners=lock_owner_pids(Path('/proc/locks').read_text(),st.st_dev,st.st_ino)
    # A root helper launched synchronously by the lock-owning PHP request
    # is a descendant of that exact process. An unrelated root command
    # holding no authority cannot rely on somebody else's lock.
    return len(owners)==1 and owners.issubset(ancestor_pids(peer_pid))

def receive_request(conn):
    """Receive one already-held descriptor; close all unexpected rights."""
    raw,anc,flags,_=conn.recvmsg(1025,socket.CMSG_SPACE(array.array('i').itemsize*4),getattr(socket,'MSG_CMSG_CLOEXEC',0))
    fds=[]
    for level,kind,data in anc:
        if level==socket.SOL_SOCKET and kind==socket.SCM_RIGHTS:
            a=array.array('i'); a.frombytes(data[:len(data)-(len(data)%a.itemsize)]); fds.extend(a)
    try:
        require(not flags & (socket.MSG_TRUNC|socket.MSG_CTRUNC) and len(fds)==1,'Exactly one lifecycle descriptor required')
        while not raw.endswith(b'\n') and len(raw)<=1024:
            part=conn.recv(1025-len(raw))
            if not part: break
            raw+=part
        require(len(raw)<=1024 and raw.endswith(b'\n'),'Invalid native request length')
        return json.loads(raw),fds.pop()
    finally:
        for fd in fds: os.close(fd)

def validate_authority_fd(fd):
    path=LOCK.lstat(); actual=os.fstat(fd)
    require(protected_coord_file(path,0o644) and (path.st_dev,path.st_ino)==(actual.st_dev,actual.st_ino),'Lifecycle descriptor does not identify shared lock')
    try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError as e: raise RuntimeError('Lifecycle descriptor is not the held open file description') from e

def notify_ready():
    # systemd Type=notify: controller observation and request socket are ready.
    # Recovery status is still authoritative; READY is not a radio connection.
    address=os.environ.get('NOTIFY_SOCKET')
    if not address: return
    if address.startswith('@'): address='\0'+address[1:]
    with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as notification:
        notification.sendto(b'READY=1\nSTATUS=Native controller observation available',address)

def serve():
    os.umask(0o077)
    require(os.geteuid()==0 and all(trusted_dir(p) for p in (BASE,RUN,RUNTIME,LOG.parent,BASE/NAME,BASE/NAME/'bin',BASE/NAME/'config')),'Untrusted native directories')
    require(trusted_file(BACKEND) and trusted_file(CONFIG) and trusted_file(HELPER),'Untrusted native executable, configuration or link helper')
    fd=os.open(RUN/f'{NAME}-controller.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600); fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    erase(SOCK); erase(STATUS); server=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM); server.settimeout(.2)
    c=Controller(); stopping=False; initialized=False
    def stop(signum,frame):
        nonlocal stopping; stopping=True
    signal.signal(signal.SIGTERM,stop); signal.signal(signal.SIGINT,stop)
    try:
        while not stopping:
            if not initialized:
                initialized=c.maintenance(startup=True)
                if not initialized:
                    time.sleep(.1); continue
                server.bind(str(SOCK)); os.chmod(SOCK,0o600); server.listen(4)
                notify_ready()
            else: c.maintenance()
            try: conn,_=server.accept()
            except socket.timeout: continue
            with conn:
                conn.settimeout(2)
                try:
                    pid,uid,_=struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                    require(initialized and authorized_request(pid,uid),'Shared lifecycle authority not verified')
                    request,authority_fd=receive_request(conn)
                    try:
                        require(authorized_request(pid,uid),'Shared lifecycle authority lost before dispatch')
                        validate_authority_fd(authority_fd)
                        result=c.command(request)
                    finally: os.close(authority_fd)
                except Exception as e: result={'ok':False,'message':str(e)[:500]}
                try: conn.sendall((json.dumps(result)+'\n').encode())
                except OSError: pass
    finally:
        # Do not compete with an in-flight lifecycle request on service stop.
        # The external deployment retirement must call stop under authority
        # first. If it did not, retain the journal for verified recovery.
        if initialized and c.phase not in ('idle','recovery'):
            try: lock=acquire_lock()
            except BlockingIOError: pass
            else:
                try: advance_generation(); c.recover('Controller stopping')
                finally: os.close(lock)
        server.close(); erase(SOCK); os.close(fd)

if __name__=='__main__':
    if len(sys.argv)!=2: raise SystemExit('Usage: alltune2-reflector-lifecycle.py {p25d|nxdnd|ysfd|dstard}')
    configure(sys.argv[1]); serve()
