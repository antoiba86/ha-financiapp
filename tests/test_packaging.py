from pathlib import Path

from app.version import build_id

APP = Path(__file__).resolve().parent.parent / "home_finance"


def test_packaging_rules():
    config = (APP / "config.yaml").read_text()
    for line in (
        "init: false",
        "ingress: true",
        "ingress_port: 8099",
        "panel_admin: true",
        "backup: cold",
    ):
        assert line in config.splitlines()
    assert "ports:" not in config and "host_network" not in config
    assert not (APP / "build.yaml").exists()


def test_changelog_has_the_current_version():
    version = next(
        line.split('"')[1]
        for line in (APP / "config.yaml").read_text().splitlines()
        if line.startswith("version:")
    )
    assert f"## {version}\n" in (APP / "CHANGELOG.md").read_text()


def test_dev_mode_is_not_in_the_image():
    copied = [
        line for line in (APP / "Dockerfile").read_text().splitlines() if line.startswith("COPY")
    ]
    assert copied == [
        "COPY requirements.txt /tmp/requirements.txt",
        "COPY app /opt/home_finance/app",
        "COPY run.sh /run.sh",
    ]
    assert "allowed_ip=None)" not in (APP / "app" / "main.py").read_text()


def test_build_id_changes_with_the_code(tmp_path):
    (tmp_path / "a.py").write_text("1")
    first = build_id(tmp_path)
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "a.pyc").write_text("x")
    assert build_id(tmp_path) == first
    (tmp_path / "a.py").write_text("2")
    assert build_id(tmp_path) != first
