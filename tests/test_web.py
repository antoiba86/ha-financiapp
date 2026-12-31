import io
import re

import pytest

from app.main import MAX_UPLOAD_BYTES, create_app
from conftest import INGRESS_PATH, new_app
from extracts import bbva_xlsx, trade_republic_csv

PAGES = [
    "/",
    "/transactions",
    "/import",
    "/more",
    "/accounts",
    "/diagnostics",
    "/missing",
    "/categories",
    "/rules",
    "/transfers",
    "/settings",
    "/budgets",
    "/transactions/edit",
    "/recurring",
    "/tickets",
]


def add_account(client, name="Cuenta inventada", bank="Banco Inventado"):
    return client.post("/accounts", data={"name": name, "bank": bank})


@pytest.mark.parametrize("page", PAGES)
def test_every_url_keeps_the_ingress_prefix(client, page):
    add_account(client)
    html = client.get(page).get_data(as_text=True)
    urls = re.findall(r'(?:href|src|action)="([^"]*)"', html)
    assert len(urls) > 5
    assert [url for url in urls if not url.startswith(INGRESS_PATH + "/")] == []


@pytest.mark.parametrize("page", PAGES)
def test_urls_work_without_a_prefix(tmp_path, page):
    html = new_app(tmp_path, allowed_ip=None).test_client().get(page).get_data(as_text=True)
    assert 'href="/accounts"' in html or 'href="/more"' in html
    assert "hassio_ingress" not in html


def test_redirects_keep_the_ingress_prefix(client):
    response = add_account(client)
    assert response.status_code == 303
    assert response.headers["Location"] == INGRESS_PATH + "/accounts"


def test_trailing_slash_does_not_redirect(client):
    assert client.get("/accounts/").status_code == 200


@pytest.mark.parametrize(
    "bad", ["//evil.example", "https://evil.example", '/a"onload=x', "/a/../b"]
)
def test_invalid_ingress_paths_are_ignored(client, bad):
    html = client.get("/", headers={"X-Ingress-Path": bad}).get_data(as_text=True)
    assert 'href="/more"' in html
    assert "evil" not in html and "onload" not in html


@pytest.mark.parametrize("address", ["127.0.0.1", "172.30.32.1", "172.30.33.5", "192.0.2.10"])
def test_rejects_other_addresses(client, address):
    for page in ("/", "/static/app.css"):
        response = client.get(
            page,
            environ_overrides={"REMOTE_ADDR": address},
            headers={"X-Forwarded-For": "172.30.32.2"},
        )
        assert response.status_code == 403


def test_rejects_forms_from_other_sites(client):
    response = client.post(
        "/accounts", data={"name": "A", "bank": "B"}, headers={"Sec-Fetch-Site": "cross-site"}
    )
    assert response.status_code == 403


def test_accounts_survive_a_restart(client, tmp_path):
    add_account(client, "Común")
    restarted = create_app(tmp_path, allowed_ip=None).test_client()
    assert "Común" in restarted.get("/accounts").get_data(as_text=True)


def test_account_validation(client):
    assert add_account(client, "Ahorro").status_code == 303
    duplicate = add_account(client, "ahorro")
    assert duplicate.status_code == 422
    assert "Ya tienes una cuenta" in duplicate.get_data(as_text=True)
    assert add_account(client, "  ").status_code == 422
    assert add_account(client, "x" * 61).status_code == 422


def test_account_names_are_escaped(client):
    add_account(client, "<script>x</script>")
    assert "<script>" not in client.get("/accounts").get_data(as_text=True)


def test_delete_account(client):
    add_account(client)
    assert client.post("/accounts/1/delete").status_code == 303
    assert "Cuenta inventada" not in client.get("/accounts").get_data(as_text=True)
    assert client.post("/accounts/1/delete").status_code == 404


def test_upload_and_download(client):
    page = client.post("/diagnostics/upload", data={"file": (io.BytesIO(b"12345"), "año.csv")})
    assert "Recibido: año.csv (5 bytes)" in page.get_data(as_text=True)
    download = client.get("/diagnostics/download")
    assert "attachment" in download.headers["Content-Disposition"]


def test_too_large_upload(client):
    big = io.BytesIO(b"0" * (MAX_UPLOAD_BYTES + 1))
    response = client.post("/diagnostics/upload", data={"file": (big, "big.csv")})
    assert response.status_code == 413
    assert "demasiado grande" in response.get_data(as_text=True)


def test_nothing_is_loaded_from_outside(client):
    policy = client.get("/").headers["Content-Security-Policy"]
    assert "default-src 'self'" in policy and "http" not in policy


def test_diagnostics_describes_an_extract_without_its_contents(client):
    def upload(data, name):
        page = client.post("/diagnostics/upload", data={"file": (io.BytesIO(data), name)})
        return page.get_data(as_text=True)

    page = upload(bbva_xlsx(), "bbva.xlsx")
    assert "<dt>Movimientos</dt><dd>3</dd>" in page
    assert "del 01/02/2031 al 04/02/2031" in page
    assert "Cafe" not in page and "2,50" not in page
    assert "Fila 5: Falta la fecha." in upload(trade_republic_csv(), "tr.csv")
    assert "Los PDF no se pueden importar" in upload(b"%PDF-1.7", "a.pdf")
