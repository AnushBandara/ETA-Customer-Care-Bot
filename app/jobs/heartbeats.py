"""Liveness records that the alert rules and the watchdog read (design §17.2)."""

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert

from app.db.models.system import Heartbeat
from app.db.session import transaction


def record_heartbeat(component: str, instance: str) -> None:
    statement = insert(Heartbeat).values(component=component, instance=instance, at=func.now())
    statement = statement.on_conflict_do_update(
        index_elements=[Heartbeat.component, Heartbeat.instance],
        set_={"at": statement.excluded.at},
    )
    with transaction() as session:
        session.execute(statement)
