from pathlib import Path
from urllib.parse import urlsplit

from pydantic import SecretStr

from app.config import Settings

ENV_EXAMPLE = Path(__file__).parents[2] / ".env.example"
# Supplied only as Docker secret files, never through .env.
SECRET_FILE_ONLY = {
    "PG_PASSWORD", "REDIS_PASSWORD", "PAGE_TOKEN_KEY",
    "TELEGRAM_CUSTOMER_BOT_TOKEN", "TELEGRAM_WEBHOOK_SECRET", "FBWEB_SECRET",
}  # fmt: skip


def read_example() -> dict[str, str]:
    pairs = {}
    for line in ENV_EXAMPLE.read_text().splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            pairs[key.strip()] = value.strip()
    return pairs


def test_env_example_lists_every_setting():
    expected = {name.upper() for name in Settings.model_fields} - SECRET_FILE_ONLY
    assert set(read_example()) == expected


def test_env_example_has_no_secret_values():
    example = read_example()
    for name, field in Settings.model_fields.items():
        if SecretStr in getattr(field.annotation, "__args__", ()) and name.upper() in example:
            assert example[name.upper()] == "", f"{name.upper()} must be empty in .env.example"
    for url in (example["DATABASE_URL"], example["REDIS_URL"]):
        assert urlsplit(url).password is None, f"no password in {url}"
