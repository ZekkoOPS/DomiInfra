#!/bin/sh
set -eu

: "${VAULT_ADDR:?VAULT_ADDR is required}"
# Le CLI utilise le jeton de la session `vault login`; il n'est jamais passé
# dans la ligne de commande ni écrit dans le dépôt.

vault auth enable approle 2>/dev/null || true
vault secrets enable -path=secret kv-v2 2>/dev/null || true
vault secrets enable -path=pki_int pki 2>/dev/null || true
vault secrets tune -max-lease-ttl=8760h pki_int

# For the first self-hosted deployment this CA lives in Vault. Before exposing
# ingestion outside the internal network, replace it with an intermediate CA
# signed by the organisation's offline root.
if ! vault read pki_int/cert/ca >/dev/null 2>&1; then
  vault write -field=certificate pki_int/root/generate/internal \
    common_name="DomiInfra Alloy Intermediate CA" ttl=8760h \
    > /tmp/domiinfra-alloy-ca.crt
fi

vault write pki_int/config/urls \
  issuing_certificates="${VAULT_ADDR}/v1/pki_int/ca" \
  crl_distribution_points="${VAULT_ADDR}/v1/pki_int/crl"

vault write pki_int/roles/domiinfra-agent \
  allow_any_name=true enforce_hostnames=true \
  client_flag=true server_flag=false code_signing_flag=false email_protection_flag=false \
  key_type=ec key_bits=256 max_ttl=2160h no_store=false

vault policy write domiinfra-api /vault/policies/domiinfra-api.hcl
vault policy write domiinfra-secrets-admin /vault/policies/domiinfra-secrets-admin.hcl
vault write auth/approle/role/domiinfra-api token_policies=domiinfra-api token_ttl=15m token_max_ttl=30m secret_id_ttl=0

echo "ROLE_ID=$(vault read -field=role_id auth/approle/role/domiinfra-api/role-id)"
echo "Create a wrapped SecretID separately and deliver it through the deployment secret store:"
echo "vault write -wrap-ttl=10m -f auth/approle/role/domiinfra-api/secret-id"
