#!/usr/bin/env python3
"""Shared synchronous root transport. Fixed backend allowlist; controller
independently verifies the lock owner and passed descriptor. No shell."""
import array, json, os, re, socket, stat, sys
from pathlib import Path

BACKENDS = ('p25d', 'nxdnd', 'ysfd', 'dstard')

def request_for(kind, args):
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
    socket_path=Path('/run')/('alltune2-'+kind)/(kind+'-control.sock')
    if not stat.S_ISREG(os.fstat(0).st_mode): raise RuntimeError('Lifecycle descriptor required on stdin')
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
        s.settimeout(120); s.connect(str(socket_path))
        payload=(json.dumps(request)+'\n').encode()
        n=s.sendmsg([payload],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array('i',[0]))])
        if n<len(payload): s.sendall(payload[n:])
        s.shutdown(socket.SHUT_WR)
        out=b''
        while not out.endswith(b'\n') and len(out)<=8192:
            part=s.recv(4096)
            if not part: break
            out+=part
    if len(out)>8192 or not out.endswith(b'\n'): raise RuntimeError('Incomplete '+kind.upper()+' controller response')
    result=json.loads(out)
    if not isinstance(result,dict) or type(result.get('ok')) is not bool: raise RuntimeError('Invalid '+kind.upper()+' controller response')
    print(json.dumps(result))
if __name__=='__main__':
    try: main()
    except Exception as e: print(json.dumps({'ok':False,'message':str(e)[:500]})); sys.exit(1)
