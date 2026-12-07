#!/usr/bin/env python3
"""Read-only validation for native audio settings. Never print private values."""
import configparser
import math
import re
import sys
from pathlib import Path

KINDS = {'bmtd', 'tgifd', 'ipsc3d', 'm17d'}
TRUE = {'1', 'true', 'yes', 'on'}
FALSE = {'0', 'false', 'no', 'off'}
NUM = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z')

class Invalid(ValueError):
    pass

def validate(path, kind):
    if kind not in KINDS:
        raise Invalid('unknown native backend')
    try:
        raw = Path(path).read_bytes()
        if raw.startswith(b'\xef\xbb\xbf'):
            raise Invalid('INI must be UTF-8 without a byte-order mark')
        if b'\0' in raw:
            raise Invalid('INI contains a NUL byte')
        text = raw.decode('utf-8')
        cfg = configparser.ConfigParser(interpolation=None, strict=True, delimiters=('=',), empty_lines_in_values=False)
        cfg.optionxform = str
        cfg.read_string(text)
    except PermissionError:
        raise Invalid('INI permission denied; check ownership and directory access') from None
    except FileNotFoundError:
        raise Invalid('INI file not found') from None
    except OSError:
        raise Invalid('INI could not be read') from None
    except (UnicodeError, configparser.Error):
        raise Invalid('INI invalid; check encoding, section and key syntax') from None
    if cfg.defaults() or any('\n' in v for section in cfg.sections() for _, v in cfg.items(section, raw=True)):
        raise Invalid('INI inherited or multiline values are unsupported')
    # The generated permanent INI uses [native_audio]. M17's old [audio]
    # aliases are accepted only when unambiguous, as its C++ reader uses order.
    def setting(key, default):
        v = cfg.get('native_audio', key, fallback=None, raw=True)
        if kind == 'm17d' and key in {'rx_gain', 'tx_gain', 'agc_enabled'}:
            old = cfg.get('audio', key, fallback=None, raw=True)
            if old is not None and v is not None and old.strip() != v.strip():
                raise Invalid('conflicting legacy audio alias for ' + key)
            if v is None:
                v = old
        if v is None:
            return str(default)
        v = v.strip()
        if kind != 'm17d' and len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        return v
    def boolean(key, default):
        v = setting(key, default).lower()
        if v not in TRUE | FALSE:
            raise Invalid(key + ' must be true or false')
        return v in TRUE
    def number(key, default, lo, hi=None, integral=False, inclusive=False):
        v = setting(key, default)
        if not (re.fullmatch(r'[0-9]+', v) if integral else NUM.fullmatch(v)):
            raise Invalid(key + ' must be a finite ' + ('integer' if integral else 'number'))
        try:
            n = float(v)
        except (ValueError, OverflowError):
            raise Invalid(key + ' must be finite') from None
        if not math.isfinite(n) or (n < lo if inclusive else n <= lo) or (hi is not None and n > hi):
            raise Invalid(key + ' is outside its supported range')
        return n
    # All four backends now require native audio.
    enabled = boolean('enabled', 'true' if kind == 'm17d' else 'false')
    if not enabled:
        raise Invalid('native_audio.enabled must be true')
    if kind != 'm17d':
        port = cfg.get('control', 'rx_port', fallback='31103', raw=True).strip().strip('\"\'')
        if not re.fullmatch(r'[0-9]{1,5}', port) or not 1 <= int(port) <= 65535:
            raise Invalid('control.rx_port must be a valid UDP port')
        if kind == 'tgifd':
            slot = cfg.get('control', 'inbound_slot', fallback='2', raw=True).strip().strip('\"\'')
            if slot not in {'1','2'}:
                raise Invalid('control.inbound_slot must be 1 or 2')
    limit = 8.0 if kind == 'm17d' else None
    number('rx_gain', 2.5 if kind == 'm17d' else 1, 0, limit)
    number('tx_gain', 1, 0, limit)
    number('limiter', 22000 if kind == 'm17d' else 32700, 1, 32767, integral=True, inclusive=True)
    boolean('agc_enabled', 'false')
    number('agc_target_rms', 4500, 0)
    minimum = number('agc_min_gain', 0.25, 0)
    maximum = number('agc_max_gain', 4, 0)
    if maximum < minimum:
        raise Invalid('agc_max_gain must be at least agc_min_gain')
    number('agc_attack_ms', 60, 0)
    number('agc_release_ms', 500, 0)
    # The existing DMR parser treats zero as its default; do not silently
    # advertise zero as supported until that parser is changed and tested.
    number('agc_noise_gate_rms', 250, 0, inclusive=(kind == 'm17d'))
    number('agc_peak_limit', 22000, 0, 32767)
    if kind == 'ipsc3d':
        number('rx_playout_delay_ms', 120, 0, 1000, integral=True, inclusive=True)
        number('rx_end_hold_ms', 180, 0, 1000, integral=True, inclusive=True)

if __name__ == '__main__':
    try:
        if len(sys.argv) != 3:
            raise Invalid('usage: native-config-check BACKEND CONFIG')
        validate(sys.argv[2], sys.argv[1])
    except Invalid as e:
        print('INVALID: ' + str(e))
        raise SystemExit(1)
    print('OK')
