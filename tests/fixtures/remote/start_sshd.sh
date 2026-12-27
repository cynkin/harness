#!/bin/bash
# A throwaway SSH server for cuse's remote-machine tests (docs/designs/remote-machines.md), run as
# the distro's own user, no root: sshd unpacked into ~/sshd-root (apt-get download + dpkg-deb -x of
# openssh-server, openssh-sftp-server and libwrap0), listening on 127.0.0.1 only.
#   start_sshd.sh <public key file> [port]    prints the pid; stop it with stop_sshd.sh
set -eu
PUB="$1"
PORT="${2:-2222}"
ROOTDIR="$HOME/sshd-root"
STATE="$HOME/cuse-sshd"
mkdir -p "$STATE"
chmod 700 "$STATE"
[ -f "$STATE/host_ed25519" ] || ssh-keygen -q -t ed25519 -N "" -f "$STATE/host_ed25519"
cp "$PUB" "$STATE/authorized_keys"
chmod 600 "$STATE/authorized_keys"
cat > "$STATE/sshd_config" <<EOF
ListenAddress 127.0.0.1
Port $PORT
HostKey $STATE/host_ed25519
PidFile $STATE/sshd.pid
AuthorizedKeysFile $STATE/authorized_keys
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
UsePAM no
StrictModes no
AllowTcpForwarding no
X11Forwarding no
AllowAgentForwarding no
Subsystem sftp $ROOTDIR/usr/lib/openssh/sftp-server
EOF
export LD_LIBRARY_PATH="$ROOTDIR/usr/lib/x86_64-linux-gnu"
nohup "$ROOTDIR/usr/sbin/sshd" -f "$STATE/sshd_config" -D -e > "$STATE/sshd.log" 2>&1 &
sleep 1
cat "$STATE/sshd.pid" 2>/dev/null || { echo "sshd did not start:"; cat "$STATE/sshd.log"; exit 1; }
