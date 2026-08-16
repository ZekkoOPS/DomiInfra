#!/bin/sh
set -eu

profile="${LAB_PROFILE:-healthy}"
host_id="${LAB_HOST_ID:?LAB_HOST_ID is required}"
public_key=/run/domiinfra-lab/id_ed25519.pub
host_key="/run/domiinfra-lab/${host_id}_host_key"

for _ in $(seq 1 30); do
  [ -s "$public_key" ] && break
  sleep 1
done

if [ ! -s "$public_key" ]; then
  echo "Lab SSH public key is unavailable" >&2
  exit 1
fi

rm -f /home/domiinfra/.ssh/authorized_keys
cp "$public_key" /home/domiinfra/.ssh/authorized_keys
chmod 600 /home/domiinfra/.ssh/authorized_keys
chown domiinfra:domiinfra /home/domiinfra/.ssh/authorized_keys
cp "$host_key" /etc/ssh/ssh_host_ed25519_key
chmod 600 /etc/ssh/ssh_host_ed25519_key
chown root:root /etc/ssh/ssh_host_ed25519_key

cat >/etc/ssh/sshd_config <<'EOF'
Port 2222
ListenAddress 0.0.0.0
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
PubkeyAuthentication yes
AllowUsers domiinfra
AllowTcpForwarding no
X11Forwarding no
PermitTunnel no
GatewayPorts no
ClientAliveInterval 60
ClientAliveCountMax 2
HostKey /etc/ssh/ssh_host_ed25519_key
Subsystem sftp internal-sftp
EOF

echo "$profile" >/var/lib/domiinfra-lab-profile
if [ "$profile" = "degraded" ]; then
  echo "stopped" >/var/lib/domiinfra-lab-service
  printf '%s ERROR application service unavailable\n' "$(date -Iseconds)" >/var/log/domiinfra-lab/application.log
  dd if=/dev/zero of=/tmp/domiinfra-lab-disk-pressure bs=1M count=16 status=none
else
  echo "running" >/var/lib/domiinfra-lab-service
  printf '%s INFO application service ready\n' "$(date -Iseconds)" >/var/log/domiinfra-lab/application.log
fi

# Produit un faible flux déterministe pour tester le suivi Loki sans bruit excessif.
(
  while sleep 30; do
    if [ "$profile" = "degraded" ]; then
      printf '%s WARNING application heartbeat degraded\n' "$(date -Iseconds)"
    else
      printf '%s INFO application heartbeat healthy\n' "$(date -Iseconds)"
    fi >>/var/log/domiinfra-lab/application.log
  done
) &

exec /usr/sbin/sshd -D -e
