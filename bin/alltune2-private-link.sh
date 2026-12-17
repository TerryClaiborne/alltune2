# Read-only direct-link observation and bounded, targeted unlink. Root helpers
# source this file; it does not change services or other AllStar links.
# `rpt nodes` alone cannot prove absence (Local Monitor is omitted).
# Decode the ASL3 direct table, not the recursive network list. EchoLink
# may print an empty PEER column; its remaining five fields are unambiguous.
# An empty PEER never proves identity of the configured private link.
private_link_table_check(){
  local mode="$1" remote="${2-}" direction="${3-}"
  awk -v mode="$mode" -v p="$remote" -v d="$direction" '
    !NF {next}
    h==0 && NF==8 && $1=="NODE" && $2=="PEER" && $3=="RECONNECTS" && $4=="DIRECTION" && $5=="CONNECT" && $6=="TIME" && $7=="CONNECT" && $8=="STATE" {h=1; next}
    h==1 && r==0 && NF==6 && $1=="----" && $2=="----" && $3=="----------" && $4=="---------" && $5=="------------" && $6=="-------------" {r=1; next}
    h==1 && r==1 {
      if ($1 !~ /^[[:alnum:]_.:-]+$/ || (NF!=6 && (NF!=5 || $1!~/^[0-9]+$/))) {bad++; next}
      if ($(NF-3)!~/^[0-9]+$/ || $(NF-2)!~/^(IN|OUT)$/ || $(NF-1)!~/^[0-9]+:[0-9]+:[0-9]+:[0-9]+$/ || $NF!~/^(ESTABLISHED|CONNECTING|DISCONNECTING|DISCONNECTED)$/) {bad++; next}
      rows++
      if (("x" $1)==("x" p)) {
        n++
        if (NF!=6) {bad++; next}
        if ($2=="127.0.0.1" && $4==d && $6=="ESTABLISHED") good++
      } else if (mode=="established" && d=="IN") bad++
      next
    }
    {bad++}
    END {
      if (mode=="state") {if(h!=1 || r!=1 || bad || n>1) print "unknown"; else if(n==1) print "present"; else print "absent"; exit}
      if (mode=="idle") exit !(h==1 && r==1 && !bad && !rows)
      exit !(h==1 && r==1 && n==1 && good==1 && !bad)
    }'
}

private_link_state() {
  local ast="$1" main="$2" remote="$3" output
  if [[ ! "$main" =~ ^[0-9]+$ || ! "$remote" =~ ^[0-9]+$ || "$main" == "$remote" ]]; then
    printf 'unknown\n'; return 0
  fi
  if ! output=$(timeout 3 "$ast" -rx "rpt lstats $main" 2>/dev/null); then
    printf 'unknown\n'; return 0
  fi
  private_link_table_check state "$remote" <<< "$output"
}

private_link_disconnect_verified() {
  local ast="$1" main="$2" remote="$3" state
  local attempts="${4:-20}" interval="${5:-0.25}" budget="${6:-5}" i
  [[ "$attempts" =~ ^[1-9][0-9]*$ && "$interval" =~ ^0\.[0-9]+$ && "$budget" =~ ^[1-9][0-9]*$ ]] || return 1
  state=$(private_link_state "$ast" "$main" "$remote") || return 1
  case "$state" in
    absent) return 0;;
    present) ;;
    *) return 1;;
  esac
  timeout 3 "$ast" -rx "rpt cmd $main ilink 1 $remote" >/dev/null 2>&1 || return 1
  local deadline=$((SECONDS+budget))
  for ((i=0; i<attempts; i++)); do
    state=$(private_link_state "$ast" "$main" "$remote") || return 1
    [[ "$state" == absent ]] && return 0
    ((SECONDS < deadline)) || break
    sleep "$interval"
  done
  # Preserve the final verification after the last allowed sleep.
  [[ "$(private_link_state "$ast" "$main" "$remote")" == absent ]]
}

# Verify the configured direct loopback link, not a recursive node-list
# token. The table also works for established Local Monitor links.
private_link_established(){
  local ast="$1" node="$2" remote="$3" direction="$4" table
  [[ "$node" =~ ^[0-9]+$ && "$remote" =~ ^[0-9]+$ && "$node" != "$remote" ]] || return 1
  [[ "$direction" == OUT || "$direction" == IN ]] || return 1
  table=$(timeout 3 "$ast" -rx "rpt lstats $node" 2>/dev/null) || return 1
  private_link_table_check established "$remote" "$direction" <<< "$table"
}
private_node_idle_verified(){
  local ast="$1" node="$2" table
  [[ "$node" =~ ^[0-9]+$ ]] || return 1
  table=$(timeout 3 "$ast" -rx "rpt lstats $node" 2>/dev/null) || return 1
  private_link_table_check idle <<< "$table"
}

# Bounded, exact two-sided retirement. Never act on an ambiguous pair.
private_link_retire_pair(){
  local ast="$1" node="$2" private="$3" sent=false a b i
  local deadline=$((SECONDS+7))
  for ((i=0;i<35;i++)); do
    a=$(private_link_state "$ast" "$node" "$private") || return 1
    b=$(private_link_state "$ast" "$private" "$node") || return 1
    if [[ "$a" == absent && "$b" == absent ]] && private_node_idle_verified "$ast" "$private"; then
      return 0
    fi
    if [[ "$sent" == false && "$a" == present && "$b" == present ]] &&
       private_link_established "$ast" "$node" "$private" OUT &&
       private_link_established "$ast" "$private" "$node" IN; then
      timeout 3 "$ast" -rx "rpt cmd $node ilink 1 $private" >/dev/null 2>&1 || return 1
      sent=true
    fi
    ((SECONDS < deadline)) || break
    sleep 0.2
  done
  return 1
}

# Shared ASL3 endpoint discovery and verification; read-only.
private_audio_plan() {
    /usr/bin/python3 -I -B - "$@" <<'PYASTERISKPLAN'
import argparse, configparser, glob, hashlib, json, re, sys
from pathlib import Path

class PlanError(Exception): pass

def need(condition, message):
    if not condition: raise PlanError(message)

def numeric(value, maximum=999999999):
    need(re.fullmatch(r'[1-9][0-9]{0,8}', str(value)) is not None and int(value)<=maximum, 'Invalid node or port number')
    return str(value)

class Rpt:
    # Conservative subset of ASL3 configuration syntax. Never execute #exec.
    # Unknown syntax affecting section selection or includes fails closed.
    def __init__(self, path, override=None):
        self.path=Path(path).absolute(); self.root=self.path.parent.resolve(); self.sections={}; self.parents={}; self.templates=set(); self.seen=set(); self.files={}; self.headers={}; self.current=None
        self.read(self.path, [], override)
        need('nodes' in self.sections and 'nodes' not in self.templates, 'Missing local [nodes] section')
        need(not self.parents.get('nodes'), 'Inherited local node routes require explicit review')
    def read(self,path,stack,override):
        path=Path(path).absolute(); resolved=path.resolve()
        need(resolved==path and resolved.is_relative_to(self.root) and path.is_file(), 'Unsupported or unsafe configuration include')
        need(resolved not in stack and resolved not in self.seen and len(stack)<12 and len(self.seen)<128, 'Repeated, recursive or excessive configuration includes')
        self.seen.add(resolved)
        raw=override if path==self.path and override is not None else path.read_bytes()
        need(len(raw)<=2_000_000 and b'\0' not in raw, 'Unsupported configuration size or encoding')
        self.files[path]=raw
        for i,line in enumerate(raw.decode('utf-8').splitlines(keepends=True)):
            text=line.split(';',1)[0].strip()
            if not text: continue
            if text.startswith('#'):
                match=re.fullmatch(r'#(tryinclude|include)\s+(?:"([^"\n]+)"|([^\s"<>]+))',text,re.I)
                need(match is not None,'Unsupported configuration directive (no execution permitted)')
                pattern=match[2] or match[3]; p=Path(pattern)
                if p.is_absolute(): base=p
                else: base=self.root/p
                need('..' not in p.parts and base.is_relative_to(self.root), 'Include outside configuration directory')
                matches=sorted(glob.glob(str(base)))
                need(matches or match[1].lower()=='tryinclude','Required configuration include missing')
                for file in matches: self.read(Path(file),stack+[resolved],override)
                continue
            if text.startswith('['):
                m=re.fullmatch(r'\[([^\]\n]+)\]\s*(?:\(([^()]+)\))?',text)
                need(m is not None,'Unsupported configuration section syntax')
                name=m[1].strip().lower(); opt=(m[2] or '').strip().lower()
                need(bool(name),'Empty configuration section')
                if opt=='+':
                    need(name in self.sections,'Extension of unknown configuration section')
                else:
                    need(name not in self.sections,'Duplicate configuration section')
                    self.sections[name]={}; self.headers[name]=(path,i)
                    options=opt.split(',') if opt else []
                    need(all(x and x==x.strip() for x in options),'Invalid template option spacing or empty option')
                    need(len(options)==len(set(options)) and len(options)<=32,'Repeated or excessive template options')
                    if '!' in options: self.templates.add(name)
                    parents=[x for x in options if x!='!']
                    need(all(re.fullmatch(r'[a-z0-9_.-]+',x) for x in parents),'Unsupported template option')
                    # Asterisk copies categories at the point of inheritance.
                    # A parent may be an ordinary category, not only a template.
                    need(all(x!=name and x in self.sections for x in parents),'Unknown or recursive inherited category')
                    self.parents[name]=tuple(self.values(x) for x in parents)
                self.current=name; continue
            # Only keys relevant to node discovery are interpreted. Other ASL
            # function and event definitions can legitimately repeat keys.
            m=re.fullmatch(r'([^=]+?)\s*=>?\s*(.*)',text)
            if not m or self.current is None: continue
            key=m[1].strip().lower(); value=m[2].strip()
            if self.current=='nodes' and key.isdecimal() or key in ('rxchannel','startup_macro','connpgm','discpgm','events','scheduler','idrecording','idtalkover','statpost_program','statpost_url'):
                d=self.sections[self.current]; need(key not in d,'Duplicate relevant configuration key'); d[key]=value
    def values(self,name,stack=()):
        need(name in self.sections and name not in stack,'Missing or recursive node template')
        result={}
        # Keep all conflicting inherited scalar observations until an explicit
        # local override resolves them. Never guess an audio endpoint from
        # conflicting parent values. Other (non-endpoint) fields are retained
        # for the existing proposal safety checks.
        for parent in self.parents.get(name, ()):
            for key,value in parent.items():
                if key in result and result[key]!=value:
                    result[key]=None
                else:
                    result[key]=value
        result.update(self.sections[name]); return result
    def station_callsign(self,node):
        # An explicit CW ID is usable station evidence; a sound filename,
        # default NOTSET value or conflicting IDs are not station identities.
        calls=set()
        for key in ('idrecording','idtalkover'):
            value=self.values(node).get(key)
            if value is None and key in self.values(node): return None
            m=re.fullmatch(r'\|i([A-Z0-9]{3,8})',value or '',re.I)
            if m:
                call=m[1].upper()
                if any(c.isdigit() for c in call) and any(c.isalpha() for c in call) and call not in ('N0CALL','TEST01'):
                    calls.add(call)
        return next(iter(calls)) if len(calls)==1 else None

    def route(self,node):
        val=self.values('nodes').get(node,''); need(val is not None,'Conflicting inherited local node route')
        m=re.fullmatch(r'radio@127\.0\.0\.1(?::([0-9]+))?/'+node+r',NONE',val,re.I)
        need(m is not None,'Selected node has no verified local route')
        return numeric(m[1],65535) if m[1] else None
    def channels(self):
        channels={n:self.values(n).get('rxchannel','') for n in self.sections if re.fullmatch(r'[1-9][0-9]{0,8}',n) and n not in self.templates}
        need(all(v is not None for v in channels.values()),'Conflicting inherited node audio endpoints')
        return channels
    def usrp(self,node):
        val=self.channels().get(node,''); m=re.fullmatch(r'USRP/127\.0\.0\.1:([0-9]+):([0-9]+)',val,re.I)
        need(m is not None,'Selected private node has no explicit loopback USRP endpoint')
        listen,peer=(numeric(v,65535) for v in m.groups()); need(listen!=peer,'USRP ports must be distinct'); return listen,peer
    def collisions(self,private,listen,peer):
        for n,channel in self.channels().items():
            if n==private or not channel.lower().startswith('usrp/'): continue
            m=re.fullmatch(r'USRP/[^:]+:([0-9]+):([0-9]+)',channel,re.I)
            need(m is not None,'Other USRP endpoint format is unsupported; collision check unavailable')
            need(not ({int(listen),int(peer)} & {int(m[1]),int(m[2])}),'USRP port conflicts with another configured node')
    def main_node(self,requested=None):
        candidates=[]
        for n,ch in self.channels().items():
            if not ch or ch.lower().startswith('usrp/'): continue
            try: self.route(n)
            except PlanError: continue
            candidates.append(n)
        if requested is not None:
            n=numeric(requested); need(n in candidates,'Selected main node is not a verified non-USRP local node'); return n
        need(len(candidates)==1,'Main node selection required (none or multiple eligible local nodes)'); return candidates[0]
    def existing_private(self,requested=None):
        if requested is not None:
            n=numeric(requested); self.usrp(n); self.route(n); return n
        candidates=[]
        for n,ch in self.channels().items():
            # A public USRP node or a node-number extension must never be
            # automatically repurposed. Explicit selection is necessary.
            if not 1000<=int(n)<=1999 or not ch.lower().startswith('usrp/'): continue
            try: self.route(n); self.usrp(n)
            except PlanError: continue
            candidates.append(n)
        need(len(candidates)==1,'Private node selection required (none or multiple eligible USRP nodes)'); return candidates[0]

def plan(path,main=None,private=None,listen=None,peer=None,create=False,*,rpt=None):
    rpt=Rpt(path) if rpt is None else rpt; main=rpt.main_node(main); mainport=rpt.route(main)
    if not create:
        private=rpt.existing_private(private); actual=rpt.usrp(private); rpt.route(private)
        need(main!=private,'Main and private nodes must differ')
        need((listen is None or numeric(listen,65535)==actual[0]) and (peer is None or numeric(peer,65535)==actual[1]),'Configured audio endpoints differ from selected private node')
        listen,peer=actual; rpt.collisions(private,listen,peer); candidate=None
    else:
        # A plan, never an applied change. A new ID and pair of ports must
        # be explicitly supplied. No user identity or endpoint is invented.
        need(private is not None and listen is not None and peer is not None,'New private node and both ports must be explicitly selected')
        private=numeric(private); listen=numeric(listen,65535); peer=numeric(peer,65535)
        need(1000<=int(private)<=1999 and private!=main,'New node must be a distinct four-digit private node (1000–1999)')
        need(private not in rpt.sections and private not in rpt.sections['nodes'],'Requested private node number already configured')
        need(listen!=peer,'USRP ports must be distinct'); rpt.collisions(private,listen,peer)
        need('node-main' in rpt.templates,'ASL3 node-main template missing; cannot prepare a new node')
        need(rpt.headers['nodes'][0]==rpt.path,'Included [nodes] section requires manual transaction planning')
        # Do not inherit explicit automatic connection hooks. A proposed
        # stanza still needs live ASL3 validation and explicit approval.
        defaults=rpt.values('node-main')
        need(not any(defaults.get(k,'') is None or defaults.get(k,'').strip() for k in ('startup_macro','connpgm','discpgm','statpost_program','statpost_url')),'Template contains automatic actions; cannot safely plan a new private node')
        raw=rpt.files[rpt.path]; nl=b'\r\n' if b'\r\n' in raw else b'\n'; lines=raw.splitlines(keepends=True); insert=rpt.headers['nodes'][1]+1
        need(lines[insert-1].endswith(b'\n'),'Malformed nodes header')
        addr='127.0.0.1'+(':'+mainport if mainport else '')
        lines.insert(insert,f'{private} = radio@{addr}/{private},NONE ; AllTune2 private audio'.encode()+nl)
        stanza=f'\n; AllTune2 proposed private audio node\n[{private}](node-main)\nrxchannel = USRP/127.0.0.1:{listen}:{peer}\nduplex = 0\nlinktolink = no\nhangtime = 0\nalthangtime = 0\n'
        candidate=b''.join(lines); candidate+=b'' if candidate.endswith(b'\n') else nl; candidate+=stanza.encode().replace(b'\n',nl)
        check=Rpt(path,candidate); need(check.usrp(private)==(listen,peer) and check.route(private)==mainport,'Proposed private node failed validation')
        need(all(check.values(n)==rpt.values(n) for n in rpt.channels()),'Proposal would change an existing node')
    return {'main':main,'private':private,'host':'127.0.0.1','backend_listen':int(listen),'asterisk_listen':int(peer),'action':'propose-new' if create else 'reuse-existing','rpt_sha256':hashlib.sha256(rpt.files[rpt.path]).hexdigest(),'included_files':len(rpt.files)-1,'candidate_sha256':hashlib.sha256(candidate).hexdigest() if candidate else None,'live_socket_verification_required':True},candidate

BACKENDS={'bmtd':'bmtd/config/bmtd.ini','tgifd':'tgif/config/tgifd.ini','ipsc3d':'ipsc3/config/ipsc3d.ini','m17d':'m17d/config/m17d.ini','p25d':'p25d/config/p25d.ini','nxdnd':'nxdnd/config/nxdnd.ini','ysfd':'ysfd/config/ysfd.ini','dstard':'dstard/config/dstard.ini'}

def backend_plan(root, endpoint):
    # Only endpoint fields are proposed. Identities, credentials, gains and
    # targets are never copied from examples or reported in this plan.
    root=Path(root).absolute(); need(root.is_dir() and root.resolve()==root,'Unsafe application configuration root')
    result={}
    for name,rel in BACKENDS.items():
        live=root/rel; example=Path(str(live)+'.example')
        fields={'native_audio.usrp_host':endpoint['host'],'native_audio.usrp_listen_port':str(endpoint['backend_listen']),'native_audio.usrp_send_port':str(endpoint['asterisk_listen'])}
        if name in ('bmtd','tgifd','ipsc3d','m17d'):
            fields.update({'private_node.mynode':endpoint['main'],'private_node.private_node':endpoint['private']})
        need(example.is_file() and example.resolve()==example,'Missing or unsafe backend example: '+name)
        def read_cfg(path):
            need(path.is_file() and path.resolve()==path,'Missing or unsafe backend configuration: '+name)
            c=configparser.ConfigParser(interpolation=None,strict=True,inline_comment_prefixes=(';','#'))
            try: c.read_string(path.read_text(encoding='utf-8'))
            except configparser.Error: raise PlanError('Invalid backend configuration syntax: '+name) from None
            need(not c.defaults(),'Inherited backend settings require review: '+name)
            return c
        template=read_cfg(example)
        for k in fields:
            a,b=k.split('.',1); need(template.has_option(a,b),'Endpoint field absent from backend example: '+name+' '+k)
        if live.exists() or live.is_symlink():
            cfg=read_cfg(live); mismatch=[]
            for k,wanted in fields.items():
                a,b=k.split('.',1)
                actual=cfg.get(a,b,fallback='').strip().strip('"\'')
                if actual!=wanted: mismatch.append(k)
            result[name]={'action':'review-existing-endpoint' if mismatch else 'preserve-existing','different_fields':mismatch}
        else:
            result[name]={'action':'populate-new-endpoint','fields':fields}
    return result

def cli():
    p=argparse.ArgumentParser(description='Read-only ASL3 endpoint discovery and provisioning plan')
    p.add_argument('mode',choices=['discover','tuple','plan','verify']); p.add_argument('rpt',type=Path); p.add_argument('--main'); p.add_argument('--private'); p.add_argument('--listen'); p.add_argument('--peer'); p.add_argument('--create',action='store_true'); p.add_argument('--app-root',type=Path); p.add_argument('--station',action='store_true'); p.add_argument('--installer-plan',type=Path); p.add_argument('--auto-create',action='store_true'); a=p.parse_args()
    need(not a.create and not a.auto_create, 'Private ASL3 node provisioning prohibited; existing nodes only')
    need(a.app_root is None or a.mode=='plan','Application root is only supported in plan mode')
    need(not a.station or a.mode=='plan','Station discovery is only supported in plan mode')
    if a.mode=='tuple':
        need(a.private is not None and not a.create,'Explicit private node required'); r=Rpt(a.rpt); n=r.existing_private(a.private); listen,peer=r.usrp(n); r.collisions(n,listen,peer); print('127.0.0.1\t'+listen+'\t'+peer); return
    if a.mode=='verify':
        need(all(v is not None for v in (a.main,a.private,a.listen,a.peer)) and not a.create,'Explicit existing endpoint required')
    rpt=Rpt(a.rpt)
    if a.auto_create:
        need(a.mode=='plan' and a.installer_plan is not None and not a.create and not any((a.private,a.listen,a.peer)), 'Automatic creation is only available to normal setup without a configured private node')
        channels=rpt.channels()
        # Only a single verified local main node with no other local audio
        # channel is eligible. Ambiguous or existing USRP topologies are never
        # repurposed automatically.
        if len(channels)==1:
            main=rpt.main_node(a.main)
            need(main in channels,'Local main node unverified')
            reserved=set(rpt.sections)|set(rpt.values('nodes'))
            private=next((str(n) for n in range(1999,999,-1) if str(n) not in reserved),None)
            need(private is not None,'No unused local private node number')
            import socket
            # Verify a candidate loopback pair now; setup verifies the full
            # UDP inventory again immediately before installing the stanza.
            for offset in range(32):
                pair=(34001+offset,32001+offset)
                try:
                    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as first, socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as second:
                        first.bind(('127.0.0.1',pair[0]));second.bind(('127.0.0.1',pair[1]))
                except OSError:continue
                a.private=private;a.listen=str(pair[0]);a.peer=str(pair[1]);a.create=True;break
            need(a.create,'No available private USRP port pair; specify an explicit pair')
    result,candidate=plan(a.rpt,a.main,a.private,a.listen,a.peer,a.create,rpt=rpt)
    if a.installer_plan is not None:
        import os, stat
        need(a.mode=='plan' and os.geteuid()==0,'Installer plan requires root and plan mode')
        dest=a.installer_plan.absolute(); parent=dest.parent
        st=parent.lstat()
        need(parent.resolve()==parent and stat.S_ISDIR(st.st_mode) and st.st_uid==0 and not st.st_mode&0o077,'Installer plan output must be private')
        result['station_callsign']=rpt.station_callsign(result['main'])
        result['local_nodes']=sorted(rpt.channels())
        result['source_hashes']={str(p):hashlib.sha256(raw).hexdigest() for p,raw in rpt.files.items()}
        if candidate is not None:
            with dest.open('xb') as f:
                os.fchmod(f.fileno(),0o600); f.write(candidate); f.flush(); os.fsync(f.fileno())

    if a.mode=='verify': return
    if a.mode=='discover': need(not a.create,'Discovery cannot propose a new node'); print(result['main']+'\t'+result['private'])
    else:
        if a.app_root is not None: result['backend_endpoints']=backend_plan(a.app_root,result)
        if a.station: result['station_callsign']=rpt.station_callsign(result['main'])
        print(json.dumps(result,sort_keys=True))

if __name__=='__main__':
    try: cli()
    except PlanError as e: raise SystemExit('ERROR: '+str(e)) from None
    except (OSError,UnicodeError,ValueError,RuntimeError): raise SystemExit('ERROR: Unable to verify ASL3 configuration; private content suppressed.') from None
PYASTERISKPLAN
}
