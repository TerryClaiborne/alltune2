"""Pure D-Star destination resolver. No network or private config I/O except caller-supplied lists."""
from dataclasses import dataclass
from pathlib import Path
import re, ipaddress

PORTS={'dplus':20001,'dextra':30001,'dcs':30051}
PREFIX={'REF':'dplus','XRF':'dextra','DCS':'dcs'}
LISTS={'dplus':'DPlus_Hosts.txt','dextra':'DExtra_Hosts.txt','dcs':'DCS_Hosts.txt'}
@dataclass(frozen=True)
class Destination:
    target:str; protocol:str; host:str; port:int; wire_target:str

def parse(raw):
    if not isinstance(raw,str):raise ValueError('Invalid D-Star reflector')
    m=re.fullmatch(r'(REF|XRF|DCS|XLX)([0-9A-Z]{3}) ?([A-Z])L?(?::(DPLUS|DEXTRA|DCS))?',raw)
    if not m:raise ValueError('Invalid D-Star reflector/module; use REF030EL or XLX123BL:DCS')
    prefix,num,module,choice=m.groups();choice=choice.lower() if choice else None
    if prefix!='XLX' and choice and choice!=PREFIX[prefix]:raise ValueError('D-Star reflector protocol mismatch')
    return prefix,num,module,choice

def host(raw):
    h=raw.lower().rstrip('.')
    try:
        v=ipaddress.ip_address(h)
    except ValueError:
        if re.fullmatch(r'[0-9.]+',h) or not re.fullmatch(r'(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',h):raise ValueError('Invalid D-Star host') from None
        return h
    if v.version!=4 or v.is_unspecified or v.is_loopback or v.is_multicast or v.is_link_local or v.is_reserved:raise ValueError('Invalid D-Star remote IPv4 host')
    return str(v)

def read_file(path,protocol):
    out=[]
    for line in Path(path).read_text(encoding='utf-8-sig',errors='strict').splitlines():
        fields=line.split('#',1)[0].strip().split()
        if not fields:continue
        if len(fields) not in (2,3) or (len(fields)==3 and fields[2].upper()!='L'):continue
        name=fields[0].upper()
        if not re.fullmatch(r'(REF|XRF|DCS|XLX)[0-9A-Z]{3}',name):continue
        if name[:3]!='XLX' and PREFIX[name[:3]]!=protocol:continue
        try:addr=host(fields[1])
        except ValueError:continue
        out.append((name,protocol,addr,len(fields)==3))
    return out

def read_lists(root, managed_file=None, local_root=None):
    rows=[]
    for protocol,name in LISTS.items():
        p=Path(root)/name
        original=read_file(p,protocol) if p.is_file() else []
        managed=managed_file(name) if managed_file is not None else None
        fresh=read_file(managed,protocol) if managed is not None else []
        fresh_names={x[0] for x in fresh}
        locked_names={x[0] for x in original if x[3]}
        # Locked private entries win. Do not discard old unmatched coverage.
        rows.extend(x for x in original if x[0] not in fresh_names or x[0] in locked_names)
        rows.extend(x for x in fresh if x[0] not in locked_names)
        for directory in dict.fromkeys((Path(root), Path(local_root) if local_root is not None else Path(root))):
            local=directory/(Path(name).stem+'Local.txt')
            if not local.is_file(): continue
            overrides=read_file(local,protocol)
            names={x[0] for x in overrides}
            rows=[x for x in rows if not (x[1]==protocol and x[0] in names)]
            rows.extend((n,proto,h,True) for n,proto,h,_ in overrides)
    # Local explicit XLX entries only: NAME PROTOCOL HOST. Avoid interpreting DMR XLXHosts as D-Star.
    for directory in dict.fromkeys((Path(root), Path(local_root) if local_root is not None else Path(root))):
        p=directory/'XLX_DStar_Hosts.txt'
        if not p.exists(): continue
        for line in p.read_text().splitlines():
            fields=line.split('#',1)[0].strip().split()
            if not fields:continue
            if len(fields)!=3 or not re.fullmatch(r'XLX[0-9A-Z]{3}',fields[0]) or fields[1].lower() not in PORTS:raise ValueError('Invalid explicit XLX D-Star host entry')
            rows.append((fields[0],fields[1].lower(),host(fields[2]),True))
    return rows

def resolve(raw,rows):
    prefix,num,module,choice=parse(raw);name=prefix+num
    protocols=[PREFIX[prefix]] if prefix!='XLX' else ([choice] if choice else list(PORTS))
    hits=set()
    for protocol in protocols:
        # Prefer an explicitly named XLX record; conventional aliases allowed only with explicit protocol.
        exact=[(h,locked) for n,p,h,locked in rows if p==protocol and n==name]
        if not exact and prefix=='XLX' and choice:
            alias=next(k for k,v in PREFIX.items() if v==protocol)+num
            exact=[(h,locked) for n,p,h,locked in rows if p==protocol and n==alias]
        if any(locked for h,locked in exact):exact=[(h,l) for h,l in exact if l]
        hits.update((protocol,h) for h,l in exact)
    if not hits and name=='REF030':hits.add(('dplus','ref030.dstargateway.org')) # previously verified external Parrot endpoint, public
    if not hits:raise ValueError('D-Star reflector not in private host lists; XLX requires an explicit protocol if not listed by XLX name')
    if len(hits)!=1:raise ValueError('Ambiguous D-Star reflector endpoint/protocol; specify XLX transport or resolve conflicting host entries')
    protocol,h=hits.pop();return Destination(raw,protocol,h,PORTS[protocol],name+' '+module)
