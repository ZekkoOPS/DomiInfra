#!/bin/sh
set -eu

config=/etc/alloy/domiinfra-agent.env
cert_dir=/etc/alloy/certs
[ -r "$config" ] || { echo "Missing $config" >&2; exit 1; }
. "$config"

# Daily execution, but rotate only during the final 30 days.
if openssl x509 -checkend 2592000 -noout -in "$cert_dir/client.crt"; then
  exit 0
fi

work="$(mktemp -d /tmp/domiinfra-renew.XXXXXX)"
trap 'rm -rf "$work"' EXIT INT TERM
umask 077
openssl ecparam -name prime256v1 -genkey -noout -out "$work/client.key"
openssl req -new -sha256 -key "$work/client.key" \
  -subj "/CN=${DOMIINFRA_SERVER_NAME}" -out "$work/client.csr"
jq -n --rawfile csr "$work/client.csr" --arg version "$(alloy --version | head -n1 | tr -cd '[:alnum:]._- ')" \
  '{csr_pem:$csr,agent_version:$version}' >"$work/request.json"

curl --fail --silent --show-error --proto '=https' --tlsv1.2 \
  --cert "$cert_dir/client.crt" --key "$cert_dir/client.key" --cacert "$cert_dir/ca.crt" \
  -H 'Content-Type: application/json' --data-binary @"$work/request.json" \
  "$DOMIINFRA_URL/api/v1/agents/$DOMIINFRA_SERVER_UUID/renew" >"$work/response.json"

jq -er '.certificate' "$work/response.json" >"$work/client.crt"
jq -er '.ca_chain[]' "$work/response.json" >"$work/ca.crt"
openssl x509 -in "$work/client.crt" -noout >/dev/null
install -o root -g alloy -m 0640 "$work/client.key" "$cert_dir/client.key"
install -o root -g alloy -m 0640 "$work/client.crt" "$cert_dir/client.crt"
install -o root -g alloy -m 0640 "$work/ca.crt" "$cert_dir/ca.crt"
systemctl restart alloy
logger -t domiinfra-agent "Alloy client certificate renewed"
