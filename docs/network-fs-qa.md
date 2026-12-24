# Network Filesystem QA Runbook

How to test `strif.mkdir_lock` on NFS, SMB, 9p, and real network drives.

Every test here is a command you can run yourself.
CI only calls the same commands, so nothing depends on it.
For what the lock guarantees, see the [lock reference](mkdir-lock-reference.md).

## Choose a Test

| Command | What it covers | Needs |
| --- | --- | --- |
| `devtools/verify_network_fs.py DIR` | One host, any mounted directory | Python and the mounted drive |
| `devtools/netfs/loopback.sh nfs` or `smb` | Real kernel NFS or SMB, one host, separate client caches | Linux with sudo and NFS or CIFS support |
| `devtools/netfs/loopback.sh disks` | btrfs, xfs, vfat, exfat, tmpfs, and overlayfs on this machine | Linux with sudo |
| `devtools/netfs/stale_cache_fuzz.py A B` | One process at a time on two mounts of one directory, to find stale-cache stalls; part of `loopback.sh nfs` | Two mounts with separate caches |
| `devtools/netfs/multihost_lab.py run all` | Separate machines: remote holders, crashes, reboots, clones, server restarts, partitions | Linux with root and QEMU |
| `devtools/netfs/lock_witness.py` | Your own machines sharing a real network drive | Two or more hosts and the drive |

A single host cannot show how one machine treats another machine’s lock, so run a
multi-host test before a release and for any change to liveness or reclaim rules.

## Test a Mounted Drive From One Host

First record what you are testing:

```bash
export UV_CONFIG_FILE="$PWD/uv.toml" DRIVE=/path/on/the/drive
uname -a
findmnt -T "$DRIVE" -o TARGET,SOURCE,FSTYPE,OPTIONS
stat -f "$DRIVE"
```

If `FSTYPE` is a local type such as `ext4`, the drive is not mounted there and the
results say nothing about it.

Then confirm the harness catches a broken lock, and run the real checks:

```bash
uv run --locked python devtools/verify_network_fs.py --self-test-broken-lock "$DRIVE"
uv run --locked python devtools/verify_network_fs.py --expect-non-local \
  --processes 6 --holds 40 --sigkill-seconds 10 --json-out netfs.json "$DRIVE"
uv run --locked pytest tests/test_mkdir_locking.py --basetemp="$DRIVE/pytest-tmp"
```

Expected: `PASS` on every line, `overlaps=0`, and `local_fs=False`.

## Test Loopback NFS and SMB, and Local Disk Formats

```bash
sudo apt-get install -y nfs-kernel-server nfs-common samba cifs-utils \
  btrfs-progs xfsprogs dosfstools exfatprogs
devtools/netfs/loopback.sh nfs
devtools/netfs/loopback.sh smb
devtools/netfs/loopback.sh disks
```

Each command sets up its server and mounts, tests them, and cleans up.
Set `KILL_ROUNDS` to repeat the NFSv4.2 kill test more often, for rare failures.
The SMB command also triggers two known bugs of the Linux SMB client on purpose
(`smb_client_bugs.py`) and checks that locks survive them.
If a bug did not occur in time, it prints `NOT TESTED`; set `SMB_BUG_SECONDS=600` and
repeat.
To keep the mounts for manual work, run the steps separately: `up`, `test`, `down`.

## Test Separate Hosts With Virtual Machines

The lab boots an NFS server and two clients, `c1` and `c2`. Each has its own kernel,
clock, process table, and boot ID.

```bash
sudo apt-get install -y --no-install-recommends qemu-system-x86 debootstrap e2fsprogs
sudo python3 devtools/netfs/multihost_lab.py build
sudo python3 devtools/netfs/multihost_lab.py run all
```

`build` is needed once and takes a few minutes.
It installs the current Ubuntu 24.04 hardware-enablement kernel.
NFS client behavior changes between kernels, so test another with
`build --kernel linux-image-virtual` and a separate `--lab-dir`. KVM is used when
`/dev/kvm` is available.
Without it the VMs are emulated: results are still valid, but timings are not
meaningful.

| Scenario | What happens | Expected |
| --- | --- | --- |
| `broken-lock` | Workers run with no lock at all | The witness reports violations |
| `contention-nfs4`, `contention-nfs41`, `contention-nfs3`, `contention-9p` | Both hosts contend while workers are killed, some during a hold | No violations, no errors |
| `live-remote-holder` | `c2` tries while `c1` holds | `c2` waits, then acquires after release |
| `dead-remote-holder` | `c1`’s holder is killed | `c2` times out with `unknown`; `c1` reclaims |
| `client-power-loss` | `c2` loses power while holding, then reboots | Both hosts time out with `unknown`; release by token works |
| `server-restart` | The NFS server restarts during a hold | The holder keeps the lock and releases it |
| `network-partition` | The holder is offline for longer than the NFSv4 lease | The holder keeps the lock and releases it |
| `stale-directory` | A second mount on the same host replaces a directory the first has cached | Acquire and release both recover |
| `cloned-host-nfs4`, `cloned-host-9p` | A machine with the same hostname and machine ID boots during a hold | The clone times out |
| `snapshot-clone` | Two VMs restored from one memory snapshot, with the same boot ID | **Fails today**; see below |

Run one scenario by name, as often as you like:

```bash
sudo python3 devtools/netfs/multihost_lab.py run server-restart
```

To explore by hand, leave the VMs running:

```bash
sudo python3 devtools/netfs/multihost_lab.py up
sudo python3 devtools/netfs/multihost_lab.py shell c1 'cat /proc/mounts'
sudo python3 devtools/netfs/multihost_lab.py run --keep contention-nfs4
sudo python3 devtools/netfs/multihost_lab.py down
```

The drives are mounted at `/mnt/nfs4`, `/mnt/nfs3`, and `/mnt/9p`.

### Known Failure

- **`snapshot-clone`** is not part of `all`. VMs restored from one snapshot look like
  the same machine in the same boot, so one can reclaim the other’s live lock
  (`strif-s8au`). The lock reference requires unique machine IDs or `reclaim_dead=False`
  there.

## Test Your Own Hosts on a Real Drive

Use this for AWS EFS, GCP Filestore, Azure Files, a NAS, or any shared mount.
Mount the drive on two or more Linux hosts, with this repository checked out on each.

1. On one host that the others can reach, start the witness.
   It has no authentication, so use a private network:

   ```bash
   uv run --locked python devtools/netfs/lock_witness.py serve --port 7777
   ```

2. On every host at the same time, run workers against the same lock.
   Set `--fstype` to the type `findmnt` reports, so an unmounted drive fails the test:

   ```bash
   uv run --locked python devtools/netfs/lock_witness.py work "$DRIVE/qa.lock" \
     --witness WITNESS_HOST:7777 --room run1 --procs 4 --seconds 60 --kill-every 3 --die-holding 0.1 --fstype nfs4
   ```

3. Wait 15 seconds, then read the result.
   It exits with an error if there was any violation:

   ```bash
   uv run --locked python devtools/netfs/lock_witness.py stats \
     --witness WITNESS_HOST:7777 --room run1
   ```

   Check that `holds_on_<host>` is well above zero for every host, and that
   `killed_inside` is above zero.
   Otherwise little was tested.

4. Repeat with `--broken-lock` and a new `--room`. It must report violations.

5. Try the crash cases by hand with `hold`, `try`, `release`, and `info`:

   ```bash
   uv run --locked python devtools/netfs/lock_witness.py hold "$DRIVE/manual.lock" --seconds 600
   uv run --locked python devtools/netfs/lock_witness.py try "$DRIVE/manual.lock"
   uv run --locked python devtools/netfs/lock_witness.py info "$DRIVE/manual.lock"
   ```

   Hold on one host, then kill the process, cut the network, or power the host off.
   From another host, `try` must time out until the holder’s own host reclaims the lock
   or an operator runs `release` with the token that `hold` printed.

## Report Results

Include the commit, `uname -a`, the `findmnt` line, the exact commands, and the hold,
kill, and violation counts for each host.
Record a new filesystem type in the lock reference’s
[Verification Boundary](mkdir-lock-reference.md#verification-boundary), listing only
what was run.

## Before a Release

Run these on the exact commit you will tag.
All must pass, and the SMB run must not print `NOT TESTED`:

```bash
make check
devtools/netfs/loopback.sh nfs
devtools/netfs/loopback.sh smb
devtools/netfs/loopback.sh disks
sudo python3 devtools/netfs/multihost_lab.py build
sudo python3 devtools/netfs/multihost_lab.py run all
```

`publish.yml` runs the same checks and does not publish if one fails.
Also test a real shared drive between your own hosts if one is available.
That step is manual, because CI has no such drive.

## Automation

[`verify-network-fs.yml`](../.github/workflows/verify-network-fs.yml) calls these
commands: the loopback and disk tests on lock-related pull requests, and all of them
weekly, on demand, and before each release.
Keep test logic in the scripts, never in the workflow.
