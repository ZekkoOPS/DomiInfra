import asyncio
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .config import get_settings


class ZabbixUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class ZabbixHostState:
    host_id: str
    host: str
    name: str
    status: str
    available: int
    problems: int
    highest_severity: int
    cpu_percent: int | None
    memory_percent: int | None
    disk_percent: int | None


_token_cache: tuple[str, float] | None = None
_token_lock = asyncio.Lock()


async def _vault_token() -> str:
    settings = get_settings()
    if not settings.vault_role_id or not settings.vault_secret_id:
        raise ZabbixUnavailable("AppRole Vault non configuré")
    async with httpx.AsyncClient(timeout=settings.zabbix_timeout_seconds) as client:
        response = await client.post(
            f"{settings.vault_addr}/v1/auth/approle/login",
            json={"role_id": settings.vault_role_id, "secret_id": settings.vault_secret_id},
        )
    if response.is_error:
        raise ZabbixUnavailable("Authentification Vault indisponible")
    return str(response.json()["auth"]["client_token"])


async def zabbix_token() -> str:
    global _token_cache
    now = time.monotonic()
    if _token_cache and _token_cache[1] > now:
        return _token_cache[0]
    async with _token_lock:
        now = time.monotonic()
        if _token_cache and _token_cache[1] > now:
            return _token_cache[0]
        settings = get_settings()
        vault_token = await _vault_token()
        async with httpx.AsyncClient(timeout=settings.zabbix_timeout_seconds) as client:
            response = await client.get(
                f"{settings.vault_addr}/v1/{settings.zabbix_secret_path.lstrip('/')}",
                headers={"X-Vault-Token": vault_token},
            )
        if response.is_error:
            raise ZabbixUnavailable("Secret Zabbix absent ou inaccessible dans Vault")
        try:
            token = str(response.json()["data"]["data"]["token"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ZabbixUnavailable("Le secret Vault Zabbix ne contient pas le champ token") from exc
        if not token:
            raise ZabbixUnavailable("Jeton Zabbix vide")
        _token_cache = (token, now + 300)
        return token


async def _call(method: str, params: dict[str, Any], *, authenticated: bool = True) -> Any:
    settings = get_settings()
    if not settings.zabbix_url:
        raise ZabbixUnavailable("URL Zabbix non configurée")
    headers = {"Content-Type": "application/json-rpc", "Accept": "application/json"}
    if authenticated:
        headers["Authorization"] = f"Bearer {await zabbix_token()}"
    payload = {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}
    try:
        async with httpx.AsyncClient(timeout=settings.zabbix_timeout_seconds) as client:
            response = await client.post(settings.zabbix_url, headers=headers, json=payload)
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ZabbixUnavailable("API Zabbix injoignable") from exc
    if "error" in body:
        message = body["error"].get("data") or body["error"].get("message") or "Erreur Zabbix"
        raise ZabbixUnavailable(str(message))
    return body.get("result")


async def version() -> str:
    return str(await _call("apiinfo.version", {}, authenticated=False))


def health_from_zabbix(available: int, highest_severity: int) -> str:
    if available == 2 or highest_severity >= 4:
        return "critical"
    if highest_severity >= 2:
        return "warning"
    if available == 1:
        return "healthy"
    return "unknown"


async def host_states() -> dict[str, ZabbixHostState]:
    hosts = await _call(
        "host.get",
        {
            "output": ["hostid", "host", "name", "status"],
            "selectInterfaces": ["available"],
            "monitored_hosts": True,
        },
    )
    host_ids = [str(host["hostid"]) for host in hosts]
    problems = await _call(
        "problem.get",
        {
            "output": ["eventid", "severity"],
            "hostids": host_ids,
            "selectHosts": ["hostid"],
            "recent": False,
            "suppressed": False,
        },
    ) if host_ids else []
    items = await _call(
        "item.get",
        {
            "output": ["hostid", "key_", "lastvalue"],
            "hostids": host_ids,
            "filter": {"key_": ["system.cpu.util", "vm.memory.size[pused]", "vfs.fs.size[/,pused]", "vfs.fs.size[C:,pused]"]},
            "monitored": True,
        },
    ) if host_ids else []
    by_host: dict[str, list[int]] = {host_id: [] for host_id in host_ids}
    for problem in problems:
        severity = int(problem.get("severity", 0))
        for host in problem.get("hosts", []):
            by_host.setdefault(str(host["hostid"]), []).append(severity)

    metrics: dict[str, dict[str, int]] = {host_id: {} for host_id in host_ids}
    for item in items:
        try:
            value = max(0, min(100, round(float(item.get("lastvalue", 0)))))
        except (TypeError, ValueError):
            continue
        metrics.setdefault(str(item["hostid"]), {})[str(item["key_"])] = value

    result: dict[str, ZabbixHostState] = {}
    for host in hosts:
        interfaces = host.get("interfaces") or []
        availability = max((int(item.get("available", 0)) for item in interfaces), default=0)
        severities = by_host.get(str(host["hostid"]), [])
        host_metrics = metrics.get(str(host["hostid"]), {})
        state = ZabbixHostState(
            host_id=str(host["hostid"]), host=str(host["host"]), name=str(host.get("name") or host["host"]),
            status=health_from_zabbix(availability, max(severities, default=0)), available=availability,
            problems=len(severities), highest_severity=max(severities, default=0),
            cpu_percent=host_metrics.get("system.cpu.util"),
            memory_percent=host_metrics.get("vm.memory.size[pused]"),
            disk_percent=host_metrics.get("vfs.fs.size[/,pused]", host_metrics.get("vfs.fs.size[C:,pused]")),
        )
        result[state.host.casefold()] = state
        result[state.name.casefold()] = state
    return result


def match_host(states: dict[str, ZabbixHostState], hostname: str, name: str) -> ZabbixHostState | None:
    for candidate in (hostname, name, hostname.split(".", 1)[0]):
        if state := states.get(candidate.casefold()):
            return state
    return None
