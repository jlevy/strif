"""
Cross-host checks for ``strif.mkdir_lock``. Standard library plus ``strif`` only.

``verify_network_fs.py`` compares ``CLOCK_MONOTONIC`` times, which only works on one host.
Here a TCP witness orders events instead, so no clocks are compared. A worker sends "enter"
after acquiring and "leave" before releasing, and waits for each reply. With a correct lock,
no worker enters while another is still inside. A holder killed by ``SIGKILL`` drops its
connection without sending "leave", which ends its hold.

Run ``serve`` on one machine, then ``work`` on every host that mounts the drive, then
``stats``. ``hold``, ``try``, ``release``, and ``info`` each perform one lock action, for
manual tests. See ``docs/network-fs-qa.md``.
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import json
import os
import random
import signal
import socket
import socketserver
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, TextIO, final

import strif
from strif import mkdir_locking

# How long to wait for a killed holder's connection to drop before calling an overlap real.
DROP_GRACE_S = 10.0


@final
class WitnessState:
    """Who is inside each room, and what has been observed there."""

    def __init__(self) -> None:
        self.changed = threading.Condition()
        self.inside: dict[str, dict[int, str]] = collections.defaultdict(dict)
        self.left: set[int] = set()
        self.stats: dict[str, collections.Counter[str]] = collections.defaultdict(
            collections.Counter
        )
        self._serial = 0

    def enter(self, room: str, who: str) -> int:
        with self.changed:
            others = dict(self.inside[room])
            self._serial += 1
            hold = self._serial
            self.inside[room][hold] = who
            self.stats[room]["holds"] += 1
            self.stats[room][f"holds_on_{who.split(':')[0]}"] += 1
        if others:
            threading.Thread(target=self._judge, args=(room, others, who), daemon=True).start()
        return hold

    def leave(self, room: str, hold: int) -> None:
        with self.changed:
            self.left.add(hold)
            self.inside[room].pop(hold, None)
            self.changed.notify_all()

    def dropped(self, room: str, hold: int) -> None:
        with self.changed:
            self.inside[room].pop(hold, None)
            self.stats[room]["killed_inside"] += 1
            self.changed.notify_all()

    def _judge(self, room: str, others: dict[int, str], who: str) -> None:
        """Excuse an earlier holder only if its connection drops without a "leave"."""
        deadline = time.monotonic() + DROP_GRACE_S
        with self.changed:
            while any(h in self.inside[room] for h in others) and time.monotonic() < deadline:
                self.changed.wait(0.1)
            for hold, name in others.items():
                if hold in self.left or hold in self.inside[room]:
                    self.stats[room]["violations"] += 1
                    print(f"VIOLATION {room}: {who} entered while {name} was inside", flush=True)
                else:
                    self.stats[room]["excused_killed"] += 1

    def summary(self, room: str) -> str:
        with self.changed:
            base = {"holds": 0, "violations": 0, "killed_inside": 0, "excused_killed": 0}
            return json.dumps(
                {**base, **self.stats[room], "still_inside": len(self.inside[room])},
                sort_keys=True,
            )


STATE = WitnessState()


class WitnessHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        current: tuple[str, int] | None = None
        try:
            for raw in self.rfile:
                op, room, who = raw.decode().split()
                reply = "ok"
                if op == "enter":
                    current = (room, STATE.enter(room, who))
                elif op == "leave" and current is not None:
                    STATE.leave(*current)
                    current = None
                elif op == "stats":
                    reply = STATE.summary(room)
                self.wfile.write(f"{reply}\n".encode())
        except (ConnectionError, ValueError):
            pass
        finally:
            if current is not None:
                STATE.dropped(*current)


@final
class WitnessServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 128


def connect(address: str) -> TextIO:
    host, port = address.rsplit(":", 1)
    sock = socket.create_connection((host, int(port)), timeout=60)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return sock.makefile("rw", encoding="utf-8")


def ask(conn: TextIO, message: str) -> str:
    conn.write(message + "\n")
    conn.flush()
    reply = conn.readline()
    if not reply:
        raise ConnectionError("witness closed the connection")
    return reply.strip()


def mount_fstype(path: Path) -> str:
    """Return the filesystem type of the mount that holds ``path``."""
    best_mount, best_type = "", "unknown"
    resolved = path.resolve()
    for line in Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines():
        before, after = line.split(" - ", 1)
        mount = before.split()[4]
        if resolved.is_relative_to(mount) and len(mount) >= len(best_mount):
            best_mount, best_type = mount, after.split()[0]
    return best_type


def _worker(args: argparse.Namespace, deadline: float, errors: Path) -> None:
    rng = random.Random(os.getpid() ^ time.time_ns())
    who = f"{args.name}:{os.getpid()}"
    conn = connect(args.witness)
    while time.monotonic() < deadline:
        lock: contextlib.AbstractContextManager[Any] = (
            contextlib.nullcontext()
            if args.broken_lock
            else strif.mkdir_lock(args.lock, timeout=args.timeout, poll_interval=0.02)
        )
        try:
            with lock:
                ask(conn, f"enter {args.room} {who}")
                time.sleep(rng.uniform(0.001, 0.02))
                if rng.random() < args.die_holding:
                    os.kill(os.getpid(), signal.SIGKILL)
                ask(conn, f"leave {args.room} {who}")
        except Exception as exc:  # noqa: BLE001 - every failure is reported by the coordinator
            with errors.open("a", encoding="utf-8") as fh:
                fh.write(f"{type(exc).__name__}: {exc}\n")
            conn = connect(args.witness)
        time.sleep(rng.uniform(0.0, 0.02))


def cmd_work(args: argparse.Namespace) -> int:
    """Contend for one lock from this host, optionally killing workers at random."""
    fstype = mount_fstype(args.lock.parent)
    if args.fstype and fstype != args.fstype:
        print(
            f"{args.lock.parent} is {fstype}, expected {args.fstype}. Is it mounted?",
            file=sys.stderr,
        )
        return 2
    errors = Path(tempfile.mkdtemp(prefix="strif-witness-")) / "errors"
    deadline = time.monotonic() + args.seconds
    rng = random.Random()

    def spawn() -> int:
        pid = os.fork()
        if pid == 0:
            try:
                _worker(args, deadline, errors)
            except BaseException as exc:  # noqa: BLE001 - a worker must not fail silently
                with errors.open("a", encoding="utf-8") as fh:
                    fh.write(f"worker died: {type(exc).__name__}: {exc}\n")
            finally:
                os._exit(0)
        return pid

    def next_kill() -> float:
        if args.kill_every <= 0:
            return deadline
        return time.monotonic() + rng.uniform(0.5, 1.5) * args.kill_every

    workers = [spawn() for _ in range(args.procs)]
    kills = 0
    kill_at = next_kill()
    while time.monotonic() < deadline:
        time.sleep(0.05)
        if time.monotonic() >= kill_at:
            os.kill(rng.choice(workers), signal.SIGKILL)
            kill_at = next_kill()
        for slot, pid in enumerate(workers):
            if os.waitpid(pid, os.WNOHANG)[0] == pid and time.monotonic() < deadline:
                kills += 1
                workers[slot] = spawn()
    for pid in workers:
        with contextlib.suppress(ChildProcessError):
            os.waitpid(pid, 0)
    if not args.broken_lock:
        # Only this host can reclaim a worker that died holding the lock near the end, and
        # the other hosts may be waiting for it.
        try:
            with strif.mkdir_lock(args.lock, timeout=args.timeout, poll_interval=0.02):
                pass
        except Exception as exc:  # noqa: BLE001
            with errors.open("a", encoding="utf-8") as fh:
                fh.write(f"final acquire: {type(exc).__name__}: {exc}\n")
    lines = errors.read_text(encoding="utf-8").splitlines() if errors.exists() else []
    print(json.dumps({"host": args.name, "fstype": fstype, "kills": kills, "errors": lines[:5]}))
    return 1 if lines else 0


def cmd_hold(args: argparse.Namespace) -> int:
    held = strif.acquire_mkdir_lock(args.lock, timeout=args.timeout)
    print(json.dumps({"held": held.token, "pid": os.getpid()}), flush=True)
    time.sleep(args.seconds)
    print(json.dumps({"released": held.release()}), flush=True)
    return 0


def cmd_try(args: argparse.Namespace) -> int:
    result: dict[str, Any]
    try:
        held = strif.acquire_mkdir_lock(args.lock, timeout=args.timeout)
        held.release()
        result = {"result": "acquired"}
    except strif.LockTimeoutError as exc:
        result = {"result": "timeout", "holder_state": exc.holder_state}
    except OSError as exc:
        result = {"result": type(exc).__name__, "detail": str(exc)}
    print(json.dumps(result))
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    lock: Path = args.lock
    parent = lock.parent
    info: dict[str, object] = {
        "fstype": mount_fstype(parent),
        "verified_local": mkdir_locking._is_verified_local_filesystem(parent),  # pyright: ignore[reportPrivateUsage]
        "entries": sorted(os.listdir(lock)) if lock.exists() else None,
    }
    print(json.dumps(info))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").strip().splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="run the witness")
    serve.add_argument("--port", type=int, default=7777)

    stats = commands.add_parser("stats", help="print a room's totals; exit 1 on any violation")
    work = commands.add_parser("work", help="contend for a lock from this host")
    for sub in (stats, work):
        sub.add_argument("--witness", required=True, metavar="HOST:PORT")
        sub.add_argument("--room", default="default", help="name shared by all hosts in one run")

    hold = commands.add_parser("hold", help="acquire, wait, release")
    attempt = commands.add_parser("try", help="attempt to acquire once")
    release = commands.add_parser("release", help="operator release by token")
    info = commands.add_parser("info", help="show how strif classifies the mount")
    for sub in (work, hold, attempt, release, info):
        sub.add_argument("lock", type=Path)
    for sub in (work, hold):
        sub.add_argument("--seconds", type=float, default=30.0)
    for sub, timeout in ((work, 60.0), (hold, 60.0), (attempt, 5.0)):
        sub.add_argument("--timeout", type=float, default=timeout)
    release.add_argument("--token", required=True)

    work.add_argument("--name", default=socket.gethostname())
    work.add_argument("--procs", type=int, default=4)
    work.add_argument("--kill-every", type=float, default=0.0, help="mean seconds between SIGKILLs")
    work.add_argument(
        "--die-holding", type=float, default=0.0, help="chance that a worker dies during a hold"
    )
    work.add_argument("--fstype", help="fail unless the lock is on this filesystem type")
    work.add_argument("--broken-lock", action="store_true", help="negative probe: use no lock")
    args = parser.parse_args()

    match args.command:
        case "serve":
            WitnessServer(("0.0.0.0", args.port), WitnessHandler).serve_forever()
        case "stats":
            summary = ask(connect(args.witness), f"stats {args.room} -")
            print(summary)
            return 1 if json.loads(summary)["violations"] else 0
        case "release":
            print(json.dumps({"released": strif.release_mkdir_lock(args.lock, token=args.token)}))
        case "work":
            return cmd_work(args)
        case "hold":
            return cmd_hold(args)
        case "try":
            return cmd_try(args)
        case _:
            return cmd_info(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
