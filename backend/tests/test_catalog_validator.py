from pathlib import Path

import yaml

from app.catalog_validator import validate_catalog


def test_repository_catalog_is_valid() -> None:
    root = Path(__file__).resolve().parents[2] / "automation"
    catalog_path = root / "catalog" / "actions.yml"
    report = validate_catalog(catalog_path, root)
    assert report.errors == []
    action_count = len(yaml.safe_load(catalog_path.read_text(encoding="utf-8"))["actions"])
    assert len(report.fingerprints) == action_count + 1  # catalogue + un playbook par action


def test_rejects_missing_playbook(tmp_path: Path) -> None:
    catalog_dir = tmp_path / "catalog"
    catalog_dir.mkdir()
    (catalog_dir / "actions.yml").write_text(
        """version: 1
actions:
  - id: missing_action
    name: Missing
    description: Missing playbook
    runner: ansible
    playbook: playbooks/missing.yml
    permissions: [admin]
    timeout_seconds: 30
    max_parallel_targets: 1
    approval: {production: true}
    parameters: {}
""",
        encoding="utf-8",
    )
    report = validate_catalog(catalog_dir / "actions.yml", tmp_path)
    assert not report.valid
    assert any("playbook introuvable" in error for error in report.errors)
