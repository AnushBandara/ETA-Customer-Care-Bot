"""Application settings from environment variables and Docker secret files (design §19.1)."""

import os
from functools import lru_cache
from typing import Annotated, Literal
from urllib.parse import quote, urlsplit, urlunsplit

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

SECRETS_DIR = "/run/secrets"

# Needed in every environment.
_ALWAYS_REQUIRED = ("database_url", "redis_url")

# Needed in prod. Model settings are added when MODE is not rules_only: live calls use the
# live key, shadow calls the separate evaluation key (BUD-07).
_PROD_REQUIRED = (
    "meta_app_id",
    "meta_app_secret",
    "meta_verify_token",
    "page_token_key",
    "graph_api_version",
    "telegram_bot_token",
    "telegram_chat_id",
    "backup_age_recipient",
    "lan_ip",
    "dashboard_host",
)
_MODEL_REQUIRED = {
    "live": ("ai_gateway_key_live", "ai_model", "ai_price_version"),
    "shadow": ("ai_gateway_key_eval", "ai_model", "ai_price_version"),
}


def with_password(url: str, password: SecretStr | None) -> str:
    """Insert a password into a URL that has none. A password already in the URL wins."""
    if password is None or not password.get_secret_value():
        return url
    parts = urlsplit(url)
    if parts.password:
        return url
    userinfo, _, hostport = parts.netloc.rpartition("@")
    user = userinfo.partition(":")[0]  # drops an empty password, as in "eta:@db"
    secret = quote(password.get_secret_value(), safe="")
    return urlunsplit(parts._replace(netloc=f"{user}:{secret}@{hostport}"))


class Settings(BaseSettings):
    # Settings never read a .env file. Compose passes it to containers with env_file, and the
    # data services are reachable only inside Docker. Tests set their own values in
    # tests/conftest.py, so they never pick up real tokens by accident.
    model_config = SettingsConfigDict(
        secrets_dir=SECRETS_DIR if os.path.isdir(SECRETS_DIR) else None,
        extra="ignore",
    )

    app_env: Literal["dev", "test", "prod"] = "dev"
    mode: Literal["rules_only", "shadow", "live"] = "rules_only"

    database_url: str = ""
    redis_url: str = ""
    # Docker secrets with the same names as the files in secrets/. Inserted into the URLs above.
    pg_password: SecretStr | None = None
    redis_password: SecretStr | None = None

    meta_app_id: str = ""
    meta_app_secret: SecretStr | None = None
    meta_verify_token: SecretStr | None = None
    # Read once by migration 0007 to create the first Page (§26.8). Pages and their tokens
    # then live in the database.
    meta_page_id: str = ""
    meta_page_access_token: SecretStr | None = None
    # Fernet key that encrypts Page tokens in the database (§26.2). A secret file in prod.
    page_token_key: SecretStr | None = None
    graph_api_version: str = ""
    graph_base_url: str = "https://graph.facebook.com"  # tests point it at the fake Meta
    ignored_echo_app_ids: Annotated[frozenset[str], NoDecode] = frozenset()

    ai_gateway_base_url: str = "https://ai-gateway.vercel.sh/v1"
    ai_gateway_key_live: SecretStr | None = None
    ai_gateway_key_eval: SecretStr | None = None
    ai_model: str = ""
    # "decisions" for decision models such as typesafe-ai/jev (POST /decisions), "chat" for
    # language models (POST /chat/completions with a JSON schema). Found in S21.
    ai_api: Literal["decisions", "chat"] = "chat"
    ai_price_version: str = ""
    # Translate first (design §28): a language model on the chat API, with its price row.
    translate_model: str = ""
    translate_price_version: str = ""
    # The AI language detector (design §29): model, API, and price row; pinned in S27.
    detect_model: str = ""
    detect_api: Literal["decisions", "chat"] = "chat"
    detect_price_version: str = ""

    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str = ""
    telegram_base_url: str = "https://api.telegram.org"  # tests point it at the fake Telegram
    # The Telegram customer bot (design §32.3), separate from the alerts bot above. Secret files
    # only; with either one empty, Telegram Business is off.
    telegram_customer_bot_token: SecretStr | None = None
    telegram_webhook_secret: SecretStr | None = None
    # Messenger by browser (design §33): the secret the bridge sends. Empty: its endpoints are off.
    fbweb_secret: SecretStr | None = None

    backup_age_recipient: str = ""
    backup_dir: str = "/backups"  # bind-mounted from ./backups on the host
    lan_ip: str = ""
    dashboard_host: str = ""
    tz_display: str = "Asia/Colombo"
    # Any message that mentions money goes to staff. Off: only money in or out does.
    money_mentions_to_staff: bool = False

    @field_validator("ignored_echo_app_ids", mode="before")
    @classmethod
    def _split_ids(cls, value: object) -> object:
        if isinstance(value, str):
            return frozenset(part.strip() for part in value.split(",") if part.strip())
        return value

    @model_validator(mode="after")
    def _require_values(self) -> "Settings":
        required = list(_ALWAYS_REQUIRED)
        if self.app_env == "prod":
            required += _PROD_REQUIRED
            required += _MODEL_REQUIRED.get(self.mode, ())
        missing = [name.upper() for name in required if _is_empty(getattr(self, name))]
        if missing:
            raise ValueError(
                f"Missing required settings for APP_ENV={self.app_env}, MODE={self.mode}: "
                + ", ".join(missing)
            )
        return self

    @property
    def telegram_customer_on(self) -> bool:
        """Telegram Business runs only with the customer bot's token and webhook secret."""
        return not (
            _is_empty(self.telegram_customer_bot_token) or _is_empty(self.telegram_webhook_secret)
        )

    @property
    def fbweb_on(self) -> bool:
        """The browser bridge's endpoints run only with its secret (design §33)."""
        return not _is_empty(self.fbweb_secret)

    @property
    def database_dsn(self) -> str:
        return with_password(self.database_url, self.pg_password)

    @property
    def redis_dsn(self) -> str:
        return with_password(self.redis_url, self.redis_password)


def _is_empty(value: object) -> bool:
    if isinstance(value, SecretStr):
        return not value.get_secret_value()
    return not value


@lru_cache
def get_settings() -> Settings:
    return Settings()
