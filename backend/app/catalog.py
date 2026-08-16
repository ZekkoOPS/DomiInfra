from functools import lru_cache
import hashlib
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from .config import get_settings


class ParameterDefinition(BaseModel):
    type: str
    minimum: int | None = None
    maximum: int | None = None
    catalog: str | None = None


class ApprovalPolicy(BaseModel):
    production: bool = False


class CatalogAction(BaseModel):
    id: str
    name: str
    description: str
    runner: str
    playbook: str
    permissions: list[str]
    timeout_seconds: int = Field(gt=0, le=1800)
    max_parallel_targets: int = Field(gt=0, le=50)
    approval: ApprovalPolicy
    parameters: dict[str, ParameterDefinition]

    def validate_parameters(self, supplied: dict[str, str], allowed_services: set[str]) -> dict[str, Any]:
        if set(supplied) != set(self.parameters):
            raise ValueError("Les paramètres ne correspondent pas au catalogue")
        validated: dict[str, Any] = {}
        for name, definition in self.parameters.items():
            raw = supplied[name]
            if definition.type == "integer":
                value = int(raw)
                if definition.minimum is not None and value < definition.minimum:
                    raise ValueError(f"{name} est inférieur au minimum")
                if definition.maximum is not None and value > definition.maximum:
                    raise ValueError(f"{name} dépasse le maximum")
                validated[name] = value
            elif definition.type == "catalog_reference":
                if raw not in allowed_services:
                    raise ValueError(f"{name} ne figure pas dans la liste autorisée")
                validated[name] = raw
            else:
                raise ValueError("Type de paramètre non pris en charge")
        return validated


class Catalog(BaseModel):
    version: int
    actions: list[CatalogAction]

    def action(self, action_id: str) -> CatalogAction:
        try:
            return next(action for action in self.actions if action.id == action_id)
        except StopIteration as exc:
            raise KeyError(action_id) from exc


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def catalog_fingerprints(action: CatalogAction) -> tuple[str, str]:
    settings = get_settings()
    catalog_path = Path(settings.action_catalog_path).resolve()
    root = Path(settings.automation_root).resolve()
    playbook_path = (root / action.playbook).resolve()
    if root not in playbook_path.parents or not playbook_path.is_file():
        raise ValueError("Playbook absent ou hors du répertoire d'automatisation")
    from .catalog_signature import verify_catalog
    signature = verify_catalog(catalog_path, root, Path(settings.catalog_public_key_path),
                               Path(settings.catalog_signature_path))
    if not signature.valid:
        raise ValueError(f"Signature du catalogue invalide : {signature.error}")
    return file_sha256(catalog_path), file_sha256(playbook_path)


@lru_cache
def get_catalog() -> Catalog:
    path = Path(get_settings().action_catalog_path)
    return Catalog.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
