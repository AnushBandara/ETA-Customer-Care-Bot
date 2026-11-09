"""Liveness records that the alert rules and the watchdog read (design §17.2)."""

from sqlalchemy import text

from app.db.session import transaction


def record_heartbeat(component: str, instance: str) -> None:
    with transaction() as session:
        session.execute(
            text(
                "INSERT INTO heartbeats (component, instance, at) VALUES (:c, :i, now()) "
                "ON CONFLICT (component, instance) DO UPDATE SET at = excluded.at"
            ),
            {"c": component, "i": instance},
        )
