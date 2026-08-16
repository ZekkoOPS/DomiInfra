from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "DomiInfra API"
    environment: str = "development"
    database_url: str = "postgresql+asyncpg://domiinfra:domiinfra@postgres:5432/domiinfra"
    redis_url: str = "redis://redis:6379/0"
    loki_url: str = "http://loki:3100"
    public_url: str = "https://domiinfra.example.invalid"
    vault_addr: str = "http://vault:8200"
    vault_role_id: str = ""
    vault_secret_id: str = ""
    vault_pki_mount: str = "pki_int"
    zabbix_url: str = ""
    zabbix_secret_path: str = "secret/data/domiinfra/integrations/zabbix"
    zabbix_timeout_seconds: float = 5.0
    ingestion_internal_secret: str = ""
    oidc_issuer: str = ""
    oidc_jwks_url: str = ""
    oidc_audience: str = ""
    oidc_tenant_id: str = ""
    oidc_authorized_client_id: str = ""
    action_catalog_path: str = "/automation/catalog/actions.yml"
    automation_root: str = "/automation"
    execution_enabled: bool = False
    execution_output_limit: int = 100_000
    linux_ssh_secret_path: str = "secret/data/domiinfra/automation/ssh"
    catalog_signature_path: str = "/automation/catalog/signature.json"
    catalog_public_key_path: str = "/automation/trust/catalog-signing-public.pem"
    lab_execution_enabled: bool = False
    lab_ssh_key_path: str = "/run/domiinfra-lab/id_ed25519"
    lab_known_hosts_path: str = "/run/domiinfra-lab/known_hosts"
    agent_installer_path: str = "/agent-installers"
    model_config = SettingsConfigDict(env_file=".env", env_prefix="DOMIINFRA_", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
