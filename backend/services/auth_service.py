"""Multi-User SaaS Authentication, Strict Bearer Verification, Admin RBAC & Env-Var Bootstrap (Zero Default Passwords)."""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from typing import Any, Dict, Optional, Tuple

from backend.config import settings
from backend.db.repository import repo, utc_now_iso

TOKEN_TTL_SECONDS = 7 * 24 * 3600


def _hash_password(password: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def _verify_password(password: str, stored_hash: str) -> bool:
    if "$" not in stored_hash:
        return False
    salt, _ = stored_hash.split("$", 1)
    return hmac.compare_digest(_hash_password(password, salt), stored_hash)


def _create_token(user_id: str, email: str, role: str) -> str:
    payload = {"sub": user_id, "email": email, "role": role, "exp": int(time.time()) + TOKEN_TTL_SECONDS}
    b64 = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8").rstrip("=")
    sig = hmac.new(settings.auth_secret.encode("utf-8"), b64.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def _verify_token(token: str) -> Optional[Dict[str, Any]]:
    if not token or "." not in token:
        return None
    try:
        b64, sig = token.split(".", 1)
        expected = hmac.new(settings.auth_secret.encode("utf-8"), b64.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        padded = b64 + "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("utf-8")).decode("utf-8"))
        if payload.get("exp", 0) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


class AuthService:
    """Manages SaaS accounts, explicit login, strict RBAC ('admin'|'user'), and developer API keys."""

    def __init__(self) -> None:
        self.bootstrap_accounts_from_env()

    def bootstrap_accounts_from_env(self) -> None:
        """
        Optionally seed an initial admin or demo account ONLY when both email and a strong
        password (>= 8 chars) are explicitly provided via environment variables.
        No default passwords exist in source code.
        """
        specs = [
            (
                os.environ.get("BOOTSTRAP_ADMIN_EMAIL", "").strip().lower(),
                os.environ.get("BOOTSTRAP_ADMIN_PASSWORD", "").strip(),
                os.environ.get("BOOTSTRAP_ADMIN_NAME", "System Admin").strip() or "System Admin",
                "admin",
                "enterprise",
            ),
            (
                os.environ.get("BOOTSTRAP_DEMO_EMAIL", "").strip().lower(),
                os.environ.get("BOOTSTRAP_DEMO_PASSWORD", "").strip(),
                os.environ.get("BOOTSTRAP_DEMO_NAME", "Demo User").strip() or "Demo User",
                "user",
                "pro",
            ),
        ]

        now = utc_now_iso()
        with repo._lock:
            conn = repo._connect()
            try:
                for email, password, name, role, plan in specs:
                    if not email or "@" not in email or len(password) < 8:
                        continue
                    if password.startswith("<") and password.endswith(">"):
                        continue
                    existing = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
                    if existing:
                        if role == "admin":
                            conn.execute("UPDATE users SET role = 'admin' WHERE id = ?", (existing["id"],))
                        continue
                    uid = f"usr_{uuid.uuid4().hex[:10]}"
                    api_key = "mp_live_" + secrets.token_hex(16)
                    conn.execute(
                        """
                        INSERT INTO users (id, email, name, password_hash, role, plan, api_key, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (uid, email, name, _hash_password(password), role, plan, api_key, now),
                    )
                    conn.execute(
                        "INSERT OR IGNORE INTO paper_accounts (user_id, cash_balance, initial_capital, updated_at) VALUES (?, 100000.0, 100000.0, ?)",
                        (uid, now),
                    )
                    for mid in ("mkt_nvda", "mkt_gspc", "mkt_aapl"):
                        conn.execute(
                            "INSERT OR IGNORE INTO watchlists (user_id, market_id, added_at) VALUES (?, ?, ?)",
                            (uid, mid, now),
                        )
                conn.commit()
            finally:
                conn.close()

    def register(self, email: str, password: str, name: str) -> Dict[str, Any]:
        email = email.strip().lower()
        name = (name or email.split("@")[0]).strip()
        if not email or "@" not in email:
            raise ValueError("请输入有效的邮箱地址")
        if len(password or "") < 8:
            raise ValueError("密码长度至少为 8 位")

        user_id = f"usr_{uuid.uuid4().hex[:10]}"
        api_key = "mp_live_" + secrets.token_hex(16)
        now = utc_now_iso()
        pwd_hash = _hash_password(password)

        with repo._lock:
            conn = repo._connect()
            try:
                exists = conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone()
                if exists:
                    raise ValueError("该邮箱已被注册，请直接登录")
                conn.execute(
                    """
                    INSERT INTO users (id, email, name, password_hash, role, plan, api_key, created_at)
                    VALUES (?, ?, ?, ?, 'user', 'pro', ?, ?)
                    """,
                    (user_id, email, name, pwd_hash, api_key, now),
                )
                conn.execute(
                    "INSERT INTO paper_accounts (user_id, cash_balance, initial_capital, updated_at) VALUES (?, 100000.0, 100000.0, ?)",
                    (user_id, now),
                )
                for mid in ("mkt_nvda", "mkt_gspc", "mkt_aapl"):
                    conn.execute(
                        "INSERT OR IGNORE INTO watchlists (user_id, market_id, added_at) VALUES (?, ?, ?)",
                        (user_id, mid, now),
                    )
                conn.commit()
                user = dict(conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())
            finally:
                conn.close()

        return {"user": self._safe_user(user), "token": _create_token(user_id, email, "user")}

    def login(self, email: str, password: str) -> Dict[str, Any]:
        email = email.strip().lower()
        with repo._lock:
            conn = repo._connect()
            try:
                row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            finally:
                conn.close()
        if not row or not _verify_password(password, row["password_hash"]):
            raise ValueError("邮箱或密码错误")
        user = dict(row)
        role = user.get("role") or "user"
        return {"user": self._safe_user(user), "token": _create_token(user["id"], user["email"], role)}

    def resolve_bearer(self, auth_header: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        if not auth_header:
            return None, None
        if not auth_header.lower().startswith("bearer "):
            return None, "无效的 Authorization 头格式，请使用 Bearer <token>"
        token = auth_header[7:].strip()
        payload = _verify_token(token)
        if not payload:
            return None, "登录凭证无效或已过期，请重新登录"
        user = self.get_user_by_id(payload["sub"])
        if not user:
            return None, "账户不存在或已被禁用"
        return user, None

    def get_user_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        with repo._lock:
            conn = repo._connect()
            try:
                row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
                return self._safe_user(dict(row)) if row else None
            finally:
                conn.close()

    def verify_api_key(self, api_key: str) -> Optional[Dict[str, Any]]:
        if not api_key:
            return None
        with repo._lock:
            conn = repo._connect()
            try:
                row = conn.execute("SELECT * FROM users WHERE api_key = ?", (api_key.strip(),)).fetchone()
                return self._safe_user(dict(row)) if row else None
            finally:
                conn.close()

    def rotate_api_key(self, user_id: str) -> str:
        new_key = "mp_live_" + secrets.token_hex(16)
        with repo._lock:
            conn = repo._connect()
            try:
                conn.execute("UPDATE users SET api_key = ? WHERE id = ?", (new_key, user_id))
                conn.commit()
            finally:
                conn.close()
        return new_key

    @staticmethod
    def _safe_user(row: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "email": row["email"],
            "name": row["name"],
            "role": row.get("role") or "user",
            "plan": row["plan"],
            "api_key": row["api_key"],
            "is_admin": (row.get("role") or "user") == "admin",
            "created_at": row["created_at"],
        }


auth_service = AuthService()
