"""Seed data.

Default settings, labels, the NO_CAP blocker, this month's budget with cap 0, and a first
sensitive-term list.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-09
"""

import unicodedata
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Design §6.7 defaults. A JSON null is a value ("not decided yet"), not a missing row.
SETTINGS = {
    "reply_deadline_seconds": 300,
    "debounce_ms": 1500,
    "model_suitability_min": "high",
    "model_context_turns": 4,
    "model_max_input_tokens": 1500,
    "model_max_output_tokens": 60,
    "review_mode": "all",
    "review_sample_percent": 20,
    "near_cap_warning_percent": 80,
    "active_hours": {"start": "08:00", "end": "23:00", "tz": "Asia/Colombo"},
    "retention_days_text": None,
}

# LBL-01. graph_label_id is filled by the label setup tool. Converted stays disabled until
# its definition and evidence source are approved.
LABELS = [
    # key, page_label_name, system_managed, enabled
    ("HUMAN_NEEDED", "Human Needed", True, True),
    ("LINK_SENT", "Link Sent", True, True),
    ("DOWNLOAD_REPORTED", "Download Reported", False, True),
    ("APP_DOWNLOADED", "App Downloaded", False, True),
    ("CONVERTED", "Converted", False, False),
]

NO_CAP_DETAILS = "Fresh install. Set a monthly cap above 0 to start automation."

# needs_review: first draft only. B2 replaces it with a list reviewed by a fluent speaker
# (plan B2.4). Matching is whole-word on normalized text (design §9.3). Topic "human" maps
# to HUMAN_REQUESTED, the rest to SENSITIVE_TOPIC. Language None = any language, used for
# English loanwords that Sinhala and Singlish messages use too.
SENSITIVE_TERMS: dict[str, dict[str | None, list[str]]] = {
    "human": {
        None: ["admin", "agent", "customer service", "customer care"],
        "en": ["human", "real person", "talk to a person", "call me"],
        "si-Latn": ["manussayek", "manusayek", "kenek ekka", "katha karanna", "call karanna"],
        "si": ["මනුස්සයෙක්", "මනුස්සයෙකු", "කෙනෙක්", "කෙනෙකු", "කතා කරන්න", "ඇඩ්මින්"],
    },
    "payment": {
        None: ["payment", "bank transfer", "card payment"],
        "en": ["paid", "pay"],
        "si-Latn": ["salli", "gewwa", "gewala", "gewanna"],
        "si": ["ගෙවීම", "ගෙව්වා", "ගෙවන්න", "සල්ලි", "මුදල්"],
    },
    "deposit": {
        None: ["deposit", "top up", "topup", "reload"],
        "si": ["තැන්පතු", "ඩිපොසිට්", "රීලෝඩ්"],
    },
    "withdrawal": {
        None: ["withdraw", "withdrawal", "withdrawl", "widraw", "cash out", "cashout"],
        "si-Latn": ["salli ganna", "salli gannay"],
        "si": ["මුදල් ගන්න", "විත්ඩ්‍රෝ"],
    },
    "refund": {
        None: ["refund", "money back"],
        "si-Latn": ["apahu denna", "apahu ganna", "aapahu"],
        "si": ["ආපසු දෙන්න", "ආපසු ගන්න"],
    },
    "complaint": {
        None: ["complaint", "complain"],
        "en": ["not fair", "unfair", "worst", "unacceptable"],
        "si-Latn": ["paminilla", "boru", "asadharana"],
        "si": ["පැමිණිල්ල", "පැමිණිලි", "බොරු", "අසාධාරණ"],
    },
    "fraud": {
        None: ["scam", "fraud", "fake"],
        "en": ["cheat", "cheated", "stolen", "stole"],
        "si-Latn": ["horu", "horakam", "wanchawa", "rawattuwa"],
        "si": ["හොරු", "හොරකම", "වංචා", "වංචාව", "රැවට්ටුවා"],
    },
    "account_security": {
        None: ["password", "otp", "hack", "hacked", "pin"],
        "si-Latn": ["lock wela", "block wela", "block karala"],
        "si": ["මුරපදය", "හැක්", "ලොක්", "බ්ලොක්"],
    },
    "age": {
        "en": ["age", "under 18", "years old", "minor", "underage", "old enough"],
        "si-Latn": ["wayasa", "wayase", "awurudu"],
        "si": ["වයස", "අවුරුදු", "වයසින්"],
    },
}

ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍﻿"))


def seed_normalize(term: str) -> str:
    """Frozen copy of the parts of design §9.2 that apply to these terms.

    Seed terms have no emoji or punctuation. Sinhala conjuncts written with U+200D come out
    without it, as incoming text does.
    """
    t = unicodedata.normalize("NFC", term).translate(ZERO_WIDTH).casefold()
    return " ".join(t.split())


def sensitive_rows() -> list[dict]:
    return [
        {"normalized_term": seed_normalize(term), "language": language, "topic": topic}
        for topic, by_language in SENSITIVE_TERMS.items()
        for language, terms in by_language.items()
        for term in terms
    ]


settings_table = sa.table("settings", sa.column("key", sa.Text), sa.column("value", JSONB))
labels_table = sa.table(
    "label_definitions",
    sa.column("key", sa.Text),
    sa.column("page_label_name", sa.Text),
    sa.column("system_managed", sa.Boolean),
    sa.column("enabled", sa.Boolean),
)
terms_table = sa.table(
    "sensitive_terms",
    sa.column("normalized_term", sa.Text),
    sa.column("language", sa.Text),
    sa.column("topic", sa.Text),
)


def upgrade() -> None:
    op.bulk_insert(settings_table, [{"key": k, "value": v} for k, v in SETTINGS.items()])
    op.bulk_insert(
        labels_table,
        [
            {"key": k, "page_label_name": n, "system_managed": s, "enabled": e}
            for k, n, s, e in LABELS
        ],
    )
    op.execute(
        sa.text("INSERT INTO automation_blockers (kind, details) VALUES ('NO_CAP', :d)").bindparams(
            d=NO_CAP_DETAILS
        )
    )
    # The current UTC month, cap 0 (design §6.6, §15.5).
    op.execute(
        """
        INSERT INTO budget_periods (period_start, period_end)
        SELECT m AT TIME ZONE 'UTC', (m + interval '1 month') AT TIME ZONE 'UTC'
        FROM date_trunc('month', now() AT TIME ZONE 'UTC') AS m
        """
    )
    op.bulk_insert(terms_table, sensitive_rows())


def downgrade() -> None:
    # Removes the seed rows and any budget period never used. NO_CAP rows the app opened
    # later have other details and stay. If later data points to a seed row, a foreign key
    # error stops the downgrade instead of losing records.
    bind = op.get_bind()
    bind.execute(
        sa.text("DELETE FROM sensitive_terms WHERE (normalized_term, topic) IN "
                "(SELECT * FROM unnest(CAST(:terms AS text[]), CAST(:topics AS text[])))"),
        {
            "terms": [r["normalized_term"] for r in sensitive_rows()],
            "topics": [r["topic"] for r in sensitive_rows()],
        },
    )  # fmt: skip
    bind.execute(
        sa.text(
            "DELETE FROM budget_periods WHERE cap_micro = 0 AND settled_micro = 0 "
            "AND reserved_micro = 0 AND gateway_micro IS NULL"
        )
    )
    bind.execute(
        sa.text("DELETE FROM automation_blockers WHERE kind = 'NO_CAP' AND details = :d"),
        {"d": NO_CAP_DETAILS},
    )
    bind.execute(
        sa.text("DELETE FROM label_definitions WHERE key = ANY(:keys)"),
        {"keys": [k for k, *_ in LABELS]},
    )
    bind.execute(sa.text("DELETE FROM settings WHERE key = ANY(:keys)"), {"keys": list(SETTINGS)})
