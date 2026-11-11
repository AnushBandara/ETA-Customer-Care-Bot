"""Dashboard foundation against the test database (plan S13.6, T12, requirements §9).

Requests go through the real app with TestClient over https://testserver, so the Secure
cookie is sent back as a browser would.
"""

import re
import threading

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.dashboard import auth, users
from app.dashboard.main import app
from app.dashboard.templating import asset
from app.dashboard.users import create_user
from app.db.session import transaction
from app.tools import users as users_tool
from tests.support.flow import sql

PASSWORD = "a long test password"
BASE = "https://testserver"


@pytest.fixture(autouse=True)
def clean():
    start = sql("SELECT now()").scalar()
    last_audit = sql("SELECT coalesce(max(id), 0) FROM audit_log").scalar()
    yield
    sql("DELETE FROM audit_log WHERE id > :i", i=last_audit)
    sql(
        "DELETE FROM sessions WHERE user_id IN "
        "(SELECT id FROM users WHERE email LIKE '%@dash.test')"
    )
    sql("DELETE FROM users WHERE email LIKE '%@dash.test'")
    sql("DELETE FROM login_attempts WHERE at >= :s", s=start)


def make_user(email="admin@dash.test", role="admin", name="Ada Admin") -> int:
    with transaction() as session:
        return create_user(session, email, name, role, PASSWORD, None).id


def client() -> TestClient:
    return TestClient(app, base_url=BASE, follow_redirects=False)


def signed_in(email="admin@dash.test", role="admin", name="Ada Admin") -> TestClient:
    make_user(email, role, name)
    c = client()
    response = c.post("/login", data={"email": email, "password": PASSWORD})
    assert response.status_code == 303, response.text
    return c


def csrf_of(c: TestClient) -> str:
    page = c.get("/").text
    return re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)


# --- Every route needs a session ------------------------------------------------------------


def all_routes(routes):
    """Every API route, including those of included routers (FastAPI wraps them)."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "original_router"):
            yield from all_routes(route.original_router.routes)


OPEN = {"/login", "/healthz"}  # /healthz: Caddy answers 404 for it on the LAN


def app_routes():
    for route in all_routes(app.routes):
        if route.path not in OPEN:
            for method in sorted(route.methods):
                yield method, re.sub(r"\{[^}]+\}", "1", route.path)


def test_the_route_list_covers_every_screen():
    paths = {path for _, path in app_routes()}
    assert len(paths) > 30
    assert {"/", "/queue", "/reviews", "/messages", "/spend", "/settings", "/users"} <= paths


@pytest.mark.parametrize(("method", "path"), list(app_routes()))
def test_every_route_except_login_and_health_needs_a_session(method, path):
    response = client().request(method, path)
    assert (response.status_code, response.headers["location"]) == (303, "/login")


def test_htmx_requests_are_sent_to_login_as_a_whole_page():
    response = client().get("/", headers={"HX-Request": "true"})
    assert (response.status_code, response.headers["hx-redirect"]) == (200, "/login")


def test_no_api_docs():
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client().get(path).status_code == 404


def test_static_files_need_no_session():
    assert client().get("/static/app.css").status_code == 200


# --- Login ---------------------------------------------------------------------------------


def test_login_sets_a_strict_secure_cookie_and_stores_only_its_hash():
    make_user()
    response = client().post("/login", data={"email": " ADMIN@dash.test ", "password": PASSWORD})
    assert (response.status_code, response.headers["location"]) == (303, "/")
    cookie = response.headers["set-cookie"]
    for flag in ("eta_session=", "HttpOnly", "Secure", "SameSite=strict", "Path=/",
                 "Max-Age=604800"):  # fmt: skip
        assert flag in cookie
    token = cookie.split("eta_session=")[1].split(";")[0]
    stored = sql("SELECT token_hash FROM sessions s JOIN users u ON u.id = s.user_id "
                 "WHERE u.email = 'admin@dash.test'").scalar()  # fmt: skip
    assert bytes(stored) == auth.token_hash(token)
    assert sql("SELECT last_login_at FROM users WHERE email = 'admin@dash.test'").scalar()


@pytest.mark.parametrize(
    ("email", "password"),
    [("admin@dash.test", "wrong password here"), ("nobody@dash.test", PASSWORD)],
)
def test_wrong_email_or_password_gives_the_same_answer(email, password):
    make_user()
    response = client().post("/login", data={"email": email, "password": password})
    assert response.status_code == 400
    assert "Wrong email or password." in response.text
    assert "set-cookie" not in response.headers


def test_deactivated_users_cannot_sign_in():
    user = make_user()
    sql("UPDATE users SET active = false WHERE id = :i", i=user)
    response = client().post("/login", data={"email": "admin@dash.test", "password": PASSWORD})
    assert response.status_code == 400


def login_status(c, email="admin@dash.test", password=PASSWORD) -> int:
    return c.post("/login", data={"email": email, "password": password}).status_code


def test_login_rate_limit_per_email():
    make_user()
    c = client()
    for _ in range(auth.MAX_EMAIL_FAILURES):
        assert login_status(c, password="wrong!") == 400
    response = c.post("/login", data={"email": "admin@dash.test", "password": PASSWORD})
    assert response.status_code == 429  # even the right password waits
    assert "Wait 15 minutes" in response.text
    make_user("rep@dash.test", "rep", "Ravi Rep")
    assert login_status(c, "rep@dash.test") == 303  # other emails are not affected


def test_login_rate_limit_per_ip():
    make_user()
    c = client()
    for i in range(auth.MAX_IP_FAILURES):
        login_status(c, f"guess{i}@dash.test", "wrong!")
    assert login_status(c) == 429


def test_failures_older_than_the_window_do_not_count():
    make_user()
    c = client()
    for _ in range(auth.MAX_EMAIL_FAILURES):
        login_status(c, password="wrong!")
    sql(
        "UPDATE login_attempts SET at = now() - interval '16 minutes' "
        "WHERE key = 'email:admin@dash.test'"
    )
    assert login_status(c) == 303


def test_cross_site_login_is_refused():
    make_user()
    response = client().post(
        "/login",
        data={"email": "admin@dash.test", "password": PASSWORD},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403


def test_login_page_renders():
    response = client().get("/login")
    assert response.status_code == 200 and 'action="/login"' in response.text


# --- Sessions ------------------------------------------------------------------------------


def test_signed_in_home_page_and_layout():
    c = signed_in()
    page = c.get("/")
    assert page.status_code == 200
    assert "Ada Admin" in page.text and 'href="/users"' in page.text
    assert "/static/htmx-2.0.4.min.js" in page.text
    assert 'hx-headers=\'{"X-CSRF-Token": "' in page.text


def test_reps_see_no_admin_links():
    c = signed_in("rep@dash.test", "rep", "Ravi Rep")
    assert 'href="/users"' not in c.get("/").text


def test_idle_expiry_slides_forward():
    c = signed_in()
    sql("UPDATE sessions SET expires_at = now() + interval '1 minute'")
    assert c.get("/").status_code == 200
    left = sql("SELECT expires_at - now() FROM sessions").scalar()
    assert left.total_seconds() > 11 * 3600


def test_the_live_poll_does_not_extend_the_session():
    """The header asks every 20 s; that must not keep an abandoned tab signed in."""
    c = signed_in()
    sql("UPDATE sessions SET expires_at = now() + interval '1 hour'")
    before = sql("SELECT expires_at FROM sessions").scalar()
    assert c.get("/live").status_code == 200
    assert sql("SELECT expires_at FROM sessions").scalar() == before
    assert c.get("/").status_code == 200  # a real page visit does
    assert sql("SELECT expires_at FROM sessions").scalar() > before
    sql("UPDATE sessions SET expires_at = now() - interval '1 second'")
    expired = c.get("/live", headers={"HX-Request": "true"})
    assert (expired.status_code, expired.headers["hx-redirect"]) == (200, "/login")


def test_header_marks_the_current_page_and_has_a_skip_link():
    c = signed_in()
    page = c.get("/queue").text
    assert page.count('aria-current="page"') == 1
    assert '<a href="/queue" aria-current="page">' in page
    assert '<a class="skip" href="#main">' in page
    assert '<a href="/" aria-current="page">' in c.get("/").text
    assert '<a href="/messages" aria-current="page">' in c.get("/messages/new").text
    assert 'aria-current="page"' not in client().get("/login").text  # no header when signed out


def test_versioned_static_files_are_kept_for_a_year_and_others_are_not():
    c = client()
    versioned = c.get(asset("app.css"))
    assert versioned.status_code == 200
    assert versioned.headers["cache-control"] == "public, max-age=31536000, immutable"
    again = c.get(asset("app.css"), headers={"If-None-Match": versioned.headers["etag"]})
    assert again.status_code == 304 and "immutable" in again.headers["cache-control"]
    assert "immutable" not in c.get("/static/app.css").headers.get("cache-control", "")
    assert c.get("/static/nothing.css").status_code == 404


def test_an_idle_session_expires():
    c = signed_in()
    sql("UPDATE sessions SET expires_at = now() - interval '1 second'")
    assert c.get("/").headers["location"] == "/login"
    assert sql("SELECT count(*) FROM sessions").scalar() == 0  # removed on sight


def test_seven_days_is_the_absolute_limit():
    c = signed_in()
    sql(
        "UPDATE sessions SET created_at = now() - interval '7 days', "
        "expires_at = now() + interval '1 hour'"
    )
    assert c.get("/").headers["location"] == "/login"


def test_expiry_never_slides_past_seven_days():
    c = signed_in()
    sql("UPDATE sessions SET created_at = now() - interval '7 days' + interval '1 hour'")
    c.get("/")
    left = sql("SELECT expires_at - now() FROM sessions").scalar()
    assert left.total_seconds() <= 3600


def test_logout_ends_the_session():
    c = signed_in()
    token = csrf_of(c)
    response = c.post("/logout", data={"csrf_token": token})
    assert (response.status_code, response.headers["location"]) == (303, "/login")
    assert 'eta_session=""' in response.headers["set-cookie"]
    assert sql("SELECT count(*) FROM sessions").scalar() == 0


def test_an_unknown_cookie_is_not_a_session():
    c = client()
    c.cookies.set(auth.COOKIE, "made-up")
    assert c.get("/").headers["location"] == "/login"


# --- CSRF and roles ------------------------------------------------------------------------


@pytest.mark.parametrize("token", [None, "wrong-token"])
def test_posts_without_the_right_csrf_token_are_refused(token):
    c = signed_in()
    data = {} if token is None else {"csrf_token": token}
    response = c.post("/logout", data=data)
    assert response.status_code == 403
    assert sql("SELECT count(*) FROM sessions").scalar() == 1


def test_htmx_header_carries_the_csrf_token():
    c = signed_in()
    response = c.post("/logout", headers={"X-CSRF-Token": csrf_of(c)})
    assert response.status_code == 303


def test_a_rep_cannot_use_admin_routes():
    c = signed_in("rep@dash.test", "rep", "Ravi Rep")
    token = csrf_of(c)
    assert c.get("/users").status_code == 403
    data = {"csrf_token": token, "email": "x@dash.test", "name": "X", "role": "admin",
            "password": PASSWORD}  # fmt: skip
    assert c.post("/users", data=data).status_code == 403
    assert sql("SELECT count(*) FROM users WHERE email = 'x@dash.test'").scalar() == 0


# --- Users page ----------------------------------------------------------------------------


def post_user(c, path="/users", **data):
    return c.post(path, data={"csrf_token": csrf_of(c), **data})


def test_admin_adds_a_user_and_it_is_audited():
    c = signed_in()
    response = post_user(c, email="New@Dash.test", name="Nadia New", role="rep", password=PASSWORD)
    assert (response.status_code, response.headers["location"]) == (303, "/users")
    row = sql("SELECT * FROM users WHERE email = 'new@dash.test'").one()
    assert (row.name, row.role, row.active) == ("Nadia New", "rep", True)
    assert row.password_hash.startswith("$argon2id$") and PASSWORD not in row.password_hash
    admin = sql("SELECT id FROM users WHERE email = 'admin@dash.test'").scalar()
    audit = sql("SELECT * FROM audit_log WHERE action = 'user_create' AND target_id = :t",
                t=str(row.id)).one()  # fmt: skip
    assert (audit.actor_id, audit.details) == (admin, {"role": "rep"})
    page = c.get("/users").text
    assert "Nadia New" in page and "new@dash.test" in page


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"email": "admin@dash.test", "name": "Dup", "role": "rep", "password": PASSWORD},
         "already has an account"),
        ({"email": "short@dash.test", "name": "S", "role": "rep", "password": "short"},
         "12 characters"),
    ],
)  # fmt: skip
def test_bad_new_users_are_refused(data, message):
    c = signed_in()
    response = post_user(c, **data)
    assert response.status_code == 400 and message in response.text


def test_names_and_emails_are_escaped():
    c = signed_in()
    make_user("evil@dash.test", "rep", '<script>alert("x")</script>')
    page = c.get("/users").text
    assert "<script>alert" not in page
    assert "&lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt;" in page


def test_change_role_deactivate_activate_and_reset_password():
    c = signed_in()
    rep = make_user("rep@dash.test", "rep", "Ravi Rep")
    rep_client = client()
    rep_client.post("/login", data={"email": "rep@dash.test", "password": PASSWORD})

    assert post_user(c, f"/users/{rep}", action="role", role="admin").status_code == 303
    assert sql("SELECT role FROM users WHERE id = :i", i=rep).scalar() == "admin"

    assert post_user(c, f"/users/{rep}", action="deactivate").status_code == 303
    assert sql("SELECT active FROM users WHERE id = :i", i=rep).scalar() is False
    assert rep_client.get("/").headers["location"] == "/login"  # signed out everywhere

    assert post_user(c, f"/users/{rep}", action="activate").status_code == 303
    rep_client.post("/login", data={"email": "rep@dash.test", "password": PASSWORD})
    assert rep_client.get("/").status_code == 200

    new_password = "another long password"
    response = post_user(c, f"/users/{rep}", action="password", password=new_password)
    assert response.status_code == 303
    assert rep_client.get("/").headers["location"] == "/login"
    assert login_status(client(), "rep@dash.test", new_password) == 303

    actions = sql("SELECT action, details FROM audit_log WHERE target_type = 'user' "
                  "AND target_id = :t ORDER BY id", t=str(rep)).all()  # fmt: skip
    assert [a.action for a in actions] == [
        "user_create", "user_role", "user_deactivate", "user_activate", "user_password",
    ]  # fmt: skip
    assert all(new_password not in str(a.details) for a in actions)


@pytest.mark.parametrize("data", [{"action": "role", "role": "rep"}, {"action": "deactivate"}])
def test_the_last_admin_stays(data):
    sql("UPDATE users SET active = false WHERE role = 'admin' AND email NOT LIKE '%@dash.test'")
    try:
        c = signed_in()
        me = sql("SELECT id FROM users WHERE email = 'admin@dash.test'").scalar()
        response = post_user(c, f"/users/{me}", **data)
        assert response.status_code == 400
        assert "at least one active administrator" in response.text
    finally:
        sql("UPDATE users SET active = true WHERE role = 'admin' AND email NOT LIKE '%@dash.test'")


def test_a_second_admin_can_be_demoted():
    c = signed_in()
    other = make_user("second@dash.test", "admin", "Second Admin")
    assert post_user(c, f"/users/{other}", action="role", role="rep").status_code == 303


@pytest.mark.parametrize(
    ("path", "data", "message"),
    [
        ("/users/999999999", {"action": "activate"}, "No such account"),
        (None, {"action": "explode"}, "Unknown action"),
        (None, {"action": "role", "role": "owner"}, "Choose a role"),
        (None, {"action": "password", "password": "short"}, "12 characters"),
    ],
)
def test_bad_changes_are_refused(path, data, message):
    c = signed_in()
    rep = make_user("rep@dash.test", "rep", "Ravi Rep")
    response = post_user(c, path or f"/users/{rep}", **data)
    assert response.status_code == 400 and message in response.text


# --- create-admin tool ---------------------------------------------------------------------


def test_create_admin_tool_creates_a_working_admin(monkeypatch, capsys):
    monkeypatch.setattr(users_tool.getpass, "getpass", lambda prompt: PASSWORD)
    code = users_tool.main(["create-admin", "--email", "First@Dash.test", "--name", "First"])
    assert code == 0 and "Created administrator" in capsys.readouterr().out
    assert sql("SELECT role FROM users WHERE email = 'first@dash.test'").scalar() == "admin"
    assert login_status(client(), "first@dash.test") == 303
    assert users_tool.main(["create-admin", "--email", "first@dash.test", "--name", "F"]) == 1


def test_an_old_hash_is_upgraded_at_sign_in():
    from argon2 import PasswordHasher

    user = make_user()
    weak = PasswordHasher(time_cost=1, memory_cost=8192).hash(PASSWORD)
    sql("UPDATE users SET password_hash = :h WHERE id = :i", h=weak, i=user)
    assert login_status(client()) == 303
    stored = sql("SELECT password_hash FROM users WHERE id = :i", i=user).scalar()
    assert stored != weak and not auth.HASHER.check_needs_rehash(stored)
    assert auth.password_matches(stored, PASSWORD)


def test_a_deactivated_admin_can_be_demoted_without_the_last_admin_check():
    c = signed_in()
    other = make_user("gone@dash.test", "admin", "Gone Admin")
    sql("UPDATE users SET active = false WHERE id = :i", i=other)
    assert post_user(c, f"/users/{other}", action="role", role="rep").status_code == 303


# --- Races ---------------------------------------------------------------------------------


def in_parallel(*actions):
    barrier = threading.Barrier(len(actions))
    results = [None] * len(actions)

    def run(i, action):
        barrier.wait()
        results[i] = action()

    threads = [threading.Thread(target=run, args=(i, a)) for i, a in enumerate(actions)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def test_parallel_guesses_still_stop_at_the_limit():
    make_user()
    statuses = in_parallel(*[lambda: login_status(client(), password="wrong!")] * 10)
    assert sorted(statuses) == [400] * auth.MAX_EMAIL_FAILURES + [429] * 5


def test_two_admins_changing_each_other_at_once_do_not_deadlock():
    actor = make_user()
    a = make_user("a@dash.test", "admin", "Admin A")
    b = make_user("b@dash.test", "admin", "Admin B")

    def change(user_id, action, **values):
        def go():
            with transaction() as session:
                users.change_user(session, user_id, action, actor, **values)
            return "ok"

        return go

    assert in_parallel(change(a, "role", role="rep"), change(b, "deactivate")) == ["ok", "ok"]


def test_a_login_during_a_password_reset_sees_the_new_password():
    user = make_user()
    reset_started, login_done = threading.Event(), threading.Event()
    result = {}

    def reset():
        with transaction() as session:
            users.change_user(session, user, "password", user, password="the new long password")
            reset_started.set()
            login_done.wait(0.5)  # the login waits for this commit

    def old_password_login():
        reset_started.wait()
        result["status"] = login_status(client())
        login_done.set()

    in_parallel(reset, old_password_login)
    assert result["status"] == 400
    assert sql("SELECT count(*) FROM sessions WHERE user_id = :i", i=user).scalar() == 0


def test_a_duplicate_added_at_the_same_moment_is_refused(monkeypatch):
    real_hash = users.hash_password

    def racing_insert(password):
        sql(
            "INSERT INTO users (email, name, role, password_hash) "
            "VALUES ('twin@dash.test', 'First Twin', 'rep', 'x')"
        )  # committed by the other request, after this one's check
        return real_hash(password)

    monkeypatch.setattr(users, "hash_password", racing_insert)
    with pytest.raises(users.AccountError, match="already has an account"):
        with transaction() as session:
            users.create_user(session, "twin@dash.test", "Second Twin", "rep", PASSWORD, None)


def test_small_expiry_moves_are_not_written():
    c = signed_in()
    sql("UPDATE sessions SET expires_at = now() + interval '12 hours' - interval '30 seconds'")
    before = sql("SELECT expires_at FROM sessions").scalar()
    assert c.get("/").status_code == 200
    assert sql("SELECT expires_at FROM sessions").scalar() == before
