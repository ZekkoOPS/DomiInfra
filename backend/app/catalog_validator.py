"""Validation hors ligne du catalogue d'actions DomiInfra.

Cette commande ne contacte ni la base, ni Vault, ni les serveurs cibles. Elle est
destinee a etre executee avant chaque publication du catalogue.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from .catalog import Catalog


ALLOWED_ROLES = {"admin", "operator", "developer"}
ALLOWED_RUNNERS = {"ansible"}
ALLOWED_PARAMETER_TYPES = {"integer", "catalog_reference"}
FORBIDDEN_MODULES = {
    "ansible.builtin.command",
    "ansible.builtin.raw",
    "ansible.builtin.script",
    "ansible.builtin.shell",
    "ansible.windows.win_command",
    "ansible.windows.win_powershell",
    "ansible.windows.win_shell",
    "command",
    "raw",
    "script",
    "shell",
    "win_command",
    "win_powershell",
    "win_shell",
}
ACTION_ID_RE = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
PARAMETER_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")


@dataclass
class ValidationReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    fingerprints: dict[str, str] = field(default_factory=dict)

    @property
    def valid(self) -> bool:
        return not self.errors


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _module_names(value: Any) -> set[str]:
    """Collecte les cles de modules dans les listes de taches Ansible."""
    found: set[str] = set()
    if isinstance(value, list):
        for item in value:
            found.update(_module_names(item))
    elif isinstance(value, dict):
        for key, child in value.items():
            if key in FORBIDDEN_MODULES:
                found.add(key)
            if key in {"tasks", "pre_tasks", "post_tasks", "handlers", "block", "rescue", "always"}:
                found.update(_module_names(child))
    return found


def validate_catalog(catalog_path: Path, automation_root: Path) -> ValidationReport:
    report = ValidationReport()
    catalog_path = catalog_path.resolve()
    automation_root = automation_root.resolve()

    if not catalog_path.is_file():
        report.errors.append(f"Catalogue introuvable : {catalog_path}")
        return report

    try:
        raw = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
        catalog = Catalog.model_validate(raw)
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        report.errors.append(f"Catalogue YAML invalide : {exc}")
        return report

    report.fingerprints[str(catalog_path)] = _sha256(catalog_path)
    ids = [action.id for action in catalog.actions]
    duplicates = sorted({item for item in ids if ids.count(item) > 1})
    if duplicates:
        report.errors.append(f"Identifiants d'action dupliques : {', '.join(duplicates)}")

    for action in catalog.actions:
        prefix = f"Action {action.id!r}"
        if not ACTION_ID_RE.fullmatch(action.id):
            report.errors.append(f"{prefix} : identifiant invalide")
        if action.runner not in ALLOWED_RUNNERS:
            report.errors.append(f"{prefix} : runner non autorise ({action.runner})")
        roles = set(action.permissions)
        if not roles or not roles <= ALLOWED_ROLES:
            report.errors.append(f"{prefix} : roles invalides ({', '.join(sorted(roles))})")
        if len(roles) != len(action.permissions):
            report.errors.append(f"{prefix} : role duplique")

        relative = Path(action.playbook)
        playbook = (automation_root / relative).resolve()
        if relative.is_absolute() or automation_root not in playbook.parents:
            report.errors.append(f"{prefix} : chemin de playbook hors de /automation")
            continue
        if relative.parts[:1] != ("playbooks",) or playbook.suffix not in {".yml", ".yaml"}:
            report.errors.append(f"{prefix} : le playbook doit etre un YAML sous playbooks/")
            continue
        if not playbook.is_file():
            report.errors.append(f"{prefix} : playbook introuvable ({action.playbook})")
            continue

        report.fingerprints[action.playbook] = _sha256(playbook)
        try:
            documents = list(yaml.safe_load_all(playbook.read_text(encoding="utf-8")))
        except (OSError, yaml.YAMLError) as exc:
            report.errors.append(f"{prefix} : playbook YAML invalide ({exc})")
            continue
        forbidden = sorted(_module_names(documents) & FORBIDDEN_MODULES)
        if forbidden:
            report.errors.append(f"{prefix} : modules interdits ({', '.join(forbidden)})")

        for name, definition in action.parameters.items():
            if not PARAMETER_RE.fullmatch(name):
                report.errors.append(f"{prefix} : nom de parametre invalide ({name})")
            if definition.type not in ALLOWED_PARAMETER_TYPES:
                report.errors.append(f"{prefix} : type de parametre interdit ({definition.type})")
            elif definition.type == "integer":
                if definition.minimum is None or definition.maximum is None:
                    report.errors.append(f"{prefix} : {name} doit avoir un minimum et un maximum")
                elif definition.minimum > definition.maximum:
                    report.errors.append(f"{prefix} : bornes inversees pour {name}")
            elif definition.catalog != "target.allowed_services":
                report.errors.append(f"{prefix} : catalogue de reference non autorise pour {name}")

    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Valide le catalogue d'actions DomiInfra")
    parser.add_argument("--catalog", type=Path, default=Path("/automation/catalog/actions.yml"))
    parser.add_argument("--root", type=Path, default=Path("/automation"))
    args = parser.parse_args()
    report = validate_catalog(args.catalog, args.root)

    for error in report.errors:
        print(f"ERREUR  {error}")
    for warning in report.warnings:
        print(f"ATTENTION  {warning}")
    if report.valid:
        print(f"OK  Catalogue valide : {len(report.fingerprints) - 1} playbook(s)")
        for path, digest in sorted(report.fingerprints.items()):
            print(f"SHA256  {digest}  {path}")
        return 0
    print(f"ECHEC  {len(report.errors)} erreur(s)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
