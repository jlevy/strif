"""
Multi-host NFS and 9p tests for ``strif.mkdir_lock``, using small QEMU virtual machines.

One VM runs the kernel NFS server and two more are clients. Each has its own kernel, clock,
process table, hostname, machine ID, and boot ID, which a loopback mount cannot provide.
KVM is used when available; without it the VMs run emulated, which is slower but valid.

    sudo python3 devtools/netfs/multihost_lab.py build          # once; about 2 minutes
    sudo python3 devtools/netfs/multihost_lab.py list
    sudo python3 devtools/netfs/multihost_lab.py run dead-remote-holder
    sudo python3 devtools/netfs/multihost_lab.py run all
    sudo python3 devtools/netfs/multihost_lab.py shell c1 'nfsstat -m'   # with `up` running

Needs root and, on Ubuntu or Debian: qemu-system-x86, debootstrap, e2fsprogs.
See ``docs/network-fs-qa.md``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import traceback
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import final

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
MIRROR = "http://archive.ubuntu.com/ubuntu"
# The current Ubuntu 24.04 hardware-enablement kernel. `build --kernel` can select another.
DEFAULT_KERNEL = "linux-image-virtual-hwe-24.04"
PACKAGES = (
    "python3-minimal libpython3-stdlib nfs-kernel-server nfs-common iproute2 kmod procps".split()
)
TOOL = "env PYTHONPATH=/mnt/ctl/code/src python3 /mnt/ctl/code/lock_witness.py"
SANDBOX_TOOL = "env PYTHONPATH=/mnt/code/src python3 /mnt/code/lock_witness.py"
WITNESS = "10.9.0.1:7777"
CLIENTS = ("c1", "c2")
IPS = {"server": 1, "c1": 2, "c2": 3}
MACHINE_IDS = {"server": "1" * 32, "c1": "a" * 32, "c2": "2" * 32}
NFS4, NFS41, NFS3, NINE = "/mnt/nfs4", "/mnt/nfs41", "/mnt/nfs3", "/mnt/9p"
SERVER_SETUP = """
set -e
modprobe nfsd; mkdir -p /run/export; mount -t tmpfs tmpfs /run/export; chmod 1777 /run/export
echo '/run/export *(rw,sync,no_subtree_check,no_root_squash,insecure,fsid=0)' > /etc/exports
rpcbind; mountpoint -q /proc/fs/nfsd || mount -t nfsd nfsd /proc/fs/nfsd
exportfs -ra; rpc.mountd; rpc.statd; nfsdcld || true
echo 10 > /proc/fs/nfsd/nfsv4gracetime; echo 10 > /proc/fs/nfsd/nfsv4leasetime
rpc.nfsd 8
"""
CLIENT_SETUP = """
set -e
modprobe nfs; rpcbind; rpc.statd
for i in $(seq 60); do mount -t nfs -o vers=4.2 server:/ /mnt/nfs4 && break; sleep 1; done
mount -t nfs -o vers=3 server:/run/export /mnt/nfs3
findmnt -n -o FSTYPE,OPTIONS /mnt/nfs4; findmnt -n -o FSTYPE,OPTIONS /mnt/nfs3
"""


class ScenarioFailed(Exception):
    pass


def check(label: str, ok: bool, detail: object) -> None:
    print(f"  {'PASS' if ok else 'FAIL'} {label}: {detail}", flush=True)
    if not ok:
        raise ScenarioFailed(label)


@final
class Lab:
    def __init__(self, base: Path) -> None:
        self.base = base
        self.image = base / "root.img"
        self.kernel = base / "vmlinuz"
        self.run_dir = base / "run"
        self.ctl = self.run_dir / "ctl"
        self.shared = self.run_dir / "shared"

    # ---- Image and VM lifecycle ----

    def build(self, kernel: str) -> None:
        for tool in ("qemu-system-x86_64", "debootstrap", "mke2fs"):
            if shutil.which(tool) is None:
                sys.exit(f"missing {tool}: apt-get install qemu-system-x86 debootstrap e2fsprogs")
        root = self.base / "root"
        if root.exists():
            sys.exit(f"{root} exists from an interrupted build; check for mounts, then remove it")
        root.mkdir(parents=True)
        subprocess.run(["debootstrap", "--variant=minbase", "noble", str(root), MIRROR], check=True)
        suites = ("noble", "noble-updates", "noble-security")
        sources = "".join(f"deb {MIRROR} {suite} main universe\n" for suite in suites)
        (root / "etc/apt/sources.list").write_text(sources)
        # Keep package installs from starting services on this machine.
        policy = root / "usr/sbin/policy-rc.d"
        policy.write_text("#!/bin/sh\nexit 101\n")
        policy.chmod(0o755)
        in_root = ["chroot", str(root), "env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "-q"]
        try:
            subprocess.run(["mount", "-t", "proc", "proc", str(root / "proc")], check=True)
            subprocess.run([*in_root, "update"], check=True)
            install = ["install", "-y", "--no-install-recommends", kernel, *PACKAGES]
            subprocess.run([*in_root, *install], check=True)
            subprocess.run([*in_root, "clean"], check=True)
        finally:
            mounts = Path("/proc/self/mountinfo").read_text(encoding="utf-8")
            for line in reversed(mounts.splitlines()):
                if line.split()[4].startswith(f"{root}/"):
                    subprocess.run(["umount", line.split()[4]], check=True)
        kernels = sorted((root / "boot").glob("vmlinuz-*"))
        if len(kernels) != 1:
            raise RuntimeError(f"expected one kernel, found {kernels}")
        shutil.copy(kernels[0], self.kernel)
        subprocess.run(
            ["mke2fs", "-q", "-F", "-t", "ext4", "-d", str(root), str(self.image), "3G"], check=True
        )
        shutil.rmtree(root)
        print(f"built {self.image} with {kernels[0].name}")

    def _qemu(self, name: str, append: str, memory: int, extra: list[str]) -> None:
        accel = "kvm" if os.access("/dev/kvm", os.W_OK) else "tcg,thread=multi"
        cpu = "host" if accel == "kvm" else "max"
        cmd = ["qemu-system-x86_64", "-machine", "q35", "-accel", accel, "-cpu", cpu]
        cmd += ["-smp", "1", "-m", str(memory), "-display", "none", "-no-reboot"]
        cmd += ["-kernel", str(self.kernel), "-append", f"console=ttyS0 root=/dev/vda ro {append}"]
        cmd += ["-drive", f"file={self.image},format=raw,if=virtio,snapshot=on"]
        cmd += ["-netdev", "socket,id=n,mcast=230.9.0.1:7911,localaddr=127.0.0.1", *extra]
        with (self.run_dir / f"{name}.qemu.log").open("w") as log:
            proc = subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True
            )
        (self.run_dir / f"{name}.pid").write_text(str(proc.pid))

    def boot(self, name: str, *, machine_id: str | None = None) -> None:
        inbox = self.ctl / name
        shutil.rmtree(inbox, ignore_errors=True)
        inbox.mkdir(parents=True)
        append = (
            f"init=/guest-init quiet panic=-1 lab_mode=host lab_host={name} "
            f"lab_ip=10.9.0.{IPS[name]} lab_mid={machine_id or MACHINE_IDS[name]}"
        )
        share = "security_model=none,multidevs=remap"
        extra = ["-device", f"virtio-net-pci,netdev=n,mac=52:54:00:00:00:0{IPS[name]}"]
        extra += ["-serial", f"file:{self.run_dir / name}.console"]
        extra += ["-virtfs", f"local,path={self.ctl},mount_tag=ctl,{share}"]
        extra += ["-virtfs", f"local,path={self.shared},mount_tag=shared,{share}"]
        self._qemu(name, append, 900, extra)

    def wait_up(self, name: str) -> None:
        deadline = time.monotonic() + 180
        while not (self.ctl / name / "up").exists():
            if time.monotonic() > deadline:
                raise ScenarioFailed(f"{name} did not boot; see {self.run_dir / name}.console")
            time.sleep(0.3)

    def power_off(self, name: str) -> None:
        """Cut power: the guest gets no chance to flush or release anything."""
        pid_file = self.run_dir / f"{name}.pid"
        if not pid_file.exists():
            return
        pid = int(pid_file.read_text())
        pid_file.unlink()
        try:
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
            if b"qemu-system" in cmdline:
                os.kill(pid, signal.SIGKILL)
        except (FileNotFoundError, ProcessLookupError):
            pass

    def up(self) -> None:
        if not self.image.exists():
            sys.exit("no VM image yet: run the `build` command first")
        self.down()
        shutil.rmtree(self.run_dir, ignore_errors=True)
        code = self.ctl / "code"
        code.mkdir(parents=True)
        self.shared.mkdir()
        ignore = shutil.ignore_patterns("__pycache__")
        shutil.copytree(REPO / "src", code / "src", ignore=ignore)
        shutil.copy(HERE / "lock_witness.py", code)
        # Install the current init script without rebuilding the image.
        for request in ("rm guest-init", f"write {HERE / 'guest-init.sh'} guest-init"):
            subprocess.run(
                ["debugfs", "-w", "-R", request, str(self.image)], check=False, capture_output=True
            )
        subprocess.run(
            ["debugfs", "-w", "-R", "sif guest-init mode 0100755", str(self.image)],
            check=True,
            capture_output=True,
        )
        for name in IPS:
            self.boot(name)
        for name in IPS:
            self.wait_up(name)
        self.sh("server", SERVER_SETUP)
        self.sh(
            "server",
            f"nohup {TOOL} serve > /run/witness.log 2>&1 &\n"
            "for i in $(seq 300); do ss -ltn | grep -q :7777 && exit 0; sleep 0.1; done; "
            "cat /run/witness.log; exit 1",
        )
        for name, out in zip(CLIENTS, self.on_clients(CLIENT_SETUP), strict=True):
            print(f"{name}: kernel {self.sh(name, 'uname -r').strip()}\n{out[1].rstrip()}")
            if out[0] != 0:
                raise ScenarioFailed(f"{name} could not mount the NFS exports")

    def down(self) -> None:
        for pid_file in self.run_dir.glob("*.pid"):
            self.power_off(pid_file.stem)

    # ---- Guest commands ----

    def run(self, name: str, command: str, timeout: float = 120.0) -> tuple[int, str]:
        base = self.ctl / name / uuid.uuid4().hex
        base.with_suffix(".part").write_text(command + "\n")
        base.with_suffix(".part").rename(base.with_suffix(".sh"))
        deadline = time.monotonic() + timeout
        while not base.with_suffix(".rc").exists():
            if time.monotonic() > deadline:
                raise ScenarioFailed(f"timed out on {name}: {command.strip().splitlines()[0]}")
            time.sleep(0.1)
        return int(base.with_suffix(".rc").read_text()), base.with_suffix(".out").read_text()

    def on_clients(self, command: str, timeout: float = 120.0) -> list[tuple[int, str]]:
        """Run one command on both clients at the same time."""
        with ThreadPoolExecutor() as pool:
            pending = [pool.submit(self.run, name, command, timeout) for name in CLIENTS]
            return [job.result() for job in pending]

    def sh(self, name: str, command: str, timeout: float = 120.0) -> str:
        code, out = self.run(name, command, timeout)
        if code != 0:
            raise ScenarioFailed(f"exit {code} on {name}: {command.strip()[:100]}\n{out}")
        return out

    def attempt(self, name: str, lock: str, timeout: float = 3.0) -> dict[str, str]:
        return json.loads(self.sh(name, f"{TOOL} try {lock} --timeout {timeout}"))

    def hold(self, name: str, lock: str, seconds: float) -> str:
        """Start a background holder and return its token once it holds the lock."""
        log = f"/run/{uuid.uuid4().hex}.hold"
        out = self.sh(
            name,
            f"nohup {TOOL} hold {lock} --seconds {seconds} > {log} 2>&1 &\n"
            f"for i in $(seq 600); do grep -q held {log} && break; sleep 0.1; done; cat {log}",
        )
        return json.loads(out.splitlines()[0])["held"]

    def holding(self, name: str, lock: str) -> bool:
        return self.run(name, f"pgrep -f '[h]old {lock} '")[0] == 0

    def wait_released(self, name: str, lock: str) -> None:
        self.sh(name, f"while pgrep -f '[h]old {lock} ' > /dev/null; do sleep 0.3; done")


# ---- Scenarios. Each uses its own lock names, so any can run alone or repeatedly. ----


def lock_name(mount: str, label: str) -> str:
    return f"{mount}/{label}-{uuid.uuid4().hex[:8]}.lock"


def contend(lab: Lab, mount: str, fstype: str, *, broken: bool = False) -> None:
    room = f"r{uuid.uuid4().hex[:8]}"
    command = (
        f"{TOOL} work {mount}/{room}.lock --witness {WITNESS} --room {room} --procs 3 "
        f"--seconds 40 --fstype {fstype} "
        + ("--broken-lock" if broken else "--kill-every 3 --die-holding 0.1")
    )
    reports = lab.on_clients(command, 300)
    time.sleep(11)  # Longer than the witness's DROP_GRACE_S, so every overlap is judged.
    raw = lab.run("server", f"{TOOL} stats --witness {WITNESS} --room {room}")[1]
    if not raw.startswith("{"):
        raise ScenarioFailed(f"no witness totals: {raw.strip()}")
    stats = json.loads(raw)
    if broken:
        check("witness catches a broken lock", stats["violations"] > 0, stats)
        return
    for code, out in reports:
        check("workers finish without errors", code == 0, out.strip())
    check("no two holders at once", stats["violations"] == 0, stats)
    enough = min(stats.get("holds_on_c1", 0), stats.get("holds_on_c2", 0)) >= 10
    check("both hosts really contended", enough, "at least 10 holds on each host")
    check("some holders died during a hold", stats["killed_inside"] > 0, stats["killed_inside"])


def broken_lock(lab: Lab) -> None:
    """Negative probe: with no lock, the witness must report violations."""
    contend(lab, NFS4, "nfs4", broken=True)


def contention_nfs4(lab: Lab) -> None:
    """Both hosts contend on NFSv4.2 while workers are killed at random."""
    contend(lab, NFS4, "nfs4")


def contention_nfs41(lab: Lab) -> None:
    """The same on NFSv4.1, which AWS EFS, Azure Files, and GCP Filestore offer."""
    mount = f"mountpoint -q {NFS41} || mount -t nfs -o vers=4.1 server:/ {NFS41}"
    for host in ("c1", "c2"):
        options = lab.sh(host, f"mkdir -p {NFS41}; {mount}; findmnt -n -o OPTIONS {NFS41}")
        check(f"{host} uses NFSv4.1", "vers=4.1" in options, options.strip())
    contend(lab, NFS41, "nfs4")


def contention_nfs3(lab: Lab) -> None:
    """The same on NFSv3."""
    contend(lab, NFS3, "nfs")


def contention_9p(lab: Lab) -> None:
    """The same on a 9p share, as used by some VM sandboxes."""
    contend(lab, NINE, "9p")


def live_remote_holder(lab: Lab) -> None:
    """A live holder on one host blocks the other until it releases."""
    lock = lock_name(NFS4, "live")
    lab.hold("c1", lock, 15)
    got = lab.attempt("c2", lock)
    check("c2 waits", got["result"] == "timeout", got)
    lab.wait_released("c1", lock)
    got = lab.attempt("c2", lock, 30)
    check("c2 acquires after release", got["result"] == "acquired", got)


def dead_remote_holder(lab: Lab) -> None:
    """Only the holder's own host may reclaim after a crash."""
    lock = lock_name(NFS4, "dead")
    lab.hold("c1", lock, 600)
    lab.sh("c1", f"pkill -9 -f '[h]old {lock} '")
    got = lab.attempt("c2", lock)
    check("c2 fails closed", got.get("holder_state") == "unknown", got)
    got = lab.attempt("c1", lock, 30)
    check("c1 reclaims its own dead holder", got["result"] == "acquired", got)


def client_power_loss(lab: Lab) -> None:
    """A client loses power while holding, then reboots."""
    lock = lock_name(NFS4, "power")
    token = lab.hold("c2", lock, 600)
    lab.power_off("c2")
    try:
        got = lab.attempt("c1", lock)
        check("c1 fails closed", got.get("holder_state") == "unknown", got)
    finally:
        lab.boot("c2")
        lab.wait_up("c2")
        lab.sh("c2", CLIENT_SETUP)
    got = lab.attempt("c2", lock)
    check("rebooted c2 fails closed", got.get("holder_state") == "unknown", got)
    wrong = "20200101T000000Z-000000-aaaaaaaaaaaaaaaaaaa"
    out = lab.sh("c1", f"{TOOL} release {lock} --token {wrong}")
    check("a wrong token releases nothing", '"released": false' in out, out.strip())
    out = lab.sh("c1", f"{TOOL} release {lock} --token {token}")
    check("operator release by token", '"released": true' in out, out.strip())
    got = lab.attempt("c2", lock, 30)
    check("lock is usable again", got["result"] == "acquired", got)


def server_restart(lab: Lab) -> None:
    """The NFS server restarts during a hold."""
    lock = lock_name(NFS4, "restart")
    lab.hold("c1", lock, 25)
    lab.sh("server", "rpc.nfsd 0; sleep 3; rpc.nfsd 8")
    got = lab.attempt("c2", lock)
    check("c2 still waits", got["result"] == "timeout", got)
    lab.wait_released("c1", lock)
    got = lab.attempt("c2", lock, 30)
    check("c2 acquires after release", got["result"] == "acquired", got)


def network_partition(lab: Lab) -> None:
    """The holder loses its network for longer than the NFSv4 lease (10 s here)."""
    lock = lock_name(NFS4, "partition")
    lab.hold("c1", lock, 40)
    lab.sh(
        "c1",
        "nic=$(cat /run/nic); (ip link set $nic down; sleep 22; ip link set $nic up) "
        "> /dev/null 2>&1 &",
    )
    time.sleep(14)
    got = lab.attempt("c2", lock)
    check("c2 still waits past the lease", got["result"] == "timeout", got)
    lab.wait_released("c1", lock)
    got = lab.attempt("c2", lock, 30)
    check("c2 acquires after release", got["result"] == "acquired", got)


def stale_directory(lab: Lab) -> None:
    """Another mount on the same host replaces a directory this mount has cached."""
    second = "/mnt/nfs4b"
    lab.sh(
        "c1",
        f"mkdir -p {second}; mountpoint -q {second} || "
        f"mount -t nfs -o vers=4.2,nosharecache server:/ {second}",
    )

    def replace_locktmp(name: str) -> None:
        cached, other = f"{NFS4}/{name}/.x.locktmp", f"{second}/{name}/.x.locktmp"
        lab.sh(
            "c1",
            f"mkdir -p {cached}; "
            f"for i in 1 2 3 4 5 6; do ls -la {NFS4}/{name} {cached}; stat {cached}; sleep 0.1; "
            f"done > /dev/null; rmdir {other}; mkdir -p {other}/stage-other",
        )

    name = f"stale-{uuid.uuid4().hex[:8]}"
    replace_locktmp(name)
    got = lab.attempt("c1", f"{NFS4}/{name}/x")
    check("acquire recovers", got["result"] == "acquired", got)

    name = f"stale-{uuid.uuid4().hex[:8]}"
    lock = f"{NFS4}/{name}/x"
    lab.sh("c1", f"mkdir {NFS4}/{name}")
    lab.hold("c1", lock, 15)
    replace_locktmp(name)
    check("holder is still running", lab.holding("c1", lock), "yes")
    lab.wait_released("c1", lock)
    got = lab.attempt("c2", lock)
    check("release succeeds", got["result"] == "acquired", got)


def _cloned_host(lab: Lab, mount: str) -> None:
    lock = lock_name(mount, "clone")
    lab.power_off("c2")
    try:
        lab.hold("c1", lock, 600)
        time.sleep(63)  # Earlier-boot reclaim needs the lock to predate this boot by 60 s.
        lab.boot("c2", machine_id=MACHINE_IDS["c1"])
        lab.wait_up("c2")
        lab.sh("c2", f"{CLIENT_SETUP}\nhostname c1")
        info = json.loads(lab.sh("c2", f"{TOOL} info {lock}"))
        got = lab.attempt("c2", lock)
        check("c1 is still holding", lab.holding("c1", lock), "yes")
        check("clone does not take a live lock", got["result"] == "timeout", got)
        check("mount is not classified as local", not info["verified_local"], info)
    finally:
        lab.run("c1", f"pkill -f '[h]old {lock} '")
        lab.power_off("c2")
        lab.boot("c2")
        lab.wait_up("c2")
        lab.sh("c2", CLIENT_SETUP)


def cloned_host_nfs4(lab: Lab) -> None:
    """A second machine with the same hostname and machine ID boots during a hold."""
    _cloned_host(lab, NFS4)


def cloned_host_9p(lab: Lab) -> None:
    """The same on 9p."""
    _cloned_host(lab, NINE)


def _monitor(sock_path: Path, command: str) -> str:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.connect(str(sock_path))
        sock.settimeout(1.0)
        sock.sendall(command.encode() + b"\n")
        out = b""
        try:
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                out += chunk
        except TimeoutError:
            pass
    return out.decode(errors="replace")


def _serial(sock_path: Path, command: str, timeout: float = 90.0) -> str:
    """Run one command on a sandbox VM's serial shell."""
    mark = f"done{uuid.uuid4().hex[:8]}"
    with socket.socket(socket.AF_UNIX) as sock:
        sock.connect(str(sock_path))
        sock.settimeout(0.5)
        # The quotes keep the echoed command line from matching the marker.
        sock.sendall(f"\nstty -echo; {command}; echo {mark[:4]}''{mark[4:]}\n".encode())
        buf = ""
        deadline = time.monotonic() + timeout
        while mark not in buf:
            if time.monotonic() > deadline:
                raise ScenarioFailed(f"serial timeout: {command[:80]}\n{buf[-500:]}")
            try:
                buf += sock.recv(65536).decode(errors="replace")
            except TimeoutError:
                continue
    lines = buf.split(mark)[0].replace("\r", "").splitlines()
    return "\n".join(ln for ln in lines if ln.strip() and "stty -echo" not in ln)


def snapshot_clone(lab: Lab) -> None:
    """KNOWN LIMIT: two VMs restored from one memory snapshot also share a boot ID."""
    run = lab.run_dir
    code_img, state = run / "code.img", run / "sandbox.state"
    code_img.unlink(missing_ok=True)
    subprocess.run(
        ["mke2fs", "-q", "-t", "ext4", "-d", str(lab.ctl / "code"), str(code_img), "32M"],
        check=True,
    )

    def start(name: str, extra: list[str]) -> None:
        for suffix in ("sock", "mon"):
            (run / f"{name}.{suffix}").unlink(missing_ok=True)
        args = ["-drive", f"file={code_img},format=raw,if=virtio,readonly=on"]
        args += ["-device", "virtio-net-pci,netdev=n,mac=52:54:00:00:00:99"]
        args += ["-serial", f"unix:{run / name}.sock,server=on,wait=off"]
        args += ["-monitor", f"unix:{run / name}.mon,server=on,wait=off"]
        append = f"init=/guest-init quiet lab_mode=sandbox lab_host=sandbox lab_mid={'c' * 32}"
        lab._qemu(name, append, 700, args + extra)  # pyright: ignore[reportPrivateUsage]
        time.sleep(2)

    try:
        start("sandbox", [])
        # Linux creates the boot ID when it is first read, so read it before the snapshot, as
        # any booted system has. The first command can be lost while the shell starts.
        deadline = time.monotonic() + 180
        while not re.search(
            r"^[0-9a-f-]{36}$",
            _serial(run / "sandbox.sock", "cat /proc/sys/kernel/random/boot_id", 180),
            re.MULTILINE,
        ):
            if time.monotonic() > deadline:
                raise ScenarioFailed("the sandbox VM has no usable shell")
        _monitor(run / "sandbox.mon", "stop")
        _monitor(run / "sandbox.mon", f'migrate "exec:cat > {state}"')
        deadline = time.monotonic() + 120
        while "status: completed" not in _monitor(run / "sandbox.mon", "info migrate"):
            if time.monotonic() > deadline:
                raise ScenarioFailed("snapshot did not complete")
        lab.power_off("sandbox")

        boot_ids: set[str] = set()
        for host, name in enumerate(("clone-a", "clone-b"), start=4):
            start(name, ["-incoming", f"exec:cat {state}"])
            time.sleep(4)
            _monitor(run / f"{name}.mon", "cont")
            boot_ids.add(
                _serial(
                    run / f"{name}.sock",
                    f"n=$(basename /sys/class/net/e*); ip link set $n address 52:54:00:00:00:0{host}; "
                    f"ip addr add 10.9.0.{host}/24 dev $n; ip link set $n up; sleep 1; "
                    "mount -t nfs -o vers=4.2 server:/ /mnt/nfs4 2>/dev/null; "
                    "cat /proc/sys/kernel/random/boot_id; findmnt -n -o FSTYPE /mnt/nfs4",
                )
            )
        same = len(boot_ids) == 1 and "nfs4" in next(iter(boot_ids))
        check("clones share a boot ID and mount NFS", same, boot_ids)
        lock = lock_name(NFS4, "snapshot")
        out = _serial(
            run / "clone-a.sock",
            f"({SANDBOX_TOOL} hold {lock} --seconds 600 > /run/hold 2>&1 &); "
            "for i in $(seq 600); do grep -q held /run/hold && break; sleep 0.1; done; cat /run/hold",
        )
        check("clone A holds the lock", "held" in out, out)
        got = _serial(run / "clone-b.sock", f"{SANDBOX_TOOL} try {lock} --timeout 5")
        alive = _serial(run / "clone-a.sock", "pgrep -fc '[l]ock_witness.py hold'")
        check("clone A is still running", re.search(r"[1-9]", alive) is not None, alive)
        check("clone B does not take a live lock", '"timeout"' in got, got)
    finally:
        for name in ("sandbox", "clone-a", "clone-b"):
            lab.power_off(name)
        state.unlink(missing_ok=True)


SCENARIOS: dict[str, Callable[[Lab], None]] = {
    "broken-lock": broken_lock,
    "contention-nfs4": contention_nfs4,
    "contention-nfs41": contention_nfs41,
    "contention-nfs3": contention_nfs3,
    "contention-9p": contention_9p,
    "live-remote-holder": live_remote_holder,
    "dead-remote-holder": dead_remote_holder,
    "client-power-loss": client_power_loss,
    "server-restart": server_restart,
    "network-partition": network_partition,
    "stale-directory": stale_directory,
    "cloned-host-nfs4": cloned_host_nfs4,
    "cloned-host-9p": cloned_host_9p,
}
# Run only by name: these fail today because of limits the spec documents.
KNOWN_LIMITS: dict[str, Callable[[Lab], None]] = {"snapshot-clone": snapshot_clone}


def run_scenarios(lab: Lab, names: list[str]) -> int:
    results: dict[str, str] = {}
    for name in names:
        print(f"\n== {name}", flush=True)
        started = time.monotonic()
        try:
            (SCENARIOS | KNOWN_LIMITS)[name](lab)
            results[name] = "PASS"
        except ScenarioFailed as exc:
            results[name] = f"FAIL  {str(exc).splitlines()[0]}"
        except Exception:  # noqa: BLE001 - one broken scenario must not hide the others
            traceback.print_exc()
            results[name] = "ERROR"
        print(f"  ({time.monotonic() - started:.0f} s)", flush=True)
    print("\n== Summary")
    for name, result in results.items():
        print(f"{name:20} {result}")
    return 0 if all(r == "PASS" for r in results.values()) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").strip().splitlines()[0])
    parser.add_argument(
        "--lab-dir",
        type=Path,
        default=Path("/var/tmp/strif-netfs-lab"),
        help="VM image and run files (about 4 GB; default: %(default)s)",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="build the VM image")
    build.add_argument("--kernel", default=DEFAULT_KERNEL, help="package (default: %(default)s)")
    commands.add_parser("list", help="list scenarios")
    commands.add_parser("up", help="boot the VMs and leave them running")
    commands.add_parser("down", help="power off the VMs")
    run = commands.add_parser("run", help="run scenarios by name, or `all`")
    run.add_argument("scenario", nargs="+", choices=["all", *SCENARIOS, *KNOWN_LIMITS])
    run.add_argument("--keep", action="store_true", help="use running VMs and leave them running")
    shell = commands.add_parser("shell", help="run one command on a running VM")
    shell.add_argument("host", choices=list(IPS))
    shell.add_argument("cmd")
    args = parser.parse_args()
    lab = Lab(args.lab_dir.resolve())

    if args.command == "list":
        for name, scenario in (SCENARIOS | KNOWN_LIMITS).items():
            print(f"{name:20} {(scenario.__doc__ or '').strip()}")
        return 0
    if os.geteuid() != 0:
        sys.exit("run as root (sudo): building images and sharing directories needs it")
    match args.command:
        case "build":
            lab.build(args.kernel)
        case "up":
            lab.up()
        case "down":
            lab.down()
        case "shell":
            code, out = lab.run(args.host, args.cmd)
            print(out, end="")
            return code
        case _:
            names: list[str] = []
            for name in args.scenario:
                names += list(SCENARIOS) if name == "all" else [name]
            try:
                if not (args.keep and (lab.run_dir / "server.pid").exists()):
                    lab.up()
                return run_scenarios(lab, names)
            finally:
                if not args.keep:
                    lab.down()
    return 0


if __name__ == "__main__":
    sys.exit(main())
