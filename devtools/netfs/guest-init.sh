#!/bin/bash
# PID 1 inside a multihost_lab.py VM. The kernel command line sets lab_mode, lab_ip,
# lab_host, and lab_mid. The root disk is read-only; all state lives in tmpfs.
export PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root PS1= PYTHONDONTWRITEBYTECODE=1
mount -t proc proc /proc
mount -t sysfs sys /sys
mkdir -p /dev/shm && mount -t tmpfs tmpfs /dev/shm
for d in /run /tmp /mnt /var/lib/nfs; do mount -t tmpfs tmpfs "$d"; done
for word in $(cat /proc/cmdline); do case $word in lab_*=*) export "${word?}" ;; esac; done

mkdir -p /run/etc /run/rpcbind /var/lib/nfs/sm /var/lib/nfs/v4recovery /mnt/{nfs4,nfs3,9p,ctl,code}
cp -a /etc/. /run/etc
mount --bind /run/etc /etc
hostname "$lab_host"
echo "$lab_mid" >/etc/machine-id
echo "10.9.0.1 server" >>/etc/hosts
ip link set lo up

if [ "$lab_mode" = sandbox ]; then
    # Snapshot test: a serial shell instead of 9p, because 9p blocks VM migration.
    modprobe nfsv4
    mount -o ro /dev/vdb /mnt/code
    while :; do setsid -c bash --norc --noediting -i </dev/ttyS0 >/dev/ttyS0 2>&1; done
fi

nic=$(basename "$(ls -d /sys/class/net/e*)")
ip addr add "$lab_ip/24" dev "$nic"
ip link set "$nic" up
modprobe 9pnet_virtio
mount -t 9p -o trans=virtio,version=9p2000.L,cache=none ctl /mnt/ctl
mount -t 9p -o trans=virtio,version=9p2000.L shared /mnt/9p
echo "$nic" >/run/nic

# Run each command file the driver drops in our control directory.
inbox=/mnt/ctl/$lab_host
touch "$inbox/up"
while :; do
    for f in "$inbox"/*.sh; do
        [ -e "$f" ] || continue
        base=${f%.sh}
        mv "$f" "$base.run"
        (
            bash "$base.run" >"$base.out" 2>&1
            echo $? >"$base.tmp"
            mv "$base.tmp" "$base.rc"
        ) &
    done
    sleep 0.2
done
