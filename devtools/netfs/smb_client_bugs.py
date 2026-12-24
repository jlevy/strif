"""
Trigger two known bugs of the Linux SMB client on purpose, and check that locks survive them.

    uv run python devtools/netfs/smb_client_bugs.py --server-dir DIR --smb-conf FILE DIR_A DIR_B

DIR_A and DIR_B are one share, mounted twice with separate sessions. DIR is the same
directory on the server, and FILE the configuration of its Samba server. Both must be on this
machine; `sudo smbstatus` lists the open files. `loopback.sh smb` runs this.

- leaked handle: if a process is killed while it opens a file, the client can leave the file
  open on the server until the share is unmounted. If that file is the record of a lock that
  others wait for, an in-place delete never finishes, and the lock is unusable for good.
- phantom directory: if the client looks up a directory while another client deletes it, it
  can show that directory for good. A phantom `.<name>.locktmp` blocks the lock on that mount.

Each bug needs a lucky race. If none happens within the time limit, the result is
"NOT TESTED", which is not a failure; raise --seconds.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import os
import random
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import strif

# How long to let the open run before the kill. The right moment depends on the machine.
KILL_DELAYS_MS = [0, 0.2, 0.5, 1, 1.5, 2, 3, 5, 8, 14, 25, 44]
WAITERS = 6
WAIT_LIMIT_S = 120.0


def fork(action: Callable[[], None]) -> int:
    sys.stdout.flush()
    pid = os.fork()
    if pid == 0:
        code = 1
        try:
            action()
            code = 0
        except BaseException as exc:
            print(f"  {type(exc).__name__}: {exc}", flush=True)
        finally:
            sys.stdout.flush()
            os._exit(code)
    return pid


def exited_cleanly(pid: int) -> bool:
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0


def try_to_leak(dir_a: Path, dir_b: Path, name: str, delay_ms: float) -> strif.MkdirLock:
    """Take a lock through one mount and kill a process that opens its record in the other."""
    lock = strif.acquire_mkdir_lock(dir_a / name, timeout=30)
    record = f"{name}/owner-{lock.token}.json"
    # An open for writing makes the server ask this client before it answers the other one.
    fd = os.open(dir_a / record, os.O_RDWR)
    ready, tell = os.pipe()

    def open_record() -> None:
        os.write(tell, b"x")
        os.close(os.open(dir_b / record, os.O_RDONLY))

    pid = fork(open_record)
    os.read(ready, 1)
    time.sleep(delay_ms / 1000)
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    for each in (ready, tell, fd):
        os.close(each)
    return lock


def open_on_server(smb_conf: Path) -> str:
    sudo = [] if os.geteuid() == 0 else ["sudo"]
    command = [*sudo, "smbstatus", "-L", f"--configfile={smb_conf}"]
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout


def check_leaked_handle(args: argparse.Namespace) -> bool | None:
    end = time.monotonic() + args.seconds
    leaked: list[strif.MkdirLock] = []
    tries = 0
    while not leaked and time.monotonic() < end:
        locks: list[strif.MkdirLock] = []
        for delay_ms in KILL_DELAYS_MS:
            locks.append(try_to_leak(args.dir_a, args.dir_b, f"leak{tries}.lock", delay_ms))
            tries += 1
        time.sleep(2.5)  # The client closes handles that it still knows about after 1 s.
        opened = open_on_server(args.smb_conf)
        leaked = [lock for lock in locks if lock.token in opened]
        for lock in locks:
            if lock not in leaked:
                lock.release()
    if not leaked:
        print(f"leaked handle: NOT TESTED (no leak in {tries} tries)")
        return None
    lock = leaked[0]
    print(f"leaked handle: made one within {tries} tries; {WAITERS} processes wait", flush=True)

    def wait_for_lock(directory: Path) -> None:
        path = directory / lock.lock_path.name
        with strif.mkdir_lock(path, timeout=WAIT_LIMIT_S, poll_interval=0.01):
            pass

    waiters = [
        fork(functools.partial(wait_for_lock, directory))
        for directory in [args.dir_a, args.dir_b] * (WAITERS // 2)
    ]
    time.sleep(4)  # Long enough for each waiter to have read the record.
    began = time.monotonic()
    released = lock.release()
    took = time.monotonic() - began
    results = [exited_cleanly(pid) for pid in waiters]
    for other in leaked[1:]:
        other.release()
    ok = released and all(results)
    print(
        f"leaked handle: {'PASS' if ok else 'FAIL'} (released={released} after {took:.1f} s, "
        f"{sum(results)}/{WAITERS} waiters got the lock)"
    )
    return ok


def churn(path: Path, end: float) -> None:
    """Create, look up, use, and delete one directory as fast as possible."""
    rng = random.Random(os.getpid())
    child = path / str(os.getpid())
    while time.monotonic() < end:
        steps: list[Callable[[], object]] = [
            path.mkdir,
            path.lstat,
            child.mkdir,
            child.rmdir,
            path.lstat,
            path.rmdir,
        ]
        if rng.random() < 0.3:
            steps.append(lambda: os.listdir(path.parent))
        for step in steps:
            with contextlib.suppress(OSError):
                step()


def check_phantom_directory(args: argparse.Namespace) -> bool | None:
    end = time.monotonic() + args.seconds
    rounds = 0
    while time.monotonic() < end:
        name = f"phantom{rounds}.lock"
        rounds += 1
        stop = time.monotonic() + 3
        mounts = [args.dir_a, args.dir_b]
        pids = [
            fork(functools.partial(churn, mount / f".{name}.locktmp", stop)) for mount in mounts * 4
        ]
        for pid in pids:
            exited_cleanly(pid)
        time.sleep(2.5)  # Ordinary cached attributes expire after 1 s.
        for mount in mounts:
            locktmp = f".{name}.locktmp"
            if not os.path.lexists(mount / locktmp) or os.path.lexists(args.server_dir / locktmp):
                continue
            began = time.monotonic()
            try:
                released = strif.acquire_mkdir_lock(mount / name, timeout=15).release()
                detail = f"released={released} after {time.monotonic() - began:.1f} s"
            except (OSError, RuntimeError) as exc:
                released, detail = False, f"{type(exc).__name__}: {exc}"
            print(
                f"phantom directory: {'PASS' if released else 'FAIL'} "
                f"(made one in round {rounds}; {detail})"
            )
            return released
    print(f"phantom directory: NOT TESTED (none appeared in {rounds} rounds)")
    return None


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("dir_a", type=Path)
    parser.add_argument("dir_b", type=Path)
    parser.add_argument("--server-dir", type=Path, required=True)
    parser.add_argument("--smb-conf", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=90, help="time limit to trigger each bug")
    args = parser.parse_args()
    # The leak goes last: the leaked handle stays until the share is unmounted.
    results = [check_phantom_directory(args), check_leaked_handle(args)]
    return 1 if False in results else 0


if __name__ == "__main__":
    sys.exit(main())
