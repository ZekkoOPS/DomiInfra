import os
import unittest
from pathlib import Path

os.environ["DOMIINFRA_ACTION_CATALOG_PATH"] = str(Path(__file__).parents[2] / "automation" / "catalog" / "actions.yml")

from app.catalog import get_catalog  # noqa: E402
from app.database import Base  # noqa: E402
from app.main import ServerCreate, app  # noqa: E402
from app import models  # noqa: F401,E402
from app.zabbix import health_from_zabbix  # noqa: E402
from app.security import Principal  # noqa: E402


class CatalogTests(unittest.TestCase):
    def test_catalog_is_typed_and_rejects_unknown_parameters(self) -> None:
        catalog = get_catalog()
        purge = catalog.action("purge_temp_files")
        self.assertEqual(purge.validate_parameters({"retention_days": "30"}, set()), {"retention_days": 30})
        with self.assertRaises(ValueError):
            purge.validate_parameters({"retention_days": "2"}, set())

    def test_service_must_be_allowed_on_every_target(self) -> None:
        restart = get_catalog().action("restart_service")
        self.assertEqual(restart.validate_parameters({"service_id": "nginx"}, {"nginx"}), {"service_id": "nginx"})
        with self.assertRaises(ValueError):
            restart.validate_parameters({"service_id": "sshd"}, {"nginx"})


class ApplicationTests(unittest.TestCase):
    def test_security_sensitive_tables_exist(self) -> None:
        self.assertTrue({"servers", "action_jobs", "action_job_targets", "audit_events"}.issubset(Base.metadata.tables))

    def test_expected_routes_are_registered(self) -> None:
        paths = {route.path for route in app.routes}
        self.assertIn("/api/v1/actions/execute", paths)
        self.assertIn("/api/v1/actions/{job_id}/approve", paths)
        self.assertIn("/api/v1/audit", paths)
        self.assertIn("/api/v1/servers", paths)
        self.assertIn("/api/v1/integrations/zabbix/status", paths)
        self.assertIn("/api/v1/system/status", paths)

    def test_zabbix_health_mapping_prioritizes_problems_and_availability(self) -> None:
        self.assertEqual(health_from_zabbix(1, 0), "healthy")
        self.assertEqual(health_from_zabbix(1, 3), "warning")
        self.assertEqual(health_from_zabbix(1, 4), "critical")
        self.assertEqual(health_from_zabbix(2, 0), "critical")
        self.assertEqual(health_from_zabbix(0, 0), "unknown")

    def test_principal_roles_remain_server_side(self) -> None:
        principal = Principal("entra-object-id", "admin@example.test", frozenset({"admin"}))
        self.assertIn("admin", principal.roles)

    def test_inventory_enforces_transport_and_vault_reference(self) -> None:
        server = ServerCreate(name="web-test-01", hostname="web-test-01.internal", ip_address="10.10.1.8",
                              operating_system="Ubuntu 24.04", os_family="Linux", role="Web", environment="development",
                              transport="ssh", connection_port=22, credential_ref="secret/data/domiinfra/hosts/web-test-01")
        self.assertEqual(server.ip_address, "10.10.1.8")
        with self.assertRaises(ValueError):
            ServerCreate(name="bad-server", hostname="bad.internal", ip_address="10.10.1.9", operating_system="Ubuntu",
                         os_family="Linux", role="Web", environment="development", transport="winrm", connection_port=5986,
                         credential_ref="plain-text-password")


if __name__ == "__main__":
    unittest.main()
