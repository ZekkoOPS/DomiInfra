#!/bin/sh
set -eu

umask 077
token="$(cat /enrollment/token)"

openssl ecparam -name prime256v1 -genkey -noout -out /certs/client.key
openssl req -new -key /certs/client.key -subj '/CN=lab-linux-agent' -out /certs/client.csr

jq -n \
  --arg token "$token" \
  --rawfile csr /certs/client.csr \
  '{token:$token, csr_pem:$csr, agent_version:"alloy-lab-1"}' >/tmp/claim.json

curl --fail --silent --show-error --retry 20 --retry-delay 2 \
  -H 'Content-Type: application/json' \
  --data-binary @/tmp/claim.json \
  http://api:8000/api/v1/enrollments/claim >/tmp/claim-response.json

jq -r '.certificate' /tmp/claim-response.json >/certs/client.crt
jq -r '.ca_chain[]' /tmp/claim-response.json >/certs/client-ca.crt
test -s /certs/client.crt
test -s /certs/client-ca.crt

# Separate CA for the simulated HTTPS ingestion endpoint. The agent verifies
# this server exactly like it would verify the production reverse proxy.
openssl req -x509 -newkey rsa:2048 -nodes -days 7 \
  -keyout /certs/server-ca.key -out /certs/server-ca.crt \
  -subj '/CN=DomiInfra Lab Ingress CA'
openssl req -newkey rsa:2048 -nodes -keyout /certs/server.key \
  -out /certs/server.csr -subj '/CN=lab-agent-ingress'
printf 'subjectAltName=DNS:lab-agent-ingress\nextendedKeyUsage=serverAuth\n' >/tmp/server.ext
openssl x509 -req -days 7 -in /certs/server.csr \
  -CA /certs/server-ca.crt -CAkey /certs/server-ca.key -CAcreateserial \
  -extfile /tmp/server.ext -out /certs/server.crt

chmod 0400 /certs/client.key /certs/server.key /certs/server-ca.key
chmod 0444 /certs/client.crt /certs/client-ca.crt /certs/server.crt /certs/server-ca.crt
rm -f /enrollment/token /tmp/claim.json /tmp/claim-response.json
echo 'Autonomous lab agent enrolled; certificate material is ready'
