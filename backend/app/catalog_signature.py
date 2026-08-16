"""Signature et vérification Ed25519 du catalogue d'automatisation."""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .catalog import Catalog, file_sha256
from .catalog_validator import validate_catalog


@dataclass(frozen=True)
class SignatureStatus:
    valid: bool
    signer: str | None = None
    signed_at: str | None = None
    fingerprint: str | None = None
    error: str | None = None


def _canonical(value: dict[str, Any]) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _files(catalog_path: Path, automation_root: Path) -> tuple[Catalog, dict[str, str]]:
    catalog = Catalog.model_validate(yaml.safe_load(catalog_path.read_text(encoding="utf-8")))
    files = {"catalog/actions.yml": file_sha256(catalog_path)}
    for action in catalog.actions:
        playbook = (automation_root / action.playbook).resolve()
        if automation_root.resolve() not in playbook.parents or not playbook.is_file():
            raise ValueError(f"Playbook absent ou hors automation : {action.playbook}")
        files[action.playbook] = file_sha256(playbook)
    return catalog, dict(sorted(files.items()))


def generate_keys(private_path: Path, public_path: Path) -> None:
    if private_path.exists() or public_path.exists():
        raise FileExistsError("Une clé existe déjà ; rotation explicite requise")
    private_path.parent.mkdir(parents=True, exist_ok=True)
    public_path.parent.mkdir(parents=True, exist_ok=True)
    private_key = Ed25519PrivateKey.generate()
    private_path.write_bytes(private_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ))
    public_path.write_bytes(private_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ))
    os.chmod(private_path, 0o600)


def sign_catalog(catalog_path: Path, automation_root: Path, private_path: Path,
                 signature_path: Path, signer: str) -> SignatureStatus:
    report = validate_catalog(catalog_path, automation_root)
    if not report.valid:
        raise ValueError("Catalogue refusé : " + "; ".join(report.errors))
    catalog, files = _files(catalog_path, automation_root)
    manifest = {
        "schema": 1,
        "catalog_version": catalog.version,
        "signed_at": datetime.now(UTC).isoformat(),
        "signer": signer,
        "files": files,
    }
    private_key = serialization.load_pem_private_key(private_path.read_bytes(), password=None)
    if not isinstance(private_key, Ed25519PrivateKey):
        raise ValueError("La clé privée n'est pas une clé Ed25519")
    signature = private_key.sign(_canonical(manifest))
    document = {"manifest": manifest, "signature": base64.b64encode(signature).decode("ascii")}
    signature_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = signature_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(signature_path)
    return SignatureStatus(True, signer, manifest["signed_at"], file_sha256(signature_path))


def verify_catalog(catalog_path: Path, automation_root: Path, public_path: Path,
                   signature_path: Path) -> SignatureStatus:
    try:
        document = json.loads(signature_path.read_text(encoding="utf-8"))
        manifest, encoded = document["manifest"], document["signature"]
        public_key = serialization.load_pem_public_key(public_path.read_bytes())
        if not isinstance(public_key, Ed25519PublicKey):
            raise ValueError("La clé publique n'est pas Ed25519")
        public_key.verify(base64.b64decode(encoded, validate=True), _canonical(manifest))
        catalog, current_files = _files(catalog_path, automation_root)
        if manifest.get("schema") != 1 or manifest.get("catalog_version") != catalog.version:
            raise ValueError("Version du manifeste incompatible")
        if manifest.get("files") != current_files:
            raise ValueError("Le catalogue ou un playbook a changé depuis la signature")
        return SignatureStatus(True, str(manifest.get("signer")), str(manifest.get("signed_at")),
                               file_sha256(signature_path))
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError, InvalidSignature) as exc:
        return SignatureStatus(False, error=str(exc) or "Signature Ed25519 invalide")


def main() -> int:
    parser = argparse.ArgumentParser(description="Gère la signature Ed25519 du catalogue DomiInfra")
    sub = parser.add_subparsers(dest="command", required=True)
    keygen = sub.add_parser("keygen")
    keygen.add_argument("--private", type=Path, required=True)
    keygen.add_argument("--public", type=Path, required=True)
    sign = sub.add_parser("sign")
    sign.add_argument("--catalog", type=Path, default=Path("/automation/catalog/actions.yml"))
    sign.add_argument("--root", type=Path, default=Path("/automation"))
    sign.add_argument("--private", type=Path, required=True)
    sign.add_argument("--signature", type=Path, default=Path("/automation/catalog/signature.json"))
    sign.add_argument("--signer", required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("--catalog", type=Path, default=Path("/automation/catalog/actions.yml"))
    verify.add_argument("--root", type=Path, default=Path("/automation"))
    verify.add_argument("--public", type=Path, default=Path("/automation/trust/catalog-signing-public.pem"))
    verify.add_argument("--signature", type=Path, default=Path("/automation/catalog/signature.json"))
    args = parser.parse_args()
    try:
        if args.command == "keygen":
            generate_keys(args.private, args.public)
            print("OK  Paire de clés Ed25519 générée")
        elif args.command == "sign":
            print(asdict(sign_catalog(args.catalog, args.root, args.private, args.signature, args.signer)))
        else:
            status = verify_catalog(args.catalog, args.root, args.public, args.signature)
            print(asdict(status))
            return 0 if status.valid else 1
        return 0
    except Exception as exc:
        print(f"ECHEC  {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
