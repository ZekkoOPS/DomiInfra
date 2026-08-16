"""Exécuteur Ansible fermé : catalogue épinglé, secrets Vault et fichiers éphémères."""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import httpx
import yaml

from .catalog import CatalogAction, file_sha256, get_catalog
from .catalog_validator import validate_catalog
from .catalog_signature import verify_catalog
from .config import get_settings
from .models import ActionJob, Server


ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
SECRET_KEYS = {"password", "private_key", "token", "secret", "secret_id", "become_pass", "become_password"}


class ExecutionRefused(RuntimeError):
    pass


@dataclass
class TargetResult:
    output: str
    succeeded: bool


async def _vault_token(client: httpx.AsyncClient) -> str:
    settings = get_settings()
    if not settings.vault_role_id or not settings.vault_secret_id:
        raise ExecutionRefused("Vault AppRole n'est pas configuré pour le worker")
    response = await client.post(
        f"{settings.vault_addr}/v1/auth/approle/login",
        json={"role_id": settings.vault_role_id, "secret_id": settings.vault_secret_id},
    )
    if response.status_code != 200:
        raise ExecutionRefused("Authentification Vault refusée")
    return str(response.json()["auth"]["client_token"])


async def _vault_secret(client: httpx.AsyncClient, token: str, path: str, *, required: bool = True) -> dict[str, str]:
    settings = get_settings()
    response = await client.get(f"{settings.vault_addr}/v1/{path}", headers={"X-Vault-Token": token})
    if response.status_code == 404 and not required:
        return {}
    if response.status_code != 200:
        raise ExecutionRefused(f"Secret Vault indisponible : {path}")
    data = response.json().get("data", {}).get("data", {})
    if not isinstance(data, dict):
        raise ExecutionRefused("Format de secret Vault invalide")
    return {str(key): str(value) for key, value in data.items()}


async def _credential(server: Server) -> dict[str, str]:
    if not server.credential_ref.startswith("secret/data/domiinfra/hosts/"):
        raise ExecutionRefused("Référence de secret hôte non autorisée")
    settings = get_settings()
    async with httpx.AsyncClient(timeout=10) as client:
        token = await _vault_token(client)
        host = await _vault_secret(client, token, server.credential_ref, required=False)
        if server.transport == "ssh":
            shared = await _vault_secret(client, token, settings.linux_ssh_secret_path)
            # Les valeurs globales ne peuvent pas être remplacées par un secret hôte.
            return {**host, "username": "ansible", "private_key": shared.get("private_key", ""),
                    "known_hosts": shared.get("known_hosts", "")}
        return host


def _sanitize(output: str, secrets: dict[str, str]) -> str:
    clean = ANSI_RE.sub("", output).replace("\x00", "")
    for key, value in secrets.items():
        if key.lower() in SECRET_KEYS and value:
            clean = clean.replace(value, "[SECRET MASQUÉ]")
    limit = get_settings().execution_output_limit
    return clean[:limit] + ("\n[sortie tronquée]" if len(clean) > limit else "")


def _inventory(server: Server, credential: dict[str, str], workspace: Path) -> tuple[dict, dict[str, str]]:
    username = credential.get("username", "")
    if not username:
        raise ExecutionRefused("Le secret Vault ne contient pas username")
    variables: dict[str, object] = {
        "ansible_host": server.ip_address,
        "ansible_port": server.connection_port,
        "ansible_user": username,
    }
    environment: dict[str, str] = {}
    if server.transport == "ssh":
        private_key = credential.get("private_key", "")
        known_hosts = credential.get("known_hosts", "")
        if not private_key or not known_hosts:
            raise ExecutionRefused("SSH exige private_key et known_hosts dans Vault")
        key_path, hosts_path = workspace / "id_key", workspace / "known_hosts"
        key_path.write_text(private_key, encoding="utf-8")
        hosts_path.write_text(known_hosts, encoding="utf-8")
        os.chmod(key_path, 0o600)
        os.chmod(hosts_path, 0o600)
        variables.update({
            "ansible_connection": "ssh",
            "ansible_ssh_private_key_file": str(key_path),
            "ansible_ssh_common_args": f"-o UserKnownHostsFile={hosts_path} -o StrictHostKeyChecking=yes -o BatchMode=yes",
        })
        become_password = credential.get("become_password") or credential.get("become_pass")
        if become_password:
            variables.update({
                "ansible_become": True,
                "ansible_become_method": "sudo",
                "ansible_become_user": "root",
                "ansible_become_password": become_password,
            })
    elif server.transport == "winrm":
        password = credential.get("password", "")
        if not password or server.connection_port != 5986:
            raise ExecutionRefused("WinRM exige un mot de passe Vault et HTTPS sur le port 5986")
        variables.update({
            "ansible_connection": "winrm",
            "ansible_password": password,
            "ansible_winrm_transport": "ntlm",
            "ansible_winrm_scheme": "https",
            "ansible_winrm_server_cert_validation": "validate",
        })
    else:
        raise ExecutionRefused("Transport non pris en charge")
    return {"all": {"hosts": {server.name: variables}}}, environment


def _run_target(action: CatalogAction, server: Server, credential: dict[str, str], parameters: dict) -> TargetResult:
    settings = get_settings()
    playbook = (Path(settings.automation_root) / action.playbook).resolve()
    with tempfile.TemporaryDirectory(prefix="domiinfra-job-") as temporary:
        workspace = Path(temporary)
        os.chmod(workspace, 0o700)
        inventory, extra_environment = _inventory(server, credential, workspace)
        inventory_path, vars_path = workspace / "inventory.yml", workspace / "vars.yml"
        inventory_path.write_text(yaml.safe_dump(inventory, sort_keys=False), encoding="utf-8")
        vars_path.write_text(yaml.safe_dump(parameters, sort_keys=True), encoding="utf-8")
        os.chmod(inventory_path, 0o600)
        os.chmod(vars_path, 0o600)
        environment = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(workspace),
            "ANSIBLE_CONFIG": "/dev/null",
            "ANSIBLE_HOST_KEY_CHECKING": "True",
            "ANSIBLE_NOCOLOR": "True",
            "ANSIBLE_RETRY_FILES_ENABLED": "False",
            "ANSIBLE_LOCAL_TEMP": str(workspace / "local-tmp"),
            "ANSIBLE_REMOTE_TEMP": "/tmp/.domiinfra-ansible",
            **extra_environment,
        }
        command = ["ansible-playbook", "--inventory", str(inventory_path), "--extra-vars", f"@{vars_path}",
                   "--forks", "1", "--timeout", "15", str(playbook)]
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=action.timeout_seconds,
                                    check=False, cwd=workspace, env=environment)
            output = _sanitize(result.stdout + result.stderr, credential)
            return TargetResult(output=output, succeeded=result.returncode == 0)
        except subprocess.TimeoutExpired as exc:
            partial = (exc.stdout or "") + (exc.stderr or "")
            return TargetResult(output=_sanitize(str(partial) + "\nDélai d'exécution dépassé", credential), succeeded=False)


async def execute_target(job: ActionJob, server: Server) -> TargetResult:
    settings = get_settings()
    if not settings.execution_enabled and job.action_id != "connection_check":
        raise ExecutionRefused("Exécuteur de production désactivé (DOMIINFRA_EXECUTION_ENABLED=false)")
    report = validate_catalog(Path(settings.action_catalog_path), Path(settings.automation_root))
    if not report.valid:
        raise ExecutionRefused("Catalogue refusé par le validateur")
    signature = verify_catalog(Path(settings.action_catalog_path), Path(settings.automation_root),
                               Path(settings.catalog_public_key_path), Path(settings.catalog_signature_path))
    if not signature.valid:
        raise ExecutionRefused(f"Signature du catalogue invalide : {signature.error}")
    catalog = get_catalog()
    try:
        action = catalog.action(job.action_id)
    except KeyError as exc:
        raise ExecutionRefused("Action absente du catalogue courant") from exc
    playbook = (Path(settings.automation_root) / action.playbook).resolve()
    if not job.catalog_sha256 or not job.playbook_sha256:
        raise ExecutionRefused("Job ancien sans empreinte d'intégrité")
    if file_sha256(Path(settings.action_catalog_path)) != job.catalog_sha256 or file_sha256(playbook) != job.playbook_sha256:
        raise ExecutionRefused("Catalogue ou playbook modifié depuis la demande : exécution annulée")
    credential = await _credential(server)
    return await asyncio.to_thread(_run_target, action, server, credential, job.parameters)
