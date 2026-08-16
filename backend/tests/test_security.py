import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.catalog_signature import verify_catalog
from app.config import Settings
from app.executor import _sanitize
from app.main import ApprovalDecision, approve_action, reject_action
from app.models import ActionJob
from app.rbac import DEFAULT_ROLE_PERMISSIONS, permissions_for
from app.security import Principal, current_principal


class EmptyScalarResult:
    def all(self):
        return []


class EmptyPolicySession:
    async def scalars(self, _query):
        return EmptyScalarResult()


class JobSession:
    def __init__(self, job):
        self.job = job

    async def get(self, *_args, **_kwargs):
        return self.job


def oidc_settings() -> Settings:
    return Settings(
        oidc_issuer="https://login.microsoftonline.com/tenant/v2.0",
        oidc_jwks_url="https://login.microsoftonline.com/tenant/discovery/v2.0/keys",
        oidc_audience="api-client",
        oidc_tenant_id="tenant",
        oidc_authorized_client_id="web-client",
    )


class IdentitySecurityTests(unittest.IsolatedAsyncioTestCase):
    async def principal(self, claims):
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="signed-token")
        jwk = SimpleNamespace(get_signing_key_from_jwt=lambda _token: SimpleNamespace(key="public-key"))
        with patch("app.security.jwt.PyJWKClient", return_value=jwk), patch("app.security.jwt.decode", return_value=claims):
            return await current_principal(credentials, oidc_settings())

    async def test_maps_only_expected_entra_roles(self):
        principal = await self.principal({"sub": "subject", "oid": "object", "tid": "tenant", "azp": "web-client",
                                          "preferred_username": "admin@example.test", "roles": ["DomiInfra.Admin"]})
        self.assertEqual(principal.roles, frozenset({"admin"}))
        self.assertEqual(principal.subject, "object")

    async def test_rejects_token_from_another_tenant(self):
        with self.assertRaises(HTTPException) as raised:
            await self.principal({"sub": "subject", "tid": "evil-tenant", "azp": "web-client", "roles": ["DomiInfra.Admin"]})
        self.assertEqual(raised.exception.status_code, 401)

    async def test_rejects_token_issued_to_another_client(self):
        with self.assertRaises(HTTPException) as raised:
            await self.principal({"sub": "subject", "tid": "tenant", "azp": "other-client", "roles": ["DomiInfra.Admin"]})
        self.assertEqual(raised.exception.status_code, 401)


class AuthorizationTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_roles_follow_least_privilege(self):
        for role, expected in DEFAULT_ROLE_PERMISSIONS.items():
            granted = await permissions_for(EmptyPolicySession(), Principal(role, f"{role}@example.test", frozenset({role})))
            self.assertEqual(granted, frozenset(expected))
        self.assertIn("administration.manage", DEFAULT_ROLE_PERMISSIONS["admin"])
        self.assertNotIn("actions.approve", DEFAULT_ROLE_PERMISSIONS["operator"])
        self.assertNotIn("actions.execute", DEFAULT_ROLE_PERMISSIONS["developer"])
        self.assertNotIn("inventory.manage", DEFAULT_ROLE_PERMISSIONS["developer"])

    async def test_requester_cannot_approve_or_reject_own_action(self):
        job = ActionJob(id=uuid4(), action_id="restart_service", action_version=1, environment="production",
                        state="pending_approval", parameters={}, reason="Maintenance validée",
                        requested_by_subject="same-user", requested_by_username="operator@example.test")
        principal = Principal("same-user", "operator@example.test", frozenset({"admin"}))
        request = SimpleNamespace(headers={}, client=None)
        for decision in (approve_action, reject_action):
            with self.assertRaises(HTTPException) as raised:
                await decision(job.id, ApprovalDecision(comment="Contrôle à quatre yeux"), request, principal, JobSession(job))
            self.assertEqual(raised.exception.status_code, 403)


class IntegrityAndSecretTests(unittest.TestCase):
    def test_catalog_signature_rejects_modified_playbook(self):
        repository = Path(__file__).resolve().parents[2]
        source = repository / "automation"
        with tempfile.TemporaryDirectory() as temporary:
            copied = Path(temporary) / "automation"
            shutil.copytree(source, copied)
            status = verify_catalog(copied / "catalog/actions.yml", copied,
                                    copied / "trust/catalog-signing-public.pem", copied / "catalog/signature.json")
            self.assertTrue(status.valid, status.error)
            playbook = copied / "playbooks/disk_usage.yml"
            playbook.write_text(playbook.read_text(encoding="utf-8") + "\n# modification non signée\n", encoding="utf-8")
            status = verify_catalog(copied / "catalog/actions.yml", copied,
                                    copied / "trust/catalog-signing-public.pem", copied / "catalog/signature.json")
            self.assertFalse(status.valid)

    def test_sensitive_values_are_removed_and_output_is_bounded(self):
        secret = "ThisMustNeverAppear"
        output = _sanitize(f"password={secret}\n\x1b[31mtoken={secret}\x1b[0m", {"password": secret})
        self.assertNotIn(secret, output)
        self.assertNotIn("\x1b", output)
        self.assertIn("[SECRET MASQUÉ]", output)


if __name__ == "__main__":
    unittest.main()
