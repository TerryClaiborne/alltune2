#!/usr/bin/env python3
from pathlib import Path
import configparser, os, shutil, stat, sys, tempfile

# Line-preserving INI migration for AllTune2 backend configs.
# Usage: config_migrate.py LIVE EXAMPLE KIND
# KIND: bmtd|tgifd|ipsc3d|m17d

check_only = len(sys.argv)>1 and sys.argv[1]=='--check'
offset = 1 if check_only else 0
live=Path(sys.argv[1+offset]); example=Path(sys.argv[2+offset]); kind=sys.argv[3+offset].lower()
if kind not in {'bmtd','tgifd','ipsc3d','m17d'}: raise SystemExit('invalid kind')
if not live.is_file() or not example.is_file(): raise SystemExit('missing config or example')

old=live.read_text()
ex=example.read_text()

def parse(text):
    c=configparser.ConfigParser(interpolation=None, strict=True)
    c.optionxform=str.lower
    try:
        c.read_string(text)
    except configparser.Error:
        raise SystemExit("Invalid INI syntax or duplicate section/key; private content suppressed.") from None
    return c
oldcfg=parse(old); excfg=parse(ex)

# Capture legacy M17 values before obsolete sections are removed.
legacy={}
if kind=='m17d':
    mapping={
        'usrp_host':('usrp','host'), 'usrp_listen_port':('usrp','listen_port'),
        'usrp_send_port':('usrp','send_port'), 'rx_gain':('audio','rx_gain'),
        'tx_gain':('audio','tx_gain'), 'agc_enabled':('audio','agc_enabled'),
    }
    for nk,(sec,key) in mapping.items():
        if oldcfg.has_option(sec,key): legacy[nk]=oldcfg.get(sec,key,raw=True).strip()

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
    global lines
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
    global lines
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

# Remove known implementation-era user-facing sections.
if kind in {'bmtd','tgifd','ipsc3d'}:
    remove_section('tlv'); remove_section('mmdvm')
if kind=='m17d':
    for sec in ('usrp','audio','runtime'): remove_section(sec)
    remove_key('private_node','analog_bridge_service')
for k in ('asterisk_bin',): remove_key('private_node',k)

# Ensure every example key exists. Existing user values always win.
for sec in excfg.sections():
    for key,val in excfg.items(sec,raw=True):
        chosen=legacy.get(key,val) if kind=='m17d' and sec.lower()=='native_audio' else val
        set_if_missing(sec,key,chosen)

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
    print('UNCHANGED')
    raise SystemExit(0)
if check_only:
    print('NEEDS_MIGRATION')
    raise SystemExit(0)
st=live.stat()
fd,tmp=tempfile.mkstemp(prefix='.'+live.name+'.migrate-',dir=str(live.parent))
os.close(fd)
tmp=Path(tmp)
try:
    tmp.write_text(new)
    os.chown(tmp,st.st_uid,st.st_gid)
    os.chmod(tmp,stat.S_IMODE(st.st_mode))
    os.replace(tmp,live)
finally:
    if tmp.exists(): tmp.unlink()
print('MIGRATED')
