#!/usr/bin/env python3
"""Shared native control sender for the AT2C1 protocol (development only).
No credentials or audio data; only loopback requests. A local acknowledgement
is not a remote network acceptance. Never retry an uncertain tune.
"""
import re
import secrets
import socket
import time

TARGET = re.compile(r'[0-9]{1,8}#?\Z', re.ASCII)
STATE = re.compile(rb'state:([1-9][0-9]{0,9}):([0-9]{1,8}#?):([12])\Z')


def normalize_target(target):
    if not TARGET.fullmatch(target):
        raise ValueError('Invalid native control target')
    digits = target.removesuffix('#')
    if not 0 <= int(digits) <= 16777215 or (int(digits)==0 and target.endswith('#')):
        raise ValueError('Invalid native control target')
    return str(int(digits)) + ('#' if target.endswith('#') else '')


def transaction(sock, command, args=b'', timeout=0.5):
    nonce = secrets.token_hex(16).encode('ascii')
    prefix = b'AT2C1 R ' + nonce + b' '
    request = b'AT2C1 ' + command + b' ' + nonce
    if args:
        request += b' ' + args
    sock.send(request)
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Native control outcome unverified')
        sock.settimeout(remaining)
        data = sock.recv(512)
        if data.startswith(prefix):
            return data[len(prefix):]


def query(sock, expected_pid):
    reply = transaction(sock, b'Q')
    m = STATE.fullmatch(reply)
    if not m or int(m[1]) != expected_pid:
        raise ValueError('Native control state unverified')
    return normalize_target(m[2].decode('ascii')), int(m[3])


def control(port, expected_pid, target=None, slot=None):
    if not 1 <= port <= 65535 or not 1 <= expected_pid <= 2147483647:
        raise ValueError('Invalid native control endpoint')
    if target is not None:
        target = normalize_target(target)
        if slot not in (1, 2):
            raise ValueError('Invalid native control slot')
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(('127.0.0.1', port))
        if target is not None:
            args = f'{time.monotonic_ns()} {expected_pid} {target} {slot}'.encode('ascii')
            if transaction(sock, b'T', args, timeout=3) != b'applied':
                raise ValueError('Native tune rejected or incomplete')
        actual = query(sock, expected_pid)
        if target is not None and actual != (target, slot):
            raise ValueError('Native tune target not confirmed')
        return actual


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('port', type=int)
    p.add_argument('pid', type=int)
    p.add_argument('target', nargs='?')
    p.add_argument('slot', nargs='?', type=int)
    a = p.parse_args()
    try:
        print(*control(a.port, a.pid, a.target, a.slot))
    except (OSError, ValueError) as e:
        p.exit(1, f'{e}\n')
