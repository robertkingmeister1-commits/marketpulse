"""Configuration loader with persistent AUTH_SECRET, Fernet encryption at rest, and CORS settings."""

import base64
import hashlib
import os
import secrets
from pathlib import Path
from typing import Dict, List

from cryptography.fernet import Fernet, InvalidToken

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env_path = BASE_DIR / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


_load_dotenv()


def _load_or_create_persistent_secret(data_dir: Path) -> str:
    env_sec = os.environ.get("AUTH_SECRET", "").strip()
    if env_sec and env_sec != "change-this-to-a-long-random-secret-in-production":
        return env_sec
    secret_file = data_dir / ".auth_secret"
    if secret_file.exists():
        val = secret_file.read_text(encoding="utf-8").strip()
        if len(val) >= 32:
            return val
    generated = secrets.token_hex(32)
    secret_file.write_text(generated, encoding="utf-8")
    try:
        os.chmod(secret_file, 0o600)
    except OSError:
        pass
    return generated


class Settings:
    """Centralized runtime settings with encrypted provider secret storage."""

    PROVIDER_KEYS = (
        "SUPABASE_URL",
        "SUPABASE_PUBLISHABLE_KEY",
        "SUPABASE_SERVICE_ROLE_KEY",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "GEMINI_API_KEY",
        "GEMINI_MODEL",
        "POLYGON_API_KEY",
        "TWELVEDATA_API_KEY",
        "ALPHA_VANTAGE_API_KEY",
        "NEWS_API_KEY",
        "MARKETAUX_API_KEY",
    )

    def __init__(self) -> None:
        self.host: str = os.environ.get("HOST", "0.0.0.0")
        self.port: int = int(os.environ.get("PORT", "8080"))
        self.cron_interval_seconds: int = max(60, int(os.environ.get("CRON_INTERVAL_SECONDS", "300")))

        default_db = BASE_DIR / "data" / "marketpulse.db"
        db_env = os.environ.get("SQLITE_DB_PATH")
        self.db_path: Path = Path(db_env).expanduser().resolve() if db_env else default_db
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        # Persistent signing & encryption secret (survives restarts cleanly)
        self.auth_secret: str = _load_or_create_persistent_secret(self.db_path.parent)
        fernet_key = base64.urlsafe_b64encode(hashlib.sha256(self.auth_secret.encode("utf-8")).digest())
        self._fernet = Fernet(fernet_key)

        cors_raw = os.environ.get("CORS_ALLOW_ORIGINS", "http://localhost:8787,http://127.0.0.1:8787,http://localhost:8080")
        self.cors_origins: List[str] = [o.strip() for o in cors_raw.split(",") if o.strip()]

        self.providers: Dict[str, str] = {
            "SUPABASE_URL": os.environ.get("SUPABASE_URL", ""),
            "SUPABASE_PUBLISHABLE_KEY": os.environ.get("SUPABASE_PUBLISHABLE_KEY", ""),
            "SUPABASE_SERVICE_ROLE_KEY": os.environ.get("SUPABASE_SERVICE_ROLE_KEY", ""),
            "OPENAI_API_KEY": os.environ.get("OPENAI_API_KEY", ""),
            "OPENAI_MODEL": os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
            "GEMINI_API_KEY": os.environ.get("GEMINI_API_KEY", ""),
            "GEMINI_MODEL": os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"),
            "POLYGON_API_KEY": os.environ.get("POLYGON_API_KEY", ""),
            "TWELVEDATA_API_KEY": os.environ.get("TWELVEDATA_API_KEY", ""),
            "ALPHA_VANTAGE_API_KEY": os.environ.get("ALPHA_VANTAGE_API_KEY", ""),
            "NEWS_API_KEY": os.environ.get("NEWS_API_KEY", ""),
            "MARKETAUX_API_KEY": os.environ.get("MARKETAUX_API_KEY", ""),
        }

    def encrypt_value(self, plaintext: str) -> str:
        if not plaintext:
            return ""
        token = self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")
        return f"enc:v1:{token}"

    def decrypt_value(self, stored: str) -> str:
        if not stored:
            return ""
        if stored.startswith("enc:v1:"):
            try:
                return self._fernet.decrypt(stored[7:].encode("utf-8")).decode("utf-8")
            except InvalidToken:
                return ""
        return stored

    def get_provider(self, key: str, default: str = "") -> str:
        return (self.providers.get(key) or default).strip()

    def apply_overrides(self, overrides: Dict[str, str]) -> None:
        for k, v in overrides.items():
            if k in self.PROVIDER_KEYS and v is not None:
                self.providers[k] = str(v).strip()

    def masked_providers(self) -> Dict[str, Dict[str, object]]:
        result: Dict[str, Dict[str, object]] = {}
        for k in self.PROVIDER_KEYS:
            val = self.providers.get(k, "")
            is_secret = "KEY" in k
            if not val:
                masked = ""
            elif is_secret:
                masked = f"{val[:4]}...{val[-4:]}" if len(val) > 10 else "****"
            else:
                masked = val
            result[k] = {
                "configured": bool(val),
                "preview": masked,
                "is_secret": is_secret,
            }
        return result


settings = Settings()
