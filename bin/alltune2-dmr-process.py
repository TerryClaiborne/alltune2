#!/usr/bin/env python3
"""Private helper for exact executable discovery and PID-safe retirement."""
import os
import select
import signal
import sys


def matches(pid, executable):
    try:
        return os.readlink(f'/proc/{pid}/exe').removesuffix(' (deleted)') == executable
    except (FileNotFoundError, ProcessLookupError):
        return False
    except PermissionError:
        # These helpers launch the daemons as their own UID (root in ASL3).
        # A different UID can be hidden by ptrace policy; an unobservable
        # process of our own UID must fail the observation.
        try:
            if os.stat(f'/proc/{pid}').st_uid != os.geteuid():
                return False
        except FileNotFoundError:
            return False
        raise


def matching_pids(executable):
    return sorted(int(p) for p in os.listdir('/proc')
                  if p.isdecimal() and matches(int(p), executable))


def retire(pid, executable, grace):
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        return True
    try:
        # The pidfd pins the process identity across signal delivery.
        if not matches(pid, executable):
            return True
        poller = select.poll()
        poller.register(fd, select.POLLIN)
        for sig, wait_ms in ((signal.SIGTERM, grace), (signal.SIGKILL, 1000)):
            try:
                signal.pidfd_send_signal(fd, sig)
            except ProcessLookupError:
                return True
            if poller.poll(wait_ms):
                return True
        return False
    finally:
        os.close(fd)


def main():
    action, path, arg = sys.argv[1:]
    executable = os.path.realpath(path)
    if action == 'find':
        # A matching PID hint cannot rule out a second live instance.
        pids = matching_pids(executable)
        if len(pids) > 1:
            return 1
        if pids:
            print(pids[0])
        return 0
    if action == 'stop':
        pids = matching_pids(executable)
        if len(pids) > 1:
            # A duplicate daemon is an ambiguous owner, not a normal stop.
            return 1
        if pids and not retire(pids[0], executable, int(arg)):
            return 1
        return int(bool(matching_pids(executable)))
    return 2


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, AttributeError):
        sys.exit(1)
