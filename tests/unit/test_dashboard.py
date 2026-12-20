"""Dashboard pieces that need no database (plan S13). The flows are in
tests/integration/test_dashboard.py.
"""

import asyncio
import hashlib
import re
from pathlib import Path

import pytest
import yaml
from fastapi import HTTPException
from starlette.requests import Request

from app.dashboard import auth, csrf, users
from app.dashboard.templating import HTMX, STATIC, asset, templates
from app.tools import users as users_tool

ROOT = Path(__file__).parents[2]
HTMX_SHA256 = "e209dda5c8235479f3166defc7750e1dbcd5a5c1808b7792fc2e6733768fb447"  # 2.0.4


def test_passwords_hash_with_argon2id_and_verify():
    hashed = auth.hash_password("correct horse battery")
    assert hashed.startswith("$argon2id$")
    assert auth.password_matches(hashed, "correct horse battery")
    assert not auth.password_matches(hashed, "wrong horse battery")


@pytest.mark.parametrize("stored", [None, "not-a-hash", ""])
def test_unknown_or_broken_hash_never_matches(stored):
    assert not auth.password_matches(stored, "anything at all")


def test_token_hash_is_sha256():
    assert auth.token_hash("abc") == hashlib.sha256(b"abc").digest()


def test_emails_are_compared_lowercase():
    assert auth.normalize_email("  Admin@Example.COM ") == "admin@example.com"


def test_require_rejects_unknown_roles():
    with pytest.raises(ValueError):
        auth.require("owner")


def request(method="POST", headers=None, scheme="https", host="support.local") -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    raw.append((b"host", host.encode()))
    scope = {"type": "http", "method": method, "headers": raw, "scheme": scheme,
             "server": (host, 443), "path": "/", "query_string": b""}  # fmt: skip

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    return Request(scope, receive)


@pytest.mark.parametrize(
    ("headers", "ok"),
    [
        ({}, True),  # not a browser form post
        ({"Origin": "https://support.local"}, True),
        ({"Origin": "https://evil.example"}, False),
        ({"Origin": "http://support.local"}, False),
        ({"Origin": "null"}, False),
    ],
)
def test_login_origin_check(headers, ok):
    assert csrf.same_origin(request(headers=headers)) is ok


def test_csrf_skips_safe_methods():
    asyncio.run(csrf.check(request("GET"), "token"))


def test_csrf_header_must_match():
    asyncio.run(csrf.check(request(headers={"X-CSRF-Token": "token"}), "token"))
    with pytest.raises(HTTPException) as caught:
        asyncio.run(csrf.check(request(headers={"X-CSRF-Token": "other"}), "token"))
    assert caught.value.status_code == 403


def test_csrf_missing_token_is_refused():
    with pytest.raises(HTTPException):
        asyncio.run(csrf.check(request(), "token"))


def test_templates_autoescape():
    assert templates.env.autoescape is True
    page = templates.env.from_string("{{ x }}").render(x="<script>alert(1)</script>")
    assert page == "&lt;script&gt;alert(1)&lt;/script&gt;"


def test_vendored_htmx_is_the_pinned_file():
    data = (STATIC / HTMX).read_bytes()
    assert hashlib.sha256(data).hexdigest() == HTMX_SHA256


def test_no_inline_script_or_style_in_templates():
    for page in (STATIC.parent / "templates").glob("*.html"):
        text = page.read_text()
        assert "<script>" not in text and "<style" not in text and "style=" not in text, page
        assert "| safe" not in text and "|safe" not in text, page


TEMPLATES = STATIC.parent / "templates"


def test_assets_are_versioned_by_their_content():
    url = asset("app.css")
    assert re.fullmatch(r"/static/app\.css\?v=[0-9a-f]{10}", url)
    assert url != asset("theme.js")
    digest = hashlib.sha256((STATIC / "app.css").read_bytes()).hexdigest()[:10]
    assert url.endswith(digest)  # a changed file gets a new URL, so no stale look after an upgrade


def test_the_stylesheet_keeps_hidden_things_hidden():
    # The import page carries the checked file in a hidden textarea; form styles must not show it.
    assert "[hidden] { display: none !important; }" in (STATIC / "app.css").read_text()


def test_every_asset_and_icon_a_template_names_exists():
    text = "\n".join(p.read_text() for p in TEMPLATES.glob("*.html"))
    names = set(re.findall(r"asset\('([^']+)'\)", text))
    assert {"app.css", "theme.js", "icons.svg", "favicon.svg"} <= names
    for name in names:
        assert (STATIC / name).is_file(), name
    sprite = set(re.findall(r'<symbol id="([a-z-]+)"', (STATIC / "icons.svg").read_text()))
    used = set(re.findall(r'icon\("([a-z-]+)"\)', text))  # icon("moon")
    used |= set(re.findall(r'\("/[a-z/]*", "[A-Za-z]+", "([a-z-]+)"\)', text))  # the header tabs
    used |= set(re.findall(r'empty\("[^"]*", "[^"]*", "([a-z-]+)"\)', text))  # empty states
    used |= {"alert", "check", "info"}  # chosen inside the alert macro
    assert used and used <= sprite, used - sprite


def test_caddyfile_headers_and_proxy():
    caddy = (ROOT / "deploy" / "Caddyfile").read_text()
    assert "tls internal" in caddy
    assert "reverse_proxy dashboard:8000" in caddy
    assert "reverse_proxy webhook" not in caddy
    for header in ("Strict-Transport-Security", "X-Frame-Options \"DENY\"", "nosniff",
                   "Referrer-Policy \"same-origin\"", "script-src 'self'",
                   "frame-ancestors 'none'"):  # fmt: skip
        assert header in caddy
    assert "unsafe-inline" not in caddy


def test_compose_publishes_only_caddy_and_local_webhook():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    services = compose["services"]
    published = {name for name, s in services.items() if s.get("ports")}
    assert published == {"caddy", "webhook"}
    # The browser bridge on this computer only (design §33): never another interface.
    assert services["webhook"]["ports"] == ["127.0.0.1:8001:8001"]
    # The LAN address and loopback (design §3.2). With LAN_IP unset both are loopback, which
    # Compose merges into one binding, so an empty value never means every interface.
    assert services["caddy"]["ports"] == ["${LAN_IP:-127.0.0.1}:443:443", "127.0.0.1:443:443"]
    assert "backend" in services["dashboard"]["networks"]
    assert "app.dashboard.main:app" in services["dashboard"]["command"]
    assert compose["networks"]["backend"] == {"internal": True}


class _ComposeLoader(yaml.SafeLoader):
    """Reads Compose's merge tags: !reset and !override keep their plain value."""


for _tag in ("!reset", "!override"):
    _ComposeLoader.add_constructor(
        _tag,
        lambda loader, node: (
            loader.construct_sequence(node)
            if isinstance(node, yaml.SequenceNode)
            else loader.construct_scalar(node)
        ),
    )


def test_oracle_compose_publishes_nothing():
    """Design §30: on the Oracle server Caddy has no port; the tunnel reaches it on edge."""
    text = (ROOT / "docker-compose.oracle.yml").read_text()
    oracle = yaml.load(text, _ComposeLoader)  # noqa: S506 (a SafeLoader subclass)
    caddy = oracle["services"]["caddy"]
    assert set(oracle["services"]) == {"caddy"}
    assert caddy["ports"] == []
    assert caddy["networks"] == ["backend", "edge"]
    assert "./deploy/Caddyfile.oracle:/etc/caddy/Caddyfile:ro" in caddy["volumes"]
    assert "ports: !reset []" in text  # a plain list would add to the base ports, not replace


def test_oracle_caddyfile_trusts_cloudflare_only_for_scheme_and_ip():
    caddy = (ROOT / "deploy" / "Caddyfile.oracle").read_text()
    base = (ROOT / "deploy" / "Caddyfile").read_text()
    assert "auto_https off" in caddy and "tls internal" not in caddy
    assert "reverse_proxy dashboard:8000" in caddy
    assert "reverse_proxy webhook" not in caddy
    assert "header_up X-Forwarded-Proto https" in caddy  # else the login's Origin check fails
    assert "header_up X-Forwarded-For {http.request.header.Cf-Connecting-Ip}" in caddy
    # The same security headers and upload limit as the office Caddyfile.
    assert base[base.index("\theader {") :] in caddy
    assert "max_size 80MB" in caddy and "respond /healthz 404" in caddy


@pytest.mark.parametrize(
    ("email", "name", "role", "password", "message"),
    [
        ("nobody", "A", "rep", "long enough pass", "valid email"),
        ("a@b", "A", "rep", "long enough pass", "valid email"),
        ("a@b.test", " ", "rep", "long enough pass", "name"),
        ("a@b.test", "x" * 101, "rep", "long enough pass", "name"),
        ("a@b.test", "A", "owner", "long enough pass", "role"),
        ("a@b.test", "A", "rep", "short", "12 characters"),
        ("a@b.test", "A", "rep", "x" * 1025, "at most 1024"),
    ],
)
def test_create_user_validates_before_touching_the_database(email, name, role, password, message):
    with pytest.raises(users.AccountError, match=message):
        users.create_user(None, email, name, role, password, None)


def test_create_admin_tool(monkeypatch, capsys):
    monkeypatch.setattr(users_tool, "create_admin", lambda email, name: 42)
    assert users_tool.main(["create-admin", "--email", "a@b.test", "--name", "A"]) == 0
    assert "Created administrator 42." in capsys.readouterr().out


def test_create_admin_tool_reports_errors(monkeypatch, capsys):
    def refuse(email, name):
        raise users.AccountError("That email already has an account.")

    monkeypatch.setattr(users_tool, "create_admin", refuse)
    assert users_tool.main(["create-admin", "--email", "a@b.test", "--name", "A"]) == 1
    assert "Not created: That email already has an account." in capsys.readouterr().err


def test_create_admin_needs_the_same_password_twice(monkeypatch):
    answers = iter(["first password!!", "second password!"])
    monkeypatch.setattr(users_tool.getpass, "getpass", lambda prompt: next(answers))
    with pytest.raises(users.AccountError, match="do not match"):
        users_tool.create_admin("a@b.test", "A")


def test_create_admin_asks_for_missing_email_and_name(monkeypatch):
    asked = iter(["asked@b.test", "Asked Name"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(asked))
    monkeypatch.setattr(users_tool.getpass, "getpass", lambda prompt: "same password here")
    created = []
    monkeypatch.setattr(
        users_tool, "create_user",
        lambda session, email, name, role, password, actor_id: created.append((email, name, role))
        or type("U", (), {"id": 7})(),
    )  # fmt: skip
    monkeypatch.setattr(users_tool, "transaction", _no_transaction)
    assert users_tool.create_admin("", "") == 7
    assert created == [("asked@b.test", "Asked Name", "admin")]


class _no_transaction:
    def __enter__(self):
        return None

    def __exit__(self, *exc):
        return False


def test_the_dummy_hash_is_made_once_on_first_use():
    auth._dummy_hash.cache_clear()
    first = auth._dummy_hash()
    assert first.startswith("$argon2id$") and auth._dummy_hash() is first
