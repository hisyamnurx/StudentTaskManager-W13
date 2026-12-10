"""authentication endpoints, password hashing, and signed session guard."""

import os
import secrets
from functools import wraps
from flask import Blueprint, jsonify, make_response, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

from backend.data import next_id, store
from backend.validators import validate_register_payload

SESSION_COOKIE_NAME = "stm_session"
SESSION_SALT = "stm-auth-session-v1"
SESSION_MAX_AGE_SECONDS = 43200
_LOCAL_EPHEMERAL_SECRET = secrets.token_hex(32)

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")


def is_production_env() -> bool:
    """detect production or vercel runtime environments."""
    return bool(
        os.environ.get("VERCEL")
        or os.environ.get("VERCEL_ENV")
        or os.environ.get("FLASK_ENV", "").strip().lower() == "production"
    )


def get_signing_secret() -> str:
    """return secret key from env; fail closed in production if missing."""
    env_secret = os.environ.get("SECRET_KEY", "").strip()
    if env_secret:
        return env_secret
    if is_production_env():
        raise RuntimeError("SECRET_KEY environment variable is required in production.")
    # local dev uses a random per-process secret so dev runs without extra setup
    return _LOCAL_EPHEMERAL_SECRET


def validate_auth_config() -> None:
    """validate auth signing configuration at app startup."""
    get_signing_secret()


def _get_serializer() -> URLSafeTimedSerializer:
    """build url-safe timed serializer for stateless signed session tokens."""
    return URLSafeTimedSerializer(get_signing_secret(), salt=SESSION_SALT)


def _is_secure_request() -> bool:
    """determine whether session cookies should carry the secure flag."""
    forwarded_proto = request.headers.get("X-Forwarded-Proto", "").strip().lower()
    return bool(request.is_secure or forwarded_proto == "https" or is_production_env())


def issue_session_token(user_session: dict, *, is_demo: bool = False) -> tuple[str, str]:
    """create a signed session token and track its jti in memory."""
    jti = secrets.token_hex(16)
    payload = {"jti": jti, "user": user_session}
    if is_demo:
        payload["demo"] = True
    token = _get_serializer().dumps(payload)
    store["sessions"][jti] = user_session
    return token, jti


def _decode_session_token(token: str, max_age: int | None = SESSION_MAX_AGE_SECONDS):
    """verify signed session token and return payload dict or none."""
    if not token:
        return None
    try:
        payload = _get_serializer().loads(token, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(payload, dict):
        return None
    jti = payload.get("jti")
    user = payload.get("user")
    if not jti or not isinstance(user, dict):
        return None
    return payload


def get_session_token():
    """extract session token from authorization header or session cookie."""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    return request.cookies.get(SESSION_COOKIE_NAME)


def get_current_user():
    """return authenticated user dict from signed token if not revoked in this worker."""
    token = get_session_token()
    payload = _decode_session_token(token, max_age=SESSION_MAX_AGE_SECONDS)
    if not payload:
        return None
    if payload["jti"] in store["revoked_tokens"]:
        return None
    user = payload["user"]
    if payload.get("demo"):
        # A recycled account ID does not identify the original demo account.
        active_demo = any(
            account.get("is_demo") is True
            and (account["id"], account["email"], account["nim"])
            == (user.get("account_id"), user.get("email"), user.get("nim"))
            for account in store["accounts"]
        )
        if not active_demo:
            return None
    return user


def require_auth(view_func):
    """protect api routes that require a valid active session."""
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        user = get_current_user()
        if not user:
            return jsonify({"error": "Authentication required."}), 401
        return view_func(*args, **kwargs)

    return wrapped


@auth_bp.post("/register")
def register():
    """register a new user account in memory with hashed password."""
    payload = request.get_json(silent=True) or {}
    cleaned, error = validate_register_payload(payload, store["accounts"])
    if error:
        return jsonify({"error": error}), 400

    account = {
        "id": next_id(store["accounts"]),
        "full_name": cleaned["full_name"],
        "nim": cleaned["nim"],
        "email": cleaned["email"],
        "password_hash": generate_password_hash(cleaned["password"]),
    }
    store["accounts"].append(account)

    return jsonify({
        "message": "Account created successfully. Please sign in.",
        "user": {
            "id": account["id"],
            "full_name": account["full_name"],
            "nim": account["nim"],
            "email": account["email"],
        },
    }), 201


@auth_bp.post("/login")
def login():
    """authenticate user by email or nim and issue a signed session token."""
    payload = request.get_json(silent=True) or {}
    identifier = str(payload.get("identifier", "")).strip()
    password = str(payload.get("password", ""))

    if not identifier or not password:
        return jsonify({"error": "Email / NIM and password are required."}), 400

    matched = None
    lower_id = identifier.lower()
    for account in store["accounts"]:
        if account["email"].lower() == lower_id or account["nim"] == identifier:
            matched = account
            break

    if not matched or not check_password_hash(matched["password_hash"], password):
        return jsonify({"error": "Invalid credentials."}), 401

    user_session = {
        "account_id": matched["id"],
        "full_name": matched["full_name"],
        "nim": matched["nim"],
        "email": matched["email"],
    }
    token, _ = issue_session_token(user_session, is_demo=matched.get("is_demo") is True)

    response = make_response(jsonify({
        "message": "Signed in successfully.",
        "token": token,
        "user": user_session,
    }), 200)
    response.set_cookie(
        SESSION_COOKIE_NAME,
        token,
        httponly=True,
        secure=_is_secure_request(),
        samesite="Lax",
        max_age=SESSION_MAX_AGE_SECONDS,
        path="/",
    )
    return response


@auth_bp.post("/logout")
def logout():
    """revoke session jti in active worker memory and clear session cookie."""
    token = get_session_token()
    payload = _decode_session_token(token, max_age=None)
    if payload:
        jti = payload["jti"]
        store["sessions"].pop(jti, None)
        store["revoked_tokens"].add(jti)

    response = make_response(jsonify({"message": "Signed out successfully."}), 200)
    response.delete_cookie(
        SESSION_COOKIE_NAME,
        path="/",
        samesite="Lax",
        secure=_is_secure_request(),
    )
    return response


@auth_bp.get("/me")
@require_auth
def me():
    """return currently authenticated user profile."""
    return jsonify({"user": get_current_user()}), 200
