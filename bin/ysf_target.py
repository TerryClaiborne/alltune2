"""Pure resolver/configuration helper for native YSFD; not deployed yet.
No shell, no network I/O, no access to live INIs. Caller supplies private values.
Preserve UI selection separately from the daemon's restricted log target token.
"""
from dataclasses import dataclass
import hashlib
import ipaddress
import re
import math
from pathlib import Path

@dataclass(frozen=True)
class Destination:
    target: str
    protocol: str
    host: str
    port: int
    wire_target: str


def _port(value):
    if not re.fullmatch(r'[0-9]{1,5}', str(value)) or not 1 <= int(value) <= 65535:
        raise ValueError('Invalid YSF port')
    return int(value)


def _host(value):
    value = value.lower().rstrip('.')
    try:
        addr = ipaddress.ip_address(value)
        if addr.version != 4: raise ValueError('Only IPv4 YSF endpoints supported by current daemon')
        return str(addr)
    except ValueError:
        if not re.fullmatch(r'(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', value):
            raise ValueError('Invalid YSF host') from None
        if re.fullmatch(r'[0-9.]+', value): raise ValueError('Invalid IPv4 address') from None
        return value


def _fcs(room):
    room = room.upper().replace('-', '')
    if not re.fullmatch(r'FCS[0-9]{5}', room): raise ValueError('Invalid FCS room')
    return Destination(room, 'fcs', room[:6].lower()+'.xreflector.net', 62500, room)


def _direct(host, port):
    host = _host(host); port = _port(port)
    target = f'{host}:{port}'
    # CP28 daemon rejects colon and >40 characters. Keep UI target intact and
    # pass a distinct safe token for the log; observer must map this token back.
    token = f'{host}-{port}'
    if len(token)>40: token='YSF-'+hashlib.sha256(target.encode()).hexdigest()[:32]
    return Destination(target,'ysf',host,port,token)


def read_ysf_hosts(path):
    """Legacy semicolon list, ID;name;description;host;port;... .
    Do not silently select between conflicting IDs or names.
    """
    rows=[]
    for line in Path(path).read_text(encoding='utf-8-sig',errors='replace').splitlines():
        if not line.strip() or line.lstrip().startswith('#'): continue
        fields=[x.strip() for x in line.split(';')]
        if len(fields)<5 or not re.fullmatch(r'[0-9]{1,5}',fields[0]): continue
        try: host=_host(fields[3]);port=_port(fields[4])
        except ValueError: continue
        rows.append((fields[0].zfill(5),fields[1],host,port))
    if not rows: raise ValueError('YSF host list is empty or format not recognized')
    return rows


def read_fcs_rooms(path):
    rows=[]
    for line in Path(path).read_text(encoding='utf-8-sig',errors='replace').splitlines():
        if not line.strip() or line.lstrip().startswith('#'): continue
        fields=[x.strip() for x in line.split(';')]
        if len(fields)>=2 and re.fullmatch(r'FCS[0-9]{5}',fields[0],re.I):
            rows.append((fields[0].upper(),fields[1]))
    return rows


def is_local_parrot(raw):
    return re.fullmatch(r"(?:0{0,4}1|800001)",raw) is not None


def resolve(raw, ysf_rows=(), fcs_rows=()):
    raw=raw.strip()
    if not raw or len(raw)>260 or any(ord(x)<32 or ord(x)>126 for x in raw): raise ValueError('Invalid YSF target')
    if re.fullmatch(r'FCS[0-9]{3}-?[0-9]{2}',raw,re.I): return _fcs(raw)
    if re.fullmatch(r'9[0-9]{5}',raw): return _fcs('FCS'+raw[1:])
    if ':' in raw:
        if raw.count(':')!=1: raise ValueError('YSF requires hostname or IPv4 followed by port')
        return _direct(*raw.rsplit(':',1))
    idraw=raw[1:] if re.fullmatch(r'8[0-9]{5}',raw) else raw
    if re.fullmatch(r'[0-9]{1,5}',idraw):
        key=idraw.zfill(5)
        if key=='00001': return Destination(key,'parrot','127.0.0.1',1,key)
        matches={(h,p) for i,n,h,p in ysf_rows if i==key}
        if not matches: raise ValueError('YSF reflector ID not found')
        if len(matches)!=1: raise ValueError('Ambiguous YSF reflector ID')
        host,port=matches.pop(); return Destination(key,'ysf',host,port,key)
    ymatches={(i,h,p) for i,n,h,p in ysf_rows if raw.casefold()==n.casefold()}
    fmatches={i for i,n in fcs_rows if raw.casefold()==n.casefold()}
    if len(ymatches)+len(fmatches)!=1: raise ValueError('Unknown or ambiguous YSF/FCS room name')
    if fmatches:return _fcs(fmatches.pop())
    key,host,port=ymatches.pop();return Destination(key,'ysf',host,port,key)


def locator(latitude, longitude):
    """Six-character Maidenhead locator; no fabricated location."""
    lat,lon=float(latitude),float(longitude)
    if not math.isfinite(lat) or not math.isfinite(lon) or not -90<=lat<=90 or not -180<=lon<=180:
        raise ValueError('FCS location invalid')
    # Clamp the upper endpoints into the final valid cell.
    x=min(lon+180,math.nextafter(360,0)); y=min(lat+90,math.nextafter(180,0))
    a,b=int(x//20),int(y//10); x-=a*20;y-=b*10
    c,d=int(x//2),int(y);x-=2*c;y-=d
    e,f=min(23,int(x*12)),min(23,int(y*24))
    return f'{chr(65+a)}{chr(65+b)}{c}{d}{chr(65+e)}{chr(65+f)}'


def fcs_radio_id(value, subscriber_id=None):
    raw=str(value).strip()
    if re.fullmatch(r'[0-9]{1,7}',raw) and 1 <= int(raw) <= 9999999:
        return str(int(raw))
    # A 9-digit hotspot ID is a 7-digit subscriber plus a two-digit suffix.
    # Never infer a subscriber solely from an oversized integer: require
    # independent confirmation from the existing private gateway settings.
    base=str(subscriber_id or '').strip()
    if (re.fullmatch(r'[1-9][0-9]{8}',raw) and
            re.fullmatch(r'[1-9][0-9]{6}',base) and raw[:7]==base):
        return base
    raise ValueError('FCS radio ID is invalid or hotspot subscriber ID not confirmed')


def fcs_metadata(gateway, subscriber_id=None):
    # Do not add FCS fields to standard YSF; daemon rejects unknown keys.
    # Read only these fields; never print actual metadata on failure.
    try:
        ident=gateway['General'];info=gateway['Info']; out={}
        out['radio_id']=fcs_radio_id(ident['Id'],subscriber_id)
        for key,value,maximum in [('rx_frequency',info['RXFrequency'],999999999),('tx_frequency',info['TXFrequency'],999999999)]:
            if not re.fullmatch(r'[0-9]+',str(value).strip()) or not 1<=int(value)<=maximum: raise ValueError(key)
            out[key]=str(int(value))
        out['locator']=locator(info['Latitude'],info['Longitude'])
        return out
    except (KeyError,TypeError,ValueError,OverflowError):
        raise ValueError('FCS private metadata missing or invalid (check subscriber ID, frequencies and location)') from None
