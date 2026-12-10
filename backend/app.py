"""flask application factory, api registration, and static/page serving."""

import os
import re
import sys
from ipaddress import IPv4Address, IPv6Address
from urllib.parse import urlsplit

from flask import Flask, jsonify, redirect, request, send_from_directory

# ensure project root is on sys.path when invoked directly as python backend/app.py
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.auth import auth_bp, get_current_user, validate_auth_config
from backend.routes.courses import courses_bp
from backend.routes.dashboard import dashboard_bp
from backend.routes.students import students_bp
from backend.routes.tasks import tasks_bp

PUBLIC_DIR = os.path.join(PROJECT_ROOT, "public")
PROTECTED_PAGES = {"dashboard.html", "tasks.html", "courses.html", "students.html"}
AUTH_PAGES = {"login.html", "register.html"}
PUBLIC_PAGES = {"team.html"}


_ORIGIN_AUTHORITY = re.compile(r"(?:\[[0-9a-f:.]+\]|[a-z0-9.-]+)(?::[0-9]+)?", re.IGNORECASE | re.ASCII)
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.ASCII)


def _get_allowed_origins() -> set[str]:
    """Read and normalize a comma-separated list of browser origins at startup."""
    allowed = set()
    for item in os.environ.get("ALLOWED_ORIGINS", "").split(","):
        origin = item.strip()
        if not origin:
            continue

        try:
            if re.search(r"[\s\x00-\x1f\x7f?#]", origin):
                raise ValueError
            parts = urlsplit(origin)
            if (parts.scheme not in {"http", "https"} or parts.path not in {"", "/"}
                    or not _ORIGIN_AUTHORITY.fullmatch(parts.netloc)):
                raise ValueError

            host = parts.hostname
            port = parts.port
            if port == 0:
                raise ValueError
            if parts.netloc.startswith("["):
                host = f"[{IPv6Address(host).compressed}]"
            elif host.removesuffix(".").replace(".", "").isdigit():
                host = str(IPv4Address(host))
            elif not all(_DNS_LABEL.fullmatch(label) for label in host.removesuffix(".").split(".")):
                raise ValueError
        except ValueError:
            raise RuntimeError("ALLOWED_ORIGINS must contain valid HTTP(S) origins.") from None

        default_port = 443 if parts.scheme == "https" else 80
        suffix = f":{port}" if port is not None and port != default_port else ""
        allowed.add(f"{parts.scheme}://{host}{suffix}")
    return allowed


def create_app() -> Flask:
    """create and configure the flask application instance."""
    validate_auth_config()
    allowed_origins = _get_allowed_origins()
    app = Flask(__name__, static_folder=None)

    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(tasks_bp)
    app.register_blueprint(courses_bp)
    app.register_blueprint(students_bp)

    @app.before_request
    def handle_preflight():
        """respond immediately to cors preflight requests."""
        if request.method == "OPTIONS":
            return ("", 204)
        return None

    @app.after_request
    def add_cors_headers(response):
        """attach cors headers only for explicitly allowed origins."""
        if allowed_origins:
            response.vary.add("Origin")
        origin = request.headers.get("Origin", "")
        if origin in allowed_origins:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Credentials"] = "true"
            response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
        return response

    @app.get("/api/health")
    def health():
        """lightweight healthcheck endpoint."""
        return jsonify({"status": "ok", "storage": "in-memory"}), 200

    @app.get("/")
    def index():
        """redirect root requests based on authentication state."""
        if get_current_user():
            return redirect("/dashboard.html")
        return redirect("/login.html")

    @app.get("/login")
    def login_shortcut():
        """redirect /login shortcut to login page."""
        return redirect("/login.html")

    @app.get("/register")
    def register_shortcut():
        """redirect /register shortcut to register page."""
        return redirect("/register.html")

    @app.get("/dashboard")
    def dashboard_shortcut():
        """redirect /dashboard shortcut to dashboard page."""
        return redirect("/dashboard.html")

    @app.get("/team")
    def team_shortcut():
        """redirect /team shortcut to team profile page."""
        return redirect("/team.html")

    @app.get("/<string:page_name>")
    def serve_page(page_name: str):
        """serve protected, auth, or public html pages."""
        if page_name in PUBLIC_PAGES:
            return send_from_directory(PUBLIC_DIR, page_name)

        if page_name in PROTECTED_PAGES:
            if not get_current_user():
                return redirect("/login.html")
            return send_from_directory(PUBLIC_DIR, page_name)

        if page_name in AUTH_PAGES:
            if get_current_user():
                return redirect("/dashboard.html")
            return send_from_directory(PUBLIC_DIR, page_name)

        return ("Not Found", 404)

    @app.get("/css/<path:filename>")
    def serve_css(filename: str):
        """serve custom stylesheets."""
        return send_from_directory(os.path.join(PUBLIC_DIR, "css"), filename)

    @app.get("/js/<path:filename>")
    def serve_js(filename: str):
        """serve vanilla javascript modules."""
        return send_from_directory(os.path.join(PUBLIC_DIR, "js"), filename)

    @app.get("/assets/<path:filename>")
    def serve_assets(filename: str):
        """serve static image assets."""
        return send_from_directory(os.path.join(PUBLIC_DIR, "assets"), filename)

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
