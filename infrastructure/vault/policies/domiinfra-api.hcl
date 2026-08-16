path "pki_int/sign/domiinfra-agent" {
  capabilities = ["create", "update"]
}

path "pki_int/revoke" {
  capabilities = ["create", "update"]
}

path "pki_int/cert/ca" {
  capabilities = ["read"]
}

path "secret/data/domiinfra/integrations/zabbix" {
  capabilities = ["read"]
}

# Les identifiants d'hôtes sont lus à la demande par le worker. La politique ne
# permet ni leur énumération, ni leur création, modification ou suppression.
path "secret/data/domiinfra/hosts/*" {
  capabilities = ["read"]
}

path "secret/data/domiinfra/automation/ssh" {
  capabilities = ["read"]
}
