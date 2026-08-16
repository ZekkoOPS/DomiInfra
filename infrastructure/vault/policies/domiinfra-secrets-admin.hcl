# Politique destinée à un jeton humain de courte durée pour l'interface Vault.
# Elle administre uniquement l'espace KV de DomiInfra et ne donne aucun accès
# aux clés PKI, aux méthodes d'authentification ou aux politiques Vault.
path "sys/internal/ui/mounts" {
  capabilities = ["read"]
}

path "sys/internal/ui/mounts/*" {
  capabilities = ["read"]
}

path "secret/data/domiinfra/*" {
  capabilities = ["create", "read", "update", "delete"]
}

path "secret/metadata/domiinfra" {
  capabilities = ["list", "read"]
}

path "secret/metadata/domiinfra/*" {
  capabilities = ["list", "read"]
}

path "secret/delete/domiinfra/*" {
  capabilities = ["update"]
}

path "secret/undelete/domiinfra/*" {
  capabilities = ["update"]
}
