#!/usr/bin/env python3
"""Bounded root request. Fixed backend allowlist and inherited lifecycle authority. No shell."""
import importlib.util, json, os, re, stat, sys
from pathlib import Path

sys.dont_write_bytecode=True
BACKENDS = ('p25d', 'nxdnd', 'ysfd', 'dstard')

def request_for(kind, args):
    if kind=='all' and args==['snapshot']:
        return {'action':'snapshot'}
    if kind not in BACKENDS:
        raise RuntimeError('Invalid reflector backend')
    if len(args)==1 and args[0] in ('inventory','stop'):
        return {'action':args[0]}
    if len(args)!=2 or args[0] not in ('preflight','connect'):
        raise RuntimeError('Invalid reflector request')
    target=args[1]
    if kind in ('p25d','nxdnd'):
        if not (target.isascii() and target.isdigit() and 0<int(target)<=(0xffffff if kind=='p25d' else 65535)):
            raise RuntimeError('Invalid numeric reflector target')
        target=str(int(target))
    elif kind=='ysfd':
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_. /:-]{0,259}',target) or target!=target.strip():
            raise RuntimeError('Invalid YSF target')
    elif not re.fullmatch(r'(?:REF|XRF|DCS|XLX)[0-9A-Z]{3} ?[A-Z]L?(?::(?:DPLUS|DEXTRA|DCS))?',target) or target!=target.strip():
        raise RuntimeError('Invalid D-Star target')
    return {'action':args[0],'target':target}

def main():
    if os.geteuid()!=0: raise RuntimeError('Root transport required')
    args=sys.argv[1:]
    if not args: raise RuntimeError('Backend required')
    kind=args[0]; request=request_for(kind,args[1:])
    if not stat.S_ISREG(os.fstat(0).st_mode): raise RuntimeError('Lifecycle descriptor required on stdin')
    path=Path(__file__).resolve().parent/'alltune2-reflector-lifecycle.py'
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_nlink!=1 or st.st_mode&0o022:
        raise RuntimeError('Untrusted native lifecycle helper')
    spec=importlib.util.spec_from_file_location('reflector_lifecycle',path)
    module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    result=module.dispatch_snapshot(0) if kind=='all' else module.dispatch_request(kind,request,0)
    if not isinstance(result,dict) or type(result.get('ok')) is not bool: raise RuntimeError('Invalid native response')
    print(json.dumps(result))
if __name__=='__main__':
    try: main()
    except Exception as e: print(json.dumps({'ok':False,'message':str(e)[:500]})); sys.exit(1)
