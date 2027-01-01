import hashlib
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


def test_the_intake_is_off_by_default():
    config = (APP / "config.yaml").read_text()
    # The question mark lets the option stay empty, and "options" would give it a value.
    assert 'schema:\n  intake_token: "password?"\n' in config
    assert "\noptions:" not in config
    for language in ("en", "es"):
        text = (APP / "translations" / f"{language}.yaml").read_text()
        assert text.startswith("configuration:\n  intake_token:\n    name: ")


def test_the_sensors_are_off_by_default():
    lines = (APP / "config.yaml").read_text().splitlines()
    assert '  sensors: "bool?"' in lines
    # "want" lets the app start without a broker.
    assert lines[lines.index("services:") + 1] == "  - mqtt:want"


def test_home_assistant_calls_the_address_of_the_app():
    command = (APP.parent / "packages" / "finance.yaml").read_text()
    slug = "slug: home_finance" in (APP / "config.yaml").read_text()
    repository = "https://github.com/antoiba86/ha-financiapp"
    host = hashlib.sha1(repository.encode()).hexdigest()[:8]  # noqa: S324 (as Home Assistant does)
    assert slug
    for name in ("extract", "ticket"):
        assert f"http://{host}-home-finance:8099/api/intake/{name}" in command
        assert f"rest_command.finance_intake_{name}" in (APP / "DOCS.md").read_text()
        assert f"\n  finance_intake_{name}:\n" in command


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
