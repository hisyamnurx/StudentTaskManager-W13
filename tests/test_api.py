"""end-to-end http api, serverless auth, and in-memory restart tests."""

import http.cookiejar
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import date

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
PYTHON_EXE = sys.executable
BASE_URL = "http://127.0.0.1:5055"
CONFIG_KEYS = (
    "SECRET_KEY", "VERCEL", "VERCEL_ENV", "FLASK_ENV", "FLASK_DEBUG",
    "ALLOWED_ORIGINS", "STM_DEMO_ENABLED", "STM_DEMO_EMAIL", "STM_DEMO_NIM",
    "STM_DEMO_PASSWORD",
)


class HttpClient:
    """simple urllib wrapper preserving cookies across requests."""

    def __init__(self, base_url: str):
        self.base_url = base_url
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar),
            _NoRedirectHandler(),
        )

    def request(self, method: str, path: str, body=None, headers=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req_headers = {"Content-Type": "application/json", **(headers or {})}
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers=req_headers,
            method=method,
        )
        try:
            with self.opener.open(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return resp.status, _parse_json(raw), dict(resp.headers), raw
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            return err.code, _parse_json(raw), dict(err.headers), raw


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """prevent automatic redirects so 302 protection checks can be asserted."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _parse_json(raw: str):
    """parse json text safely or return raw string."""
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def isolated_env(overrides: dict | None = None) -> dict:
    env = {key: value for key, value in os.environ.items() if key not in CONFIG_KEYS}
    env.update(overrides or {})
    return env


def synthetic_account() -> dict:
    password = secrets.token_urlsafe(24)
    return {
        "full_name": "Test User",
        "email": f"fixture-{secrets.token_hex(8)}@example.invalid",
        "nim": f"{secrets.randbelow(10**9):09d}",
        "password": password,
        "confirm_password": password,
    }


def demo_env() -> dict:
    account = synthetic_account()
    return {
        "STM_DEMO_ENABLED": "true",
        "STM_DEMO_EMAIL": account["email"],
        "STM_DEMO_NIM": account["nim"],
        "STM_DEMO_PASSWORD": account["password"],
    }


def login(client, identifier, password):
    return client.request("POST", "/api/auth/login", {
        "identifier": identifier, "password": password,
    })


def start_server(port: int, extra_env: dict | None = None) -> subprocess.Popen:
    """launch flask server on a dedicated test port and wait until ready."""
    code = (
        "import sys; sys.path.insert(0, r'" + PROJECT_ROOT + "'); "
        "from app import app; "
        f"app.run(host='127.0.0.1', port={port}, debug=False)"
    )
    proc = subprocess.Popen(
        [PYTHON_EXE, "-c", code],
        cwd=PROJECT_ROOT,
        env=isolated_env(extra_env),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 10
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("Flask test process exited before serving health.")
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1)
            return proc
        except Exception:
            time.sleep(0.2)
    proc.terminate()
    proc.wait(timeout=5)
    raise RuntimeError("Flask test server failed to start in time.")


@contextmanager
def running_server(port, overrides=None):
    server = start_server(port, overrides)
    try:
        yield HttpClient(f"http://127.0.0.1:{port}")
    finally:
        server.terminate()
        server.wait(timeout=5)


def startup_check(overrides, expected_error=None, code="from app import app"):
    result = subprocess.run(
        [PYTHON_EXE, "-c", code],
        cwd=PROJECT_ROOT,
        env=isolated_env(overrides),
        capture_output=True,
        text=True,
        timeout=10,
    )
    if expected_error is None:
        assert result.returncode == 0, "Configured app failed startup or fixture checks."
    else:
        assert result.returncode != 0, "Unexpectedly accepted an invalid startup configuration."
        assert expected_error in result.stderr, "Expected configuration failure was not reported."

    # Check for leakage without including the subprocess output in any assertion.
    for key in ("SECRET_KEY", "STM_DEMO_EMAIL", "STM_DEMO_NIM", "STM_DEMO_PASSWORD"):
        value = overrides.get(key, "")
        if value.strip() and len(value) >= 6:
            assert value not in result.stderr + result.stdout, "Startup output exposed a configured value."
    return result


def run_production_secret_guard_check():
    secret = secrets.token_urlsafe(32)
    for marker in ({"VERCEL": "1"}, {"VERCEL_ENV": "preview"}, {"FLASK_ENV": "production"}):
        startup_check(marker, "SECRET_KEY")
        startup_check({**marker, "SECRET_KEY": "  "}, "SECRET_KEY")
        startup_check({**marker, "SECRET_KEY": secret})

    demo = demo_env()
    with running_server(5056, {"VERCEL": "1", "SECRET_KEY": secret,
                               **demo, "STM_DEMO_ENABLED": ""}) as client:
        status, health, _, _ = client.request("GET", "/api/health")
        assert status == 200 and health == {"status": "ok", "storage": "in-memory"}
        assert login(client, demo["STM_DEMO_EMAIL"], demo["STM_DEMO_PASSWORD"])[0] == 401
        account = synthetic_account()
        assert client.request("POST", "/api/auth/register", account)[0] == 201
        status, body, headers, _ = login(client, account["email"], account["password"])
        assert status == 200 and body.get("token")
        assert "Secure" in headers["Set-Cookie"] and "HttpOnly" in headers["Set-Cookie"]
        assert "SameSite=Lax" in headers["Set-Cookie"]


def run_cors_checks():
    for origin in (
        "*", "null", "ftp://example.invalid", "https://user@example.invalid",
        "https://example.invalid/path", "https://example.invalid?",
        "https://example.invalid#fragment", "https://example.invalid:0",
        "https://example.invalid:65536", "https://example.invalid:",
        "http://bad host.invalid", "https://example.invalid..", "http://[::1]extra",
    ):
        startup_check({"ALLOWED_ORIGINS": origin}, "ALLOWED_ORIGINS")
    with running_server(5056, {
        "ALLOWED_ORIGINS": " HTTPS://EXAMPLE.INVALID:443/, http://127.0.0.1:5057, http://[::1]:80/ "
    }) as client:
        for allowed in ("https://example.invalid", "http://127.0.0.1:5057", "http://[::1]"):
            status, _, headers, _ = client.request("OPTIONS", "/api/health", headers={
                "Origin": allowed,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization",
            })
            assert status == 204
            assert headers.get("Access-Control-Allow-Origin") == allowed
            assert headers.get("Access-Control-Allow-Credentials") == "true"
            assert "Authorization" in headers.get("Access-Control-Allow-Headers", "")
            assert "Origin" in headers.get("Vary", "")
            assert client.request("GET", "/api/health", headers={"Origin": allowed})[2].get(
                "Access-Control-Allow-Origin"
            ) == allowed
        status, _, headers, _ = client.request("OPTIONS", "/api/health", headers={
            "Origin": "https://unlisted.invalid",
        })
        assert status == 204 and "Access-Control-Allow-Origin" not in headers
        assert "Access-Control-Allow-Credentials" not in headers
        assert "Origin" in headers.get("Vary", "")


def run_demo_configuration_checks(demo):
    startup_check({"STM_DEMO_ENABLED": "yes"}, "STM_DEMO_ENABLED")
    for key in ("STM_DEMO_EMAIL", "STM_DEMO_NIM", "STM_DEMO_PASSWORD"):
        startup_check({**demo, key: ""}, key)
    for key, bad in (
        ("STM_DEMO_EMAIL", "invalid"), ("STM_DEMO_NIM", "bad"), ("STM_DEMO_PASSWORD", "      "),
        ("STM_DEMO_PASSWORD", "short"),
    ):
        startup_check({**demo, key: bad}, key)
    startup_check({**demo, "STM_DEMO_ENABLED": "false"}, code=(
        "from backend.data import create_initial_data; assert create_initial_data()['accounts'] == []"
    ))
    startup_check({**demo, "STM_DEMO_ENABLED": " TRUE "}, code=(
        "import os; from backend.data import create_initial_data; "
        "from werkzeug.security import check_password_hash; "
        "accounts = create_initial_data()['accounts']; assert len(accounts) == 1; "
        "account = accounts[0]; password = os.environ['STM_DEMO_PASSWORD']; "
        "assert account['is_demo'] and 'password' not in account; "
        "assert account['password_hash'] != password; "
        "assert check_password_hash(account['password_hash'], password); "
        "assert 'telkomuniversity.ac.id' not in account['email']"
    ))


def run_cold_start_token_check(demo):
    """Check regular and demo sessions across independent, locally signed workers."""
    secret = {"SECRET_KEY": secrets.token_urlsafe(32)}
    regular = synthetic_account()
    with running_server(5056, {**secret, **demo}) as client:
        assert client.request("POST", "/api/auth/register", regular)[0] == 201
        status, body, _, _ = login(client, regular["email"], regular["password"])
        assert status == 200 and body.get("token")
        regular_header = {"Authorization": f"Bearer {body['token']}"}
        status, body, _, _ = login(client, demo["STM_DEMO_EMAIL"].upper(), demo["STM_DEMO_PASSWORD"])
        assert status == 200 and body.get("token")
        assert set(body) == {"message", "token", "user"}
        assert set(body["user"]) == {"account_id", "full_name", "nim", "email"}
        demo_header = {"Authorization": f"Bearer {body['token']}"}
        demo_id = body["user"]["account_id"]

    with running_server(5056, {**secret, **demo}) as client:
        for token_header, email in ((regular_header, regular["email"]),
                                    (demo_header, demo["STM_DEMO_EMAIL"])):
            status, body, _, _ = client.request("GET", "/api/auth/me", headers=token_header)
            assert status == 200 and body["user"]["email"] == email
            status, body, _, _ = client.request("GET", "/api/dashboard", headers=token_header)
            assert status == 200 and body["stats"]["total_tasks"] == 8

    for changed in ({}, {**demo, "STM_DEMO_EMAIL": synthetic_account()["email"]},
                    {**demo, "STM_DEMO_NIM": "0" + demo["STM_DEMO_NIM"]}):
        with running_server(5056, {**secret, **changed}) as client:
            assert client.request("GET", "/api/auth/me", headers=demo_header)[0] == 401
            assert client.request("GET", "/dashboard.html", headers=demo_header)[0] == 302
            status, body, _, _ = client.request("GET", "/api/auth/me", headers=regular_header)
            assert status == 200 and body["user"]["email"] == regular["email"]
            if not changed:
                substitute = {**synthetic_account(), "email": demo["STM_DEMO_EMAIL"],
                              "nim": demo["STM_DEMO_NIM"]}
                status, body, _, _ = client.request("POST", "/api/auth/register", substitute)
                assert status == 201 and body["user"]["id"] == demo_id
                assert client.request("GET", "/api/auth/me", headers=demo_header)[0] == 401
                status, body, _, _ = login(client, substitute["nim"], substitute["password"])
                assert status == 200 and body["user"]["account_id"] == demo_id


def run_tests():
    """execute full http test suite, team profile checks, and cold-start checks."""
    demo = demo_env()
    regular = synthetic_account()
    student = synthetic_account()
    run_production_secret_guard_check()
    run_cors_checks()
    run_demo_configuration_checks(demo)
    run_cold_start_token_check(demo)

    server = start_server(5055)
    try:
        client = HttpClient(BASE_URL)

        # 0. verify healthcheck, public team page, and member photo assets without login
        status, health, _, _ = client.request("GET", "/api/health")
        assert status == 200 and health == {"status": "ok", "storage": "in-memory"}
        assert login(client, demo["STM_DEMO_EMAIL"], demo["STM_DEMO_PASSWORD"])[0] == 401
        status, _, headers, _ = client.request("OPTIONS", "/api/health", headers={
            "Origin": "http://127.0.0.1:5057",
        })
        assert status == 204 and "Access-Control-Allow-Origin" not in headers
        assert client.request("GET", "/frontend/package.json")[0] == 404
        assert client.request("GET", "/package.json")[0] == 404
        status, _, _, login_html = client.request("GET", "/login.html")
        assert status == 200
        assert "Available only when enabled." in login_html and "README.md" in login_html
        assert "Demo Account:" not in login_html

        status, _, _, team_html = client.request("GET", "/team.html")
        assert status == 200
        for expected_name in (
            "Setyo Nugroho",
            "Hisyam Nurdiatmoko",
            "Mohammad Reyhan Aretha Fatin",
            "Muhammad Faris Rachmadi",
        ):
            assert expected_name in team_html, f"missing {expected_name} on team.html"
        assert "telkomuniversity.ac.id" not in team_html.lower()

        for asset in (
            "/assets/members/setyo-nugroho.png",
            "/assets/members/hisyam-nurdiatmoko.png",
            "/assets/members/reyhan-fatin.png",
            "/assets/members/faris-rachmadi.png",
        ):
            with urllib.request.urlopen(f"{BASE_URL}{asset}", timeout=5) as resp:
                assert resp.status == 200 and len(resp.read()) > 10000

        # 1. verify unauthenticated protection on pages and apis
        status, _, headers, _ = client.request("GET", "/dashboard.html")
        assert status == 302 and "/login.html" in headers.get("Location", ""), f"expected redirect, got {status}"

        status, body, _, _ = client.request("GET", "/api/dashboard")
        assert status == 401, f"expected 401 on protected api, got {status}"

        # 2. verify registration validation, success, and duplicate protection
        status, body, _, _ = client.request("POST", "/api/auth/register", {
            **regular, "confirm_password": secrets.token_urlsafe(24),
        })
        assert status == 400 and "match" in body["error"].lower()
        assert client.request("POST", "/api/auth/register", regular)[0] == 201
        assert client.request("POST", "/api/auth/register", regular)[0] == 400

        # 3. verify invalid credentials, email and NIM login, cookie, and bearer
        assert login(client, "", "")[0] == 400
        assert login(client, regular["email"], secrets.token_urlsafe(24))[0] == 401
        status, body, _, _ = login(client, regular["email"].upper(), regular["password"])
        assert status == 200 and body["user"]["email"] == regular["email"]
        status, body, headers, _ = login(client, regular["nim"], regular["password"])
        assert status == 200 and body["user"]["email"] == regular["email"]
        assert "HttpOnly" in headers["Set-Cookie"] and "SameSite=Lax" in headers["Set-Cookie"]
        assert client.request("GET", "/api/auth/me")[0] == 200
        bearer = {"Authorization": f"Bearer {body['token']}"}
        assert HttpClient(BASE_URL).request("GET", "/api/auth/me", headers=bearer)[0] == 200

        # 4. verify dashboard stats match initial seed data
        status, dash, _, _ = client.request("GET", "/api/dashboard")
        assert status == 200
        assert dash["stats"]["total_tasks"] == 8
        assert dash["stats"]["completed"] == 2
        assert dash["stats"]["overdue"] == 1
        assert dash["stats"]["due_today"] == 1
        assert dash["stats"]["completion_rate"] == 25

        # 5. verify student crud and delete protection
        status, body, _, _ = client.request("GET", "/api/students?search=Nadia")
        assert status == 200 and len(body["students"]) == 1

        status, body, _, _ = client.request("DELETE", "/api/students/1")
        assert status == 409, f"expected 409 for student with tasks, got {status}"

        status, body, _, _ = client.request("POST", "/api/students", {
            "nim": student["nim"],
            "nama": "Sinta Dewi",
            "email": student["email"],
        })
        assert status == 201
        new_student_id = body["student"]["id"]

        status, body, _, _ = client.request("PUT", f"/api/students/{new_student_id}", {
            "nim": student["nim"],
            "nama": "Sinta Dewi Updated",
            "email": student["email"],
        })
        assert status == 200 and body["student"]["nama"] == "Sinta Dewi Updated"

        # 6. verify course crud, filtering, and delete protection
        status, body, _, _ = client.request("GET", "/api/courses?sks=2")
        assert status == 200 and len(body["courses"]) == 1

        status, body, _, _ = client.request("DELETE", "/api/courses/1")
        assert status == 409

        status, body, _, _ = client.request("POST", "/api/courses", {
            "kode": "if404",
            "nama": "Distributed Systems",
            "sks": 4,
        })
        assert status == 201 and body["course"]["kode"] == "IF404"
        new_course_id = body["course"]["id"]

        status, body, _, _ = client.request("PUT", f"/api/courses/{new_course_id}", {
            "kode": "IF404",
            "nama": "Distributed Cloud Systems",
            "sks": 4,
        })
        assert status == 200 and body["course"]["nama"] == "Distributed Cloud Systems"

        # 7. verify task crud, relation validation, and search/filter/sort
        status, body, _, _ = client.request("POST", "/api/tasks", {
            "judul": "Invalid Relation Task",
            "deskripsi": "Should fail",
            "deadline": date.today().isoformat(),
            "prioritas": "High",
            "status": "To Do",
            "student_id": 9999,
            "course_id": new_course_id,
        })
        assert status == 400

        status, body, _, _ = client.request("POST", "/api/tasks", {
            "judul": "Consensus Algorithm Summary",
            "deskripsi": "Compare Raft and Paxos.",
            "deadline": date.today().isoformat(),
            "prioritas": "High",
            "status": "In Progress",
            "student_id": new_student_id,
            "course_id": new_course_id,
        })
        assert status == 201 and body["task"]["deadline_status"] == "due_today"
        new_task_id = body["task"]["id"]

        # confirm newly linked student & course cannot be deleted while task exists
        status, _, _, _ = client.request("DELETE", f"/api/students/{new_student_id}")
        assert status == 409
        status, _, _, _ = client.request("DELETE", f"/api/courses/{new_course_id}")
        assert status == 409

        # test search, filter, and sort
        status, body, _, _ = client.request(
            "GET",
            f"/api/tasks?search=Consensus&student_id={new_student_id}&priority=High&sort=desc",
        )
        assert status == 200 and len(body["tasks"]) == 1

        # update task to completed and confirm dashboard stats update dynamically
        status, body, _, _ = client.request("PUT", f"/api/tasks/{new_task_id}", {
            "judul": "Consensus Algorithm Summary",
            "deskripsi": "Updated notes",
            "deadline": date.today().isoformat(),
            "prioritas": "Medium",
            "status": "Completed",
            "student_id": new_student_id,
            "course_id": new_course_id,
        })
        assert status == 200 and body["task"]["status"] == "Completed"

        status, dash2, _, _ = client.request("GET", "/api/dashboard")
        assert dash2["stats"]["total_tasks"] == 9
        assert dash2["stats"]["completed"] == 3
        assert dash2["stats"]["completion_rate"] == 33

        # delete task, then unlinked student and course can be deleted
        status, _, _, _ = client.request("DELETE", f"/api/tasks/{new_task_id}")
        assert status == 200
        status, _, _, _ = client.request("DELETE", f"/api/students/{new_student_id}")
        assert status == 200
        status, _, _, _ = client.request("DELETE", f"/api/courses/{new_course_id}")
        assert status == 200

        # 8. verify logout invalidates session
        status, _, _, _ = client.request("POST", "/api/auth/logout")
        assert status == 200
        status, _, _, _ = client.request("GET", "/api/dashboard")
        assert status == 401
        assert HttpClient(BASE_URL).request("GET", "/api/auth/me", headers=bearer)[0] == 401
    finally:
        server.terminate()
        server.wait(timeout=5)

    # 9. restart with demo enabled and check volatile state and both identifiers.
    with running_server(5055, demo) as client:
        assert login(client, regular["email"], regular["password"])[0] == 401
        for identifier in (demo["STM_DEMO_EMAIL"], demo["STM_DEMO_NIM"]):
            status, body, _, _ = login(client, identifier, demo["STM_DEMO_PASSWORD"])
            assert status == 200 and body["user"]["full_name"] == "Demo STM"
        status, body, _, _ = client.request("GET", "/api/dashboard")
        assert status == 200 and body["stats"]["total_tasks"] == 8

    print("PASS: API, feature regression, configuration, demo and session lifecycle.")


if __name__ == "__main__":
    run_tests()
