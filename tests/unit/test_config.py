import pytest
from pydantic import SecretStr, ValidationError

from app.config import Settings, get_settings, with_password

PROD_ENV = {
    "APP_ENV": "prod",
    "DATABASE_URL": "postgresql+psycopg://eta@postgres:5432/eta",
    "REDIS_URL": "redis://redis:6379/0",
    "META_APP_ID": "1",
    "META_APP_SECRET": "app-secret",
    "META_VERIFY_TOKEN": "verify",
    "META_PAGE_ID": "2",
    "META_PAGE_ACCESS_TOKEN": "page-token",
    "PAGE_TOKEN_KEY": "token-key",
    "GRAPH_API_VERSION": "v23.0",
    "TELEGRAM_BOT_TOKEN": "tg-token",
    "TELEGRAM_CHAT_ID": "-100",
    "BACKUP_AGE_RECIPIENT": "age1example",
    "LAN_IP": "192.168.1.10",
    "DASHBOARD_HOST": "support.local",
}


@pytest.fixture
def env(monkeypatch):
    """Clear every settings variable, then return a setter."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)

    def set_env(values: dict[str, str]) -> None:
        for key, value in values.items():
            monkeypatch.setenv(key, value)

    return set_env


def make(**kwargs) -> Settings:
    return Settings(_secrets_dir=None, **kwargs)


def test_dev_defaults(env):
    env({"DATABASE_URL": "postgresql+psycopg://eta@db/eta", "REDIS_URL": "redis://r:6379/0"})
    s = make()
    assert s.app_env == "dev"
    assert s.mode == "rules_only"
    assert s.tz_display == "Asia/Colombo"
    assert s.ai_gateway_base_url == "https://ai-gateway.vercel.sh/v1"
    assert s.ignored_echo_app_ids == frozenset()


def test_database_and_redis_urls_required_everywhere(env):
    with pytest.raises(ValidationError, match="DATABASE_URL, REDIS_URL"):
        make()


def test_prod_with_all_values_passes(env):
    env(PROD_ENV)
    assert make().app_env == "prod"


def test_prod_lists_every_missing_value(env):
    env({"APP_ENV": "prod"})
    with pytest.raises(ValidationError) as err:
        make()
    message = str(err.value)
    for name in (
        "DATABASE_URL",
        "META_APP_SECRET",
        "PAGE_TOKEN_KEY",
        "TELEGRAM_CHAT_ID",
        "BACKUP_AGE_RECIPIENT",
        "LAN_IP",
        "DASHBOARD_HOST",
    ):
        assert name in message
    assert "AI_MODEL" not in message  # rules_only needs no model
    # Pages and their tokens live in the database (design §26.2): no single Page is required.
    assert "META_PAGE_ID" not in message and "META_PAGE_ACCESS_TOKEN" not in message


def test_empty_secret_counts_as_missing(env):
    env(PROD_ENV | {"META_APP_SECRET": ""})
    with pytest.raises(ValidationError, match="META_APP_SECRET"):
        make()


@pytest.mark.parametrize(
    ("mode", "key"), [("shadow", "AI_GATEWAY_KEY_EVAL"), ("live", "AI_GATEWAY_KEY_LIVE")]
)
def test_model_settings_required_outside_rules_only(env, mode, key):
    env(PROD_ENV | {"MODE": mode})
    with pytest.raises(ValidationError, match=f"{key}, AI_MODEL, AI_PRICE_VERSION"):
        make()
    env({key: "k", "AI_MODEL": "m", "AI_PRICE_VERSION": "p1"})
    assert make().mode == mode


@pytest.mark.parametrize(("var", "value"), [("MODE", "auto"), ("APP_ENV", "staging")])
def test_unknown_mode_or_env_rejected(env, var, value):
    env(PROD_ENV | {var: value})
    with pytest.raises(ValidationError):
        make()


def test_ignored_echo_app_ids_split_on_commas(env):
    env(PROD_ENV | {"IGNORED_ECHO_APP_IDS": " 11, 22 ,,33 "})
    assert make().ignored_echo_app_ids == {"11", "22", "33"}


def test_secrets_read_from_files_and_injected(env, tmp_path):
    env(PROD_ENV)
    (tmp_path / "pg_password").write_text("p@ss/word\n")
    (tmp_path / "redis_password").write_text("r3dis")
    (tmp_path / "meta_page_access_token").write_text("from-file")
    s = Settings(_secrets_dir=tmp_path)
    assert s.database_dsn == "postgresql+psycopg://eta:p%40ss%2Fword@postgres:5432/eta"
    assert s.redis_dsn == "redis://:r3dis@redis:6379/0"
    # An environment variable beats a secret file.
    assert s.meta_page_access_token.get_secret_value() == "page-token"


def test_telegram_customer_bot_off_without_both_secrets(env, tmp_path):
    env(PROD_ENV)
    assert not make().telegram_customer_on  # not required in prod: the feature is optional
    (tmp_path / "telegram_customer_bot_token").write_text("")  # the empty dev file
    (tmp_path / "telegram_webhook_secret").write_text("s" * 64)
    assert not Settings(_secrets_dir=tmp_path).telegram_customer_on
    (tmp_path / "telegram_customer_bot_token").write_text("123:abc")
    s = Settings(_secrets_dir=tmp_path)
    assert s.telegram_customer_on
    assert "123:abc" not in repr(s)


def test_secrets_never_shown(env):
    env(PROD_ENV)
    s = make()
    assert "page-token" not in repr(s)
    assert "token-key" not in repr(s)
    assert "app-secret" not in str(s.model_dump())


@pytest.mark.parametrize(
    ("url", "password", "expected"),
    [
        ("redis://redis:6379/0", None, "redis://redis:6379/0"),
        ("redis://redis:6379/0", SecretStr(""), "redis://redis:6379/0"),
        ("redis://redis:6379/0", SecretStr("x"), "redis://:x@redis:6379/0"),
        ("postgresql://eta@db/eta", SecretStr("x"), "postgresql://eta:x@db/eta"),
        ("postgresql://eta:old@db/eta", SecretStr("new"), "postgresql://eta:old@db/eta"),
        ("postgresql://eta:@db/eta", SecretStr("x"), "postgresql://eta:x@db/eta"),
        ("redis://:@redis/0", SecretStr("x"), "redis://:x@redis/0"),
    ],
)
def test_with_password(url, password, expected):
    assert with_password(url, password) == expected


def test_get_settings_is_cached(env):
    env({"DATABASE_URL": "postgresql://eta@db/eta", "REDIS_URL": "redis://r/0"})
    get_settings.cache_clear()
    try:
        assert get_settings() is get_settings()
    finally:
        get_settings.cache_clear()
