"""
Self-contained network-filesystem verification harness for ``strif.mkdir_lock``.

Exercises ``strif.mkdir_lock`` across one or more mount paths pointing to the same
underlying directory (for example, two independent loopback NFS ``nosharecache``
mounts, two CIFS/SMB mounts, or a live cloud network drive):

1. **Multi-process CLOCK_MONOTONIC overlap oracle** — workers record ``(enter, leave)``
   hold intervals in process-local memory and return them to the coordinator. Because
   ``CLOCK_MONOTONIC`` is system-wide on one host, overlapping intervals prove a
   mutual-exclusion failure directly without conflating lock exclusion with NFS/SMB
   file-data cache coherence.
2. **Multi-process SIGKILL crash-recovery stress** — workers contend across the
   provided mount paths while the coordinator kills random workers with ``SIGKILL``
   and respawns replacements, checking for zero hold overlaps, zero wedges, and
   clean post-kill re-acquisition.
3. **Live mount invariant checks** — verifies ``Q3`` non-local filesystem detection
   (when ``--expect-non-local`` is passed), ``Q5`` foreign-sibling owner retirement,
   operator token release, and measured uncontended ``fsync=True`` vs ``fsync=False``
   cycle latency.
4. **Known-failure negative probe** (``--self-test-broken-lock``) — runs the overlap
   oracle against a deliberately broken no-op lock and verifies the oracle detects
   overlapping holds and fails loudly.
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import errno
import json
import logging
import multiprocessing
import os
import random
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
import traceback
import uuid
from collections.abc import Callable, Generator
from dataclasses import asdict, dataclass
from multiprocessing.process import BaseProcess
from pathlib import Path
from typing import Any

import strif
from strif import mkdir_locking


@dataclass(frozen=True)
class OverlapResult:
    mounts: list[str]
    processes: int
    holds_per_process: int
    expected_holds: int
    completed_holds: int
    overlaps: int
    broken_lock: bool
    error: str | None = None


@dataclass(frozen=True)
class SigkillResult:
    mounts: list[str]
    workers: int
    duration_seconds: float
    completed_holds: int
    kills: int
    overlaps: int
    recovery_ms: float
    error: str | None = None


@dataclass(frozen=True)
class InvariantResult:
    mount: str
    is_verified_local_fs: bool
    expect_non_local: bool
    foreign_sibling_retired: bool
    operator_release_ok: bool
    median_fsync_true_ms: float
    median_fsync_false_ms: float
    error: str | None = None


def count_overlaps(per_worker: list[list[tuple[float, float]]]) -> int:
    """Count overlapping ``(enter, leave)`` hold intervals belonging to distinct workers."""
    intervals = sorted(
        (enter, leave, worker_id)
        for worker_id, held in enumerate(per_worker)
        for enter, leave in held
    )
    overlaps = 0
    latest_leave = float("-inf")
    latest_worker = -1
    for enter, leave, worker_id in intervals:
        if enter < latest_leave and worker_id != latest_worker:
            overlaps += 1
        if leave > latest_leave:
            latest_leave = leave
            latest_worker = worker_id
    return overlaps


class _RingLogHandler(logging.Handler):
    def __init__(self, maxlen: int = 8) -> None:
        super().__init__(level=logging.DEBUG)
        self.messages: collections.deque[str] = collections.deque(maxlen=maxlen)

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(self.format(record))


def _overlap_worker(
    args: tuple[str, int, float, float, float, bool, bool],
) -> tuple[list[tuple[float, float]], str | None]:
    lock_path_str, holds, hold_seconds, gap_max_seconds, acquire_timeout, fsync, broken_lock = args
    lock_path = Path(lock_path_str)
    intervals: list[tuple[float, float]] = []
    rng = random.Random(os.getpid() ^ int(time.monotonic_ns()))
    ring = _RingLogHandler()
    ml_logger = logging.getLogger("strif.mkdir_locking")
    ml_logger.setLevel(logging.DEBUG)
    ml_logger.addHandler(ring)

    try:
        for _ in range(holds):
            try:
                if broken_lock:
                    enter = time.monotonic()
                    time.sleep(hold_seconds)
                    leave = time.monotonic()
                    intervals.append((enter, leave))
                else:
                    with strif.mkdir_lock(
                        lock_path,
                        timeout=acquire_timeout,
                        poll_interval=0.01,
                        fsync=fsync,
                    ):
                        enter = time.monotonic()
                        time.sleep(hold_seconds)
                        leave = time.monotonic()
                        intervals.append((enter, leave))
            except Exception as exc:  # noqa: BLE001 - harness records failure for coordinator
                tb = traceback.format_exc().strip().splitlines()
                tail = " | ".join(line.strip() for line in tb[-4:])
                debug_tail = " ; ".join(ring.messages)
                extra = f" debug=[{debug_tail}]" if debug_tail else ""
                return (
                    intervals,
                    f"pid={os.getpid()} mount={lock_path.parent} holds={len(intervals)} "
                    f"{type(exc).__name__}: {exc} [{tail}]{extra}",
                )
            if gap_max_seconds > 0:
                time.sleep(rng.uniform(0.0, gap_max_seconds))
        return intervals, None
    finally:
        ml_logger.removeHandler(ring)


def run_overlap_oracle(
    mounts: list[Path],
    *,
    processes: int = 4,
    holds: int = 40,
    hold_seconds: float = 0.004,
    gap_max_seconds: float = 0.006,
    acquire_timeout: float = 60.0,
    time_limit: float = 300.0,
    fsync: bool = True,
    broken_lock: bool = False,
) -> OverlapResult:
    """Run the multi-process CLOCK_MONOTONIC hold-interval overlap oracle across mounts."""
    if not mounts:
        raise ValueError("At least one mount path is required")
    if processes < 2:
        raise ValueError("At least 2 processes are required to test mutual exclusion")

    run_id = uuid.uuid4().hex[:10]
    lock_name = f"strif-oracle-{run_id}.lock"
    lock_paths = [str(mounts[i % len(mounts)] / lock_name) for i in range(processes)]

    worker_args = [
        (lp, holds, hold_seconds, gap_max_seconds, acquire_timeout, fsync, broken_lock)
        for lp in lock_paths
    ]
    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(processes=processes) as pool:
        results: list[tuple[list[tuple[float, float]], str | None]]
        pending = pool.map_async(_overlap_worker, worker_args)
        try:
            results = pending.get(timeout=time_limit)
        except multiprocessing.TimeoutError:
            # A worker can block in the kernel, where the lock timeout cannot reach it.
            results = [([], f"workers did not finish within {time_limit:g} s")]

    per_worker = [intervals for intervals, _ in results]
    errors = [err for _, err in results if err is not None]
    # Surface root-cause non-timeout worker errors before secondary LockTimeoutErrors.
    errors.sort(key=lambda e: ("LockTimeoutError:" in e,))
    first_error = " || ".join(errors) if errors else None
    completed = sum(len(intervals) for intervals in per_worker)
    overlaps = count_overlaps(per_worker)

    # Best-effort cleanup of any leftover lock dir or locktmp on failure.
    locktmp = mounts[0] / f".{lock_name}.locktmp"
    if locktmp.exists():
        shutil.rmtree(locktmp, ignore_errors=True)
    leftover = mounts[0] / lock_name
    if leftover.exists():
        shutil.rmtree(leftover, ignore_errors=True)

    return OverlapResult(
        mounts=[str(m) for m in mounts],
        processes=processes,
        holds_per_process=holds,
        expected_holds=processes * holds,
        completed_holds=completed,
        overlaps=overlaps,
        broken_lock=broken_lock,
        error=first_error,
    )


def _sigkill_worker(
    lock_path_str: str,
    log_path_str: str,
    stop_file_str: str,
    acquire_timeout: float,
    fsync: bool,
) -> None:
    lock_path = Path(lock_path_str)
    log_path = Path(log_path_str)
    stop_file = Path(stop_file_str)
    pid = os.getpid()
    rng = random.Random(pid ^ int(time.monotonic_ns()))

    with log_path.open("a", encoding="utf-8", buffering=1) as log_fh:
        while not stop_file.exists():
            try:
                with strif.mkdir_lock(
                    lock_path,
                    timeout=acquire_timeout,
                    poll_interval=0.01,
                    fsync=fsync,
                ):
                    enter = time.monotonic()
                    log_fh.write(f"E {pid} {enter:.9f}\n")
                    log_fh.flush()
                    time.sleep(rng.uniform(0.002, 0.012))
                    leave = time.monotonic()
                    log_fh.write(f"L {pid} {enter:.9f} {leave:.9f}\n")
                    log_fh.flush()
            except Exception as exc:  # noqa: BLE001
                log_fh.write(f"X {pid} {type(exc).__name__}: {exc}\n")
                log_fh.flush()
                return
            time.sleep(rng.uniform(0.0, 0.005))


def _parse_sigkill_logs(
    log_dir: Path,
    kill_times: dict[int, float],
) -> tuple[int, int, str | None]:
    """
    Parse worker logs into ``(completed_holds, overlaps, first_error)``.

    For a hold that completed normally (``L pid enter leave``), its exact interval is
    ``(enter, leave)``. For a worker killed mid-hold (``E pid enter`` with no matching
    ``L``), the worker was guaranteed alive until at least ``kill_times[pid]`` (before
    ``SIGKILL`` was sent), so ``(enter, kill_times[pid])`` is also checked for overlap.
    """
    per_worker: dict[int, list[tuple[float, float]]] = {}
    pending_enter: dict[int, float] = {}
    completed = 0
    first_error: str | None = None

    for log_file in sorted(log_dir.glob("worker-*.log")):
        for raw_line in log_file.read_text(encoding="utf-8").splitlines():
            parts = raw_line.split(" ", 3)
            if not parts:
                continue
            tag = parts[0]
            if tag == "E" and len(parts) == 3:
                pid = int(parts[1])
                pending_enter[pid] = float(parts[2])
            elif tag == "L" and len(parts) == 4:
                pid = int(parts[1])
                enter = float(parts[2])
                leave = float(parts[3])
                pending_enter.pop(pid, None)
                per_worker.setdefault(pid, []).append((enter, leave))
                completed += 1
            elif tag == "X" and first_error is None:
                first_error = raw_line

    for pid, enter in pending_enter.items():
        kill_ts = kill_times.get(pid)
        if kill_ts is not None and kill_ts > enter:
            per_worker.setdefault(pid, []).append((enter, kill_ts))

    overlaps = count_overlaps(list(per_worker.values()))
    return completed, overlaps, first_error


_TRACED_CALLS = ("mkdir", "rename", "rmdir", "lstat", "listdir", "unlink", "open", "fsync", "utime")


@contextlib.contextmanager
def _trace_os_calls(trace: list[tuple[float, float, str]]) -> Generator[None]:
    """Record (start, seconds, description) of the filesystem calls made in this process."""
    originals = {name: getattr(os, name) for name in _TRACED_CALLS}
    began = time.monotonic()

    def traced(name: str, original: Callable[..., Any]) -> Callable[..., Any]:
        def call(*args: Any, **kwargs: Any) -> Any:
            start = time.monotonic()
            outcome = "ok"
            try:
                return original(*args, **kwargs)
            except OSError as exc:
                outcome = errno.errorcode.get(exc.errno or 0, "OSError")
                raise
            finally:
                target = Path(args[0]).name if isinstance(args[0], (str, Path)) else ""
                seconds = time.monotonic() - start
                trace.append(
                    (round(start - began, 3), round(seconds, 3), f"{name} {target} {outcome}")
                )

        return call

    try:
        for name, original in originals.items():
            setattr(os, name, traced(name, original))
        yield
    finally:
        for name, original in originals.items():
            setattr(os, name, original)


def _describe_stall(
    trace: list[tuple[float, float, str]], mounts: list[Path], lock_name: str
) -> str:
    """Summarize a failed recovery: its slowest and last calls, and what each mount shows."""

    def listing(path: Path) -> str:
        try:
            return str(sorted(os.listdir(path)))
        except OSError as exc:
            return errno.errorcode.get(exc.errno or 0, "OSError")

    lines = [f"  recovery made {len(trace)} filesystem calls (start s, seconds, call):"]
    lines += [f"    slow {call}" for call in sorted(trace, key=lambda c: -c[1])[:6]]
    lines += [f"    first {call}" for call in trace[:12]]
    lines += [f"    last {call}" for call in trace[-12:]]
    for mount in mounts:
        lines.append(
            f"  {mount}: lock={listing(mount / lock_name)} "
            f"locktmp={listing(mount / f'.{lock_name}.locktmp')}"
        )
    return "\n".join(lines)


def run_sigkill_stress(
    mounts: list[Path],
    *,
    workers: int = 6,
    duration_seconds: float = 6.0,
    kill_interval_min: float = 0.06,
    kill_interval_max: float = 0.18,
    acquire_timeout: float = 30.0,
    fsync: bool = True,
) -> SigkillResult:
    """Run concurrent workers across mounts while randomly SIGKILLing holders."""
    if os.name == "nt":
        raise RuntimeError("SIGKILL stress harness requires POSIX")
    if not mounts:
        raise ValueError("At least one mount path is required")

    run_id = uuid.uuid4().hex[:10]
    lock_name = f"strif-sigkill-{run_id}.lock"
    ctx = multiprocessing.get_context("spawn")
    rng = random.Random(int(time.monotonic_ns()))

    with tempfile.TemporaryDirectory(prefix="strif-sigkill-logs-") as log_tmp:
        log_dir = Path(log_tmp)
        stop_file = log_dir / "stop"
        active: list[tuple[int, BaseProcess]] = []
        kill_times: dict[int, float] = {}
        kills = 0
        hung = 0
        seq = 0

        def spawn_worker(slot: int) -> BaseProcess:
            nonlocal seq
            seq += 1
            lock_path = mounts[slot % len(mounts)] / lock_name
            log_path = log_dir / f"worker-{seq:05d}.log"
            proc = ctx.Process(
                target=_sigkill_worker,
                args=(str(lock_path), str(log_path), str(stop_file), acquire_timeout, fsync),
            )
            proc.start()
            return proc

        for slot in range(workers):
            active.append((slot, spawn_worker(slot)))

        deadline = time.monotonic() + duration_seconds
        try:
            while time.monotonic() < deadline:
                time.sleep(rng.uniform(kill_interval_min, kill_interval_max))
                if time.monotonic() >= deadline:
                    break
                # Respawn any exited worker, then SIGKILL one random live worker.
                for idx, (slot, proc) in enumerate(active):
                    if not proc.is_alive():
                        proc.join(timeout=1.0)
                        active[idx] = (slot, spawn_worker(slot))
                victim_idx = rng.randrange(len(active))
                slot, victim = active[victim_idx]
                if victim.pid is not None and victim.is_alive():
                    kill_times[victim.pid] = time.monotonic()
                    try:
                        os.kill(victim.pid, signal.SIGKILL)
                        kills += 1
                    except ProcessLookupError:
                        pass
                    victim.join(timeout=5.0)
                active[victim_idx] = (slot, spawn_worker(slot))
        finally:
            stop_file.write_text("stop", encoding="utf-8")
            for _, proc in active:
                proc.join(timeout=10.0)
                if proc.is_alive() and proc.pid is not None:
                    hung += 1
                    try:
                        os.kill(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.join(timeout=5.0)

        completed, overlaps, first_error = _parse_sigkill_logs(log_dir, kill_times)
        if hung and first_error is None:
            first_error = f"{hung} worker(s) still blocked 10 s after the stop signal"

    # Confirm that the lock is free through every mount (no wedge) after all kills stop.
    recovery_error: str | None = None
    recovery_ms = 0.0
    for mount in mounts:
        recovery_start = time.monotonic()
        trace: list[tuple[float, float, str]] = []
        try:
            with (
                _trace_os_calls(trace),
                strif.mkdir_lock(mount / lock_name, timeout=10.0, poll_interval=0.01, fsync=fsync),
            ):
                pass
        except Exception as exc:  # noqa: BLE001
            recovery_error = f"Post-kill recovery failed: {type(exc).__name__}: {exc}"
            print(_describe_stall(trace, mounts, lock_name), flush=True)
            break
        finally:
            recovery_ms = max(recovery_ms, (time.monotonic() - recovery_start) * 1000.0)

    # Clean up locktmp directory left over from killed stagers/retirers.
    locktmp = mounts[0] / f".{lock_name}.locktmp"
    if locktmp.exists():
        shutil.rmtree(locktmp, ignore_errors=True)
    leftover = mounts[0] / lock_name
    if leftover.exists():
        shutil.rmtree(leftover, ignore_errors=True)

    return SigkillResult(
        mounts=[str(m) for m in mounts],
        workers=workers,
        duration_seconds=duration_seconds,
        completed_holds=completed,
        kills=kills,
        overlaps=overlaps,
        recovery_ms=round(recovery_ms, 2),
        error=first_error or recovery_error,
    )


def describe_mount(path: Path) -> str:
    """Return the filesystem type and options that `findmnt` reports, for the record."""
    findmnt = shutil.which("findmnt")
    if findmnt is None:
        return "unknown (findmnt is not installed)"
    result = subprocess.run(
        [findmnt, "-n", "-o", "FSTYPE,OPTIONS", "-T", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    return " ".join(result.stdout.split()) or "unknown"


def _measure_cycle_ms(lock_path: Path, *, fsync: bool, iterations: int = 15) -> float:
    samples: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        with strif.mkdir_lock(lock_path, timeout=10.0, fsync=fsync):
            pass
        samples.append((time.perf_counter() - t0) * 1000.0)
    return round(statistics.median(samples), 3)


def run_invariant_checks(mount: Path, *, expect_non_local: bool = False) -> InvariantResult:
    """Verify Q3 filesystem classification, Q5 foreign siblings, operator release, and latency."""
    run_id = uuid.uuid4().hex[:10]
    probe_lock = mount / f"strif-inv-{run_id}.lock"

    local_checker = getattr(mkdir_locking, "_is_verified_local_filesystem", None)
    if local_checker is None:
        return InvariantResult(
            mount=str(mount),
            is_verified_local_fs=False,
            expect_non_local=expect_non_local,
            foreign_sibling_retired=False,
            operator_release_ok=False,
            median_fsync_true_ms=0.0,
            median_fsync_false_ms=0.0,
            error="Missing _is_verified_local_filesystem helper on strif.mkdir_locking",
        )

    is_local = bool(local_checker(mount))
    error: str | None = None
    if expect_non_local and is_local:
        error = f"Q3 violation: expected non-local filesystem for {mount}, got local=True"

    # Q5: Foreign sibling inside <lock>/ must NOT block owner-<token>.json retirement.
    foreign_retired = False
    handle = strif.acquire_mkdir_lock(probe_lock, timeout=10.0)
    foreign_file = probe_lock / ".DS_Store"
    foreign_file.write_bytes(b"junk")
    try:
        try:
            handle.release()
        except OSError:
            pass
        owner_file = probe_lock / f"owner-{handle.token}.json"
        foreign_retired = not owner_file.exists() and handle.released
        if not foreign_retired and error is None:
            error = "Q5 violation: foreign sibling prevented owner-<token>.json retirement"
    finally:
        if probe_lock.exists():
            shutil.rmtree(probe_lock, ignore_errors=True)

    # Operator token release.
    op_ok = False
    op_handle = strif.acquire_mkdir_lock(probe_lock, timeout=10.0)
    try:
        op_ok = bool(strif.release_mkdir_lock(probe_lock, token=op_handle.token))
        if not op_ok and error is None:
            error = "Operator release_mkdir_lock(token=...) returned False"
    finally:
        if probe_lock.exists():
            shutil.rmtree(probe_lock, ignore_errors=True)

    # Latency measurement (fsync=True vs fsync=False).
    fsync_true_ms = _measure_cycle_ms(probe_lock, fsync=True)
    fsync_false_ms = _measure_cycle_ms(probe_lock, fsync=False)

    return InvariantResult(
        mount=str(mount),
        is_verified_local_fs=is_local,
        expect_non_local=expect_non_local,
        foreign_sibling_retired=foreign_retired,
        operator_release_ok=op_ok,
        median_fsync_true_ms=fsync_true_ms,
        median_fsync_false_ms=fsync_false_ms,
        error=error,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify strif.mkdir_lock mutual exclusion, crash recovery, and mount invariants."
    )
    parser.add_argument(
        "mounts",
        nargs="*",
        type=Path,
        help="One or more directories pointing to the same filesystem (e.g. two nosharecache mounts).",
    )
    parser.add_argument("--processes", type=int, default=4, help="Overlap oracle worker processes.")
    parser.add_argument("--holds", type=int, default=40, help="Holds per worker in overlap oracle.")
    parser.add_argument(
        "--sigkill-seconds",
        type=float,
        default=6.0,
        help="Duration of SIGKILL stress run (0 to skip).",
    )
    parser.add_argument(
        "--expect-non-local",
        action="store_true",
        help="Fail if _is_verified_local_filesystem reports True (Q3 check for NFS/SMB/FUSE).",
    )
    parser.add_argument(
        "--self-test-broken-lock",
        action="store_true",
        help="Negative probe: verify overlap oracle catches overlapping holds on a broken no-op lock.",
    )
    parser.add_argument("--json-out", type=Path, default=None, help="Optional JSON summary file.")
    args = parser.parse_args(argv)

    tmp_ctx: tempfile.TemporaryDirectory[str] | None = None
    try:
        if args.mounts:
            # Create the first mount directory BEFORE resolving sibling mounts so an
            # independent NFS client cache on mounts[1:] does not record a negative dentry.
            args.mounts[0].mkdir(parents=True, exist_ok=True)
            mounts = [p.resolve() for p in args.mounts]
            for mount in mounts[1:]:
                if not mount.is_dir():
                    mount.mkdir(parents=True, exist_ok=True)
        else:
            tmp_ctx = tempfile.TemporaryDirectory(prefix="strif-netfs-verify-")
            mounts = [Path(tmp_ctx.name)]

        if args.self_test_broken_lock:
            probe = run_overlap_oracle(
                mounts,
                processes=max(4, args.processes),
                holds=20,
                hold_seconds=0.01,
                gap_max_seconds=0.0,
                broken_lock=True,
            )
            ok = probe.overlaps > 0 and probe.completed_holds == probe.expected_holds
            status = "PASS" if ok else "FAIL"
            print(
                f"negative-probe (broken-lock): {status} "
                f"overlaps={probe.overlaps} holds={probe.completed_holds}/{probe.expected_holds}",
                file=sys.stderr if not ok else sys.stdout,
            )
            return 0 if ok else 1

        mount_info = {str(mount): describe_mount(mount) for mount in mounts}
        for name, info in mount_info.items():
            print(f"mount: {name} {info}")
        oracle = run_overlap_oracle(
            mounts,
            processes=args.processes,
            holds=args.holds,
        )
        oracle_ok = (
            oracle.overlaps == 0
            and oracle.completed_holds == oracle.expected_holds
            and oracle.error is None
        )
        print(
            f"overlap-oracle: {'PASS' if oracle_ok else 'FAIL'} "
            f"holds={oracle.completed_holds}/{oracle.expected_holds} overlaps={oracle.overlaps}"
            + (f" error={oracle.error}" if oracle.error else "")
        )

        invariants = run_invariant_checks(mounts[0], expect_non_local=args.expect_non_local)
        inv_ok = (
            invariants.error is None
            and invariants.foreign_sibling_retired
            and invariants.operator_release_ok
        )
        print(
            f"invariants: {'PASS' if inv_ok else 'FAIL'} "
            f"local_fs={invariants.is_verified_local_fs} "
            f"q5_foreign={invariants.foreign_sibling_retired} "
            f"op_release={invariants.operator_release_ok} "
            f"fsync_true_ms={invariants.median_fsync_true_ms} "
            f"fsync_false_ms={invariants.median_fsync_false_ms}"
            + (f" error={invariants.error}" if invariants.error else "")
        )

        sigkill: SigkillResult | None = None
        sigkill_ok = True
        if args.sigkill_seconds > 0 and os.name != "nt":
            if mkdir_locking._is_linux_smb_filesystem(  # pyright: ignore[reportPrivateUsage]
                mounts[0] / "x"
            ):
                # Waiters read a new holder's record only after 2 s there, so they must live
                # longer to take over from a dead holder.
                sigkill = run_sigkill_stress(
                    mounts,
                    duration_seconds=4 * args.sigkill_seconds,
                    kill_interval_min=0.3,
                    kill_interval_max=0.9,
                )
            else:
                sigkill = run_sigkill_stress(mounts, duration_seconds=args.sigkill_seconds)
            sigkill_ok = (
                sigkill.overlaps == 0
                and sigkill.completed_holds > 0
                and sigkill.kills > 0
                and sigkill.error is None
            )
            print(
                f"sigkill-stress: {'PASS' if sigkill_ok else 'FAIL'} "
                f"holds={sigkill.completed_holds} kills={sigkill.kills} "
                f"overlaps={sigkill.overlaps} recovery_ms={sigkill.recovery_ms}"
                + (f" error={sigkill.error}" if sigkill.error else "")
            )

        summary: dict[str, Any] = {
            "mounts": mount_info,
            "overlap_oracle": asdict(oracle),
            "invariants": asdict(invariants),
            "sigkill_stress": asdict(sigkill) if sigkill is not None else None,
            "passed": bool(oracle_ok and inv_ok and sigkill_ok),
        }
        if args.json_out is not None:
            args.json_out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

        return 0 if summary["passed"] else 1
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
