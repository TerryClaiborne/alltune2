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
    """Read only the ASL3 configuration evidence needed for an audio endpoint.

    Categories remain separate, in include/definition order. Asterisk permits
    repeated names (e.g. function tables); only competing audio definitions
    can invalidate an endpoint. Never execute directives or rewrite a file.
    """
    FIELDS=frozenset(('rxchannel','nodes','idrecording','idtalkover'))
    def __init__(self,path):
        self.path=Path(path).absolute();self.root=self.path.parent.resolve()
        self.sections={};self.files={};self.include_patterns={};self.current=None;self.read_count=0
        self.read(self.path,[])
    @staticmethod
    def is_node(name):
        return re.fullmatch(r'[1-9][0-9]{0,8}',name) is not None
    @staticmethod
    def lines(raw):
        # Asterisk block comments may contain otherwise valid node stanzas.
        depth=0
        for line in raw.decode('utf-8-sig').splitlines():
            text='';i=0
            while i<len(line):
                if depth:
                    if line.startswith(';--',i) and not line.startswith(';---',i):depth+=1;i+=3
                    elif line.startswith('--;',i):depth-=1;i+=3
                    else:i+=1
                elif line.startswith(';--',i) and not line.startswith(';---',i):depth+=1;i+=3
                elif line.startswith(r'\;',i):text+=';';i+=2
                elif line[i]==';':break
                else:text+=line[i];i+=1
                need(depth<=128,'Excessive nested configuration comments')
            if text.strip():yield text.strip()
        need(depth==0,'Unterminated configuration block comment')
    def read(self,path,stack):
        path=Path(path).absolute();resolved=path.resolve()
        need(resolved==path and resolved.is_relative_to(self.root) and path.is_file(),'Unsupported or unsafe configuration include')
        self.read_count+=1
        need(resolved not in stack and len(stack)<12 and self.read_count<=128,'Recursive or excessive configuration includes')
        raw=path.read_bytes();need(len(raw)<=2_000_000 and b'\0' not in raw,'Unsupported configuration size or encoding')
        need(path not in self.files or self.files[path]==raw,'Configuration include changed during discovery')
        self.files[path]=raw
        # Includes start in the most recent global category, but Asterisk
        # resumes the containing file's own category after the include.
        current=self.current
        for text in self.lines(raw):
            if text.startswith('#'):
                match=re.fullmatch(r'#(tryinclude|include)\s+(?:"([^"\n]+)"|<([^<>\n]+)>|([^\s"<>]+))',text,re.I)
                need(match is not None,'Unsupported configuration directive (no execution permitted)')
                p=Path(next(x for x in match.groups()[1:] if x is not None));base=p if p.is_absolute() else self.root/p
                need('..' not in p.parts and base.is_relative_to(self.root),'Include outside configuration directory')
                matches=sorted(glob.glob(str(base)))
                need(str(base) not in self.include_patterns or self.include_patterns[str(base)]==matches,'Configuration include set changed during discovery')
                self.include_patterns[str(base)]=matches
                need(matches or match[1].lower()=='tryinclude','Required configuration include missing')
                for file in matches:self.read(Path(file),stack+[resolved])
                continue
            if text.startswith('['):
                m=re.fullmatch(r'\[([^\]\n]+)\]\s*(?:\(([^()]+)\))?',text)
                need(m is not None,'Unsupported configuration section syntax')
                name=m[1].strip().lower();opt=(m[2] or '').strip()
                need(bool(name),'Empty configuration section')
                options=[x.strip() for x in opt.split(',')] if opt else []
                need(all(options) and len(options)<=32,'Invalid configuration template options')
                # Ordinary section additions target the first visible match;
                # template additions can explicitly include templates. Do not
                # guess the target of an unsupported qualified extension.
                if options and options[0].startswith('+'):
                    selector=options[0][1:].strip()
                    if selector.startswith('&'):selector=selector[1:].strip()
                    matches=self.sections.get(name,[])
                    if selector.lower()=='templates=include':pass
                    elif selector.lower()=='templates=restrict':matches=[c for c in matches if c['template']]
                    elif not selector:matches=[c for c in matches if not c['template']]
                    else:
                        # An unsupported qualifier may select any matching
                        # category; defer ambiguity to endpoint fields only.
                        need(bool(matches),'Extension of unknown configuration section')
                        current=self.current={'uncertain':tuple(matches)}
                        for parent in (x.lower() for x in options[1:] if x!='!'):
                            bases=self.sections.get(parent,[])
                            need(bool(bases),'Unknown inherited category in qualified extension')
                            for cat in matches:
                                for k in self.effective(bases[0]):cat['local'][k]=None
                        if '!' in options:
                            raise PlanError('Unsupported qualified template extension')
                        continue
                    need(bool(matches),'Extension of unknown configuration section')
                    current=self.current=matches[0]
                    options=options[1:]
                    if '!' in options:current['template']=True
                else:
                    current=self.current={'template':'!' in options,'values':{},'local':{}}
                    self.sections.setdefault(name,[]).append(current)
                for parent in (x.lower() for x in options if x!='!'):
                    # Asterisk copies the first matching category at the
                    # point of inheritance (templates or ordinary sections).
                    # Keep copies; later edits to a parent are not retroactive.
                    matches=self.sections.get(parent,[])
                    need(parent!=name and matches,'Unknown or recursive inherited category')
                    inherited=self.effective(matches[0])
                    for k,v in inherited.items():
                        d=current['values']
                        d[k]=None if k in d and d[k]!=v else v
                continue
            m=re.fullmatch(r'([^=]+?)\s*=>?\s*(.*)',text)
            if not m or current is None:continue
            key=m[1].strip().lower();value=m[2].strip()
            if key.startswith('\\'):key=key[1:]
            append=key.endswith('+')
            if append:key=key[:-1].strip()
            if key not in self.FIELDS and not key.isascii():continue
            if key not in self.FIELDS and not key.isdecimal():continue
            if 'uncertain' in current:
                for cat in current['uncertain']:cat['local'][key]=None
                continue
            d=current['local']
            if append:
                # Asterisk supports +=; never guess a constructed endpoint.
                d[key]=None
            else:d[key]=None if key in d and d[key]!=value else value
    @staticmethod
    def effective(cat):
        return {**cat['values'],**cat['local']}
    def values(self,name):
        active=[c for c in self.sections.get(name,[]) if not c['template']]
        need(len(active)==1,'Duplicate or missing active local node definition')
        return self.effective(active[0])
    def channels(self):
        channels={}
        for n,cats in self.sections.items():
            if not self.is_node(n) or not any(not c['template'] for c in cats):continue
            channels[n]=self.values(n).get('rxchannel','')
        need(all(v is not None for v in channels.values()),'Conflicting configured node audio endpoints')
        return channels
    def station_callsign(self,node):
        calls=set();values=self.values(node)
        for key in ('idrecording','idtalkover'):
            value=values.get(key)
            if value is None and key in values:return None
            m=re.fullmatch(r'\|i([A-Z0-9]{3,8})',value or '',re.I)
            if m:
                call=m[1].upper()
                if any(c.isdigit() for c in call) and any(c.isalpha() for c in call) and call not in ('N0CALL','TEST01'):calls.add(call)
        return next(iter(calls)) if len(calls)==1 else None
    def route(self,node,from_node=None):
        # ASL3 permits a custom route table via the node's 'nodes' setting.
        table=self.values(from_node or node).get('nodes','nodes')
        need(table is not None,'Conflicting inherited local node route table')
        cats=[c for c in self.sections.get(table.strip().lower(),[]) if not c['template']]
        need(bool(cats),'Missing selected local node route table')
        vals=[self.effective(c).get(node,'') for c in cats]
        # Accept normal ASL3 route flags and harmless comma whitespace.
        ports=[]
        for val in vals:
            need(val is not None,'Conflicting configured local node route')
            m=re.fullmatch(r'radio@127\.0\.0\.1(?::([0-9]+))?/'+node+r'\s*,\s*(?:NONE|NO)',val,re.I)
            need(m is not None,'Selected node has no verified local loopback route')
            ports.append(numeric(m[1],65535) if m[1] else None)
        need(all(p==ports[0] for p in ports),'Conflicting configured local node route')
        return ports[0]
    def usrp(self,node):
        val=self.channels().get(node,'');m=re.fullmatch(r'USRP/127\.0\.0\.1:([0-9]+):([0-9]+)',val,re.I)
        need(m is not None,'Selected private node has no explicit loopback USRP endpoint')
        listen,peer=(numeric(v,65535) for v in m.groups());need(listen!=peer,'USRP ports must be distinct');return listen,peer
    def collisions(self,private,listen,peer):
        for n,channel in self.channels().items():
            if n==private or not channel.lower().startswith('usrp/'):continue
            m=re.fullmatch(r'USRP/[^:]+:([0-9]+):([0-9]+)',channel,re.I)
            need(m is not None,'Other USRP endpoint format is unsupported; collision check unavailable')
            need(not ({int(listen),int(peer)} & {int(m[1]),int(m[2])}),'USRP port conflicts with another configured node')
    def main_node(self,requested=None):
        possible=[n for n,ch in self.channels().items() if ch and not ch.lower().startswith('usrp/')]
        if requested is not None:
            n=numeric(requested)
            need(n in possible,'Selected main node is not a verified non-USRP local node');return n
        need(bool(possible),'No existing non-USRP main node found')
        need(len(possible)==1,'Main node selection required: set MYNODE in AllTune2 config.ini')
        return possible[0]
    def existing_private(self,requested=None):
        if requested is not None:
            n=numeric(requested);self.usrp(n);return n
        possible=[n for n,ch in self.channels().items() if 1000<=int(n)<=1999 and ch.lower().startswith('usrp/')]
        need(bool(possible),'No existing private USRP node found; configure one through ASL3')
        need(len(possible)==1,'Private node selection required: set DVSWITCH_NODE in AllTune2 config.ini')
        self.usrp(possible[0]);return possible[0]

def plan(path,main=None,private=None,listen=None,peer=None,create=False,*,rpt=None):
    need(not create,'Private ASL3 node provisioning prohibited; existing nodes only')
    rpt=Rpt(path) if rpt is None else rpt;main=rpt.main_node(main)
    private=rpt.existing_private(private);actual=rpt.usrp(private)
    need(main!=private,'Main and private nodes must differ')
    # Both directions must be verified against the applicable route tables.
    rpt.route(private,from_node=main);rpt.route(main,from_node=private)
    need((listen is None or numeric(listen,65535)==actual[0]) and (peer is None or numeric(peer,65535)==actual[1]),'Configured audio endpoints differ from selected private node')
    listen,peer=actual;rpt.collisions(private,listen,peer)
    return {'main':main,'private':private,'host':'127.0.0.1','backend_listen':int(listen),'asterisk_listen':int(peer),'action':'reuse-existing','rpt_sha256':hashlib.sha256(rpt.files[rpt.path]).hexdigest(),'included_files':len(rpt.files)-1,'candidate_sha256':None,'live_socket_verification_required':True},None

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
        need(a.private is not None and not a.create,'Explicit private node required'); r=Rpt(a.rpt); n=r.existing_private(a.private); r.route(n,from_node=a.main); listen,peer=r.usrp(n); r.collisions(n,listen,peer); print('127.0.0.1\t'+listen+'\t'+peer); return
    if a.mode=='verify':
        need(all(v is not None for v in (a.main,a.private,a.listen,a.peer)) and not a.create,'Explicit existing endpoint required')
    rpt=Rpt(a.rpt)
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
        result['include_patterns']=rpt.include_patterns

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
