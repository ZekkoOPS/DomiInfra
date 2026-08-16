#!/bin/sh
set -eu

[ "$(id -u)" -eq 0 ] || { echo "Run this installer as root" >&2; exit 1; }

: "${DOMIINFRA_URL:?Required, for example https://domiinfra.internal}"
: "${DOMIINFRA_ENROLLMENT_TOKEN:?Required one-time token}"
: "${DOMIINFRA_SERVER_ID:?Required inventory name}"
: "${DOMIINFRA_ENVIRONMENT:?Required}"
: "${DOMIINFRA_ALLOY_VERSION:=1.18.0}"

install_alloy() {
  if command -v alloy >/dev/null && alloy --version 2>/dev/null | grep -F "$DOMIINFRA_ALLOY_VERSION" >/dev/null; then
    return
  fi
  if command -v apt-get >/dev/null; then
    apt-get update
    apt-get install -y --no-install-recommends ca-certificates curl gpg jq openssl
    install -d -m 0755 /etc/apt/keyrings
    key_tmp="$(mktemp)"
    curl --fail --silent --show-error --proto '=https' --tlsv1.2 https://apt.grafana.com/gpg.key >"$key_tmp"
    gpg --batch --dearmor --yes --output /etc/apt/keyrings/grafana.gpg "$key_tmp"
    rm -f "$key_tmp"
    printf 'deb [signed-by=/etc/apt/keyrings/grafana.gpg] https://apt.grafana.com stable main\n' \
      >/etc/apt/sources.list.d/grafana.list
    apt-get update
    apt-get install -y --no-install-recommends "alloy=${DOMIINFRA_ALLOY_VERSION}-1"
  elif command -v dnf >/dev/null || command -v yum >/dev/null; then
    package_manager=dnf
    command -v dnf >/dev/null || package_manager=yum
    "$package_manager" install -y ca-certificates curl jq openssl
    cat >/etc/yum.repos.d/grafana.repo <<'EOF'
[grafana]
name=Grafana
baseurl=https://rpm.grafana.com
repo_gpgcheck=1
enabled=1
gpgcheck=1
gpgkey=https://rpm.grafana.com/gpg.key
sslverify=1
sslcacert=/etc/pki/tls/certs/ca-bundle.crt
EOF
    "$package_manager" install -y "alloy-${DOMIINFRA_ALLOY_VERSION}"
  else
    echo "Unsupported distribution: install Grafana Alloy ${DOMIINFRA_ALLOY_VERSION} from a signed package" >&2
    exit 1
  fi
}

install_alloy

command -v openssl >/dev/null || { echo "openssl is required" >&2; exit 1; }
command -v jq >/dev/null || { echo "jq is required" >&2; exit 1; }

umask 077
install -d -o root -g alloy -m 0750 /etc/alloy/certs
openssl ecparam -name prime256v1 -genkey -noout -out /etc/alloy/certs/client.key
openssl req -new -sha256 -key /etc/alloy/certs/client.key -subj "/CN=${DOMIINFRA_SERVER_ID}" -out /tmp/domiinfra-agent.csr

jq -n --arg token "$DOMIINFRA_ENROLLMENT_TOKEN" --arg csr "$(cat /tmp/domiinfra-agent.csr)" \
  --arg version "$(alloy --version | head -n1 | tr -cd '[:alnum:]._- ')" \
  '{token:$token,csr_pem:$csr,agent_version:$version}' >/tmp/domiinfra-claim.json
curl --fail --silent --show-error --proto '=https' --tlsv1.2 \
  -H 'Content-Type: application/json' --data-binary @/tmp/domiinfra-claim.json \
  "$DOMIINFRA_URL/api/v1/enrollments/claim" >/tmp/domiinfra-claim-response.json

jq -r '.certificate' /tmp/domiinfra-claim-response.json >/etc/alloy/certs/client.crt
jq -r '.ca_chain[]' /tmp/domiinfra-claim-response.json >/etc/alloy/certs/ca.crt
install -o root -g alloy -m 0640 "$(dirname "$0")/linux.alloy" /etc/alloy/config.alloy
install -o root -g root -m 0750 "$(dirname "$0")/renew-linux.sh" /usr/local/sbin/domiinfra-alloy-renew
install -o root -g root -m 0644 "$(dirname "$0")/domiinfra-alloy-renew.service" /etc/systemd/system/domiinfra-alloy-renew.service
install -o root -g root -m 0644 "$(dirname "$0")/domiinfra-alloy-renew.timer" /etc/systemd/system/domiinfra-alloy-renew.timer
chown root:alloy /etc/alloy/certs/*
chmod 0640 /etc/alloy/certs/client.crt /etc/alloy/certs/ca.crt
chmod 0640 /etc/alloy/certs/client.key

cat >/etc/alloy/domiinfra-agent.env <<EOF
DOMIINFRA_URL=$DOMIINFRA_URL
DOMIINFRA_SERVER_NAME=$DOMIINFRA_SERVER_ID
DOMIINFRA_SERVER_UUID=$(jq -r '.server_id' /tmp/domiinfra-claim-response.json)
EOF
chmod 0600 /etc/alloy/domiinfra-agent.env

environment_file=/etc/default/alloy
[ -d /etc/sysconfig ] && environment_file=/etc/sysconfig/alloy
touch "$environment_file"
sed -i '/^DOMIINFRA_SERVER_ID=/d;/^DOMIINFRA_ENVIRONMENT=/d;/^DOMIINFRA_LOKI_URL=/d;/^CUSTOM_ARGS=/d' "$environment_file"
cat >>"$environment_file" <<EOF
DOMIINFRA_SERVER_ID=$DOMIINFRA_SERVER_ID
DOMIINFRA_ENVIRONMENT=$DOMIINFRA_ENVIRONMENT
DOMIINFRA_LOKI_URL=$DOMIINFRA_URL/loki/api/v1/push
CUSTOM_ARGS=--disable-reporting
EOF

rm -f /tmp/domiinfra-agent.csr /tmp/domiinfra-claim.json /tmp/domiinfra-claim-response.json
systemctl enable --now alloy
systemctl restart alloy
systemctl daemon-reload
systemctl enable --now domiinfra-alloy-renew.timer
echo "Alloy enrollment completed for $DOMIINFRA_SERVER_ID"
