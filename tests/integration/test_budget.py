"""Budget and blockers against the test database (plan S11.6: T07, T08, blocker side effects).

Price: $1 per million input tokens, $4 per million output tokens. With the seeded limits
(3,000 in since migration 0006, 60 out) one call reserves ceil((3000 + 240) × 1.25) = 4,050
micro-USD.
"""

import threading

import pytest

from app.budget import blockers, ledger, periods, reconcile
from app.config import get_settings
from app.db.session import get_engine, transaction
from app.jobs import tasks
from tests.support import flow
from tests.support import webhook as wh
from tests.support.flow import conv, decisions, open_handoff_reasons, outbound, post, sql

BOUND = 4050
P = flow.PAGE
SPECS = {
    "T_PLAIN": {
        "variants": {"si-Latn": {"text": "Menna"}, "en": {"text": "Here"}},
        "triggers": [{"phrase": "plain please"}],
    }
}


@pytest.fixture(autouse=True)
def budget_db(monkeypatch):
    monkeypatch.setattr(tasks, "publish", lambda *args: True)
    settings = get_settings()
    monkeypatch.setattr(settings, "ai_model", "test-model")
    monkeypatch.setattr(settings, "ai_price_version", "test-v1")
    with flow.cleaned():
        sql("INSERT INTO model_prices VALUES ('test-v1', 'test-model', 1000000, 4000000, now())")
        yield


@pytest.fixture
def user() -> int:
    return flow.make_catalog(SPECS)["user"]


def period(page_id=P):
    return sql(
        "SELECT * FROM budget_periods WHERE period_start <= now() AND period_end > now() "
        "AND page_id = :p",
        p=page_id,
    ).one()


def set_period(**values) -> None:
    sets = ", ".join(f"{k} = :{k}" for k in values)
    sql(f"UPDATE budget_periods SET {sets} WHERE id = :id", id=period().id, **values)  # noqa: S608


def active() -> list[str]:
    return sql(
        "SELECT kind FROM automation_blockers WHERE resolved_at IS NULL ORDER BY kind"
    ).scalars().all()  # fmt: skip


def admit(purpose="live", page_id=P):
    with transaction() as session:
        attempt = ledger.admit(session, page_id, purpose=purpose)
        return attempt and attempt.id


def settle(attempt_id, outcome="selected", **values):
    with transaction() as session:
        return ledger.settle(session, attempt_id, outcome, **values)


def attempt(attempt_id):
    return sql("SELECT * FROM model_attempts WHERE id = :i", i=attempt_id).one()


# --- T07: budget boundary ------------------------------------------------------------------


def test_twenty_concurrent_admissions_against_a_cap_for_three():
    set_period(cap_micro=3 * BOUND + 100)
    barrier = threading.Barrier(20)
    results = []

    def worker():
        barrier.wait()
        results.append(admit())

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(r is not None for r in results) == 3
    assert period().reserved_micro == 3 * BOUND
    assert sql("SELECT count(*) FROM model_attempts WHERE state = 'reserved'").scalar() == 3


@pytest.mark.parametrize(
    ("cap", "admitted"), [(BOUND - 1, False), (BOUND, True), (BOUND + 1, True)]
)
def test_cap_below_equal_and_above_the_bound(cap, admitted):
    set_period(cap_micro=cap)
    attempt_id = admit()
    assert (attempt_id is not None) == admitted
    if admitted:
        row = attempt(attempt_id)
        assert (row.state, row.reserved_micro, row.model, row.price_version, row.purpose) == (
            "reserved", BOUND, "test-model", "test-v1", "live",
        )  # fmt: skip


def test_unaffordable_reservation_goes_to_staff():
    # As in the requirements example: the call's bound does not fit what is left.
    set_period(cap_micro=5_000_000, settled_micro=5_000_000 - BOUND + 1)
    assert admit() is None
    assert period().reserved_micro == 0


def test_outstanding_reservations_count():
    set_period(cap_micro=2 * BOUND, settled_micro=0, reserved_micro=BOUND + 1)
    assert admit() is None


def test_zero_cap():
    set_period(cap_micro=0)
    assert admit() is None


def test_any_active_blocker_stops_admission():
    set_period(cap_micro=10 * BOUND)
    sql("INSERT INTO automation_blockers (kind, details) VALUES ('META_AUTH', 'test')")
    assert admit() is None
    assert period().reserved_micro == 0


def test_missing_price_pauses_for_review(monkeypatch):
    set_period(cap_micro=10 * BOUND)
    monkeypatch.setattr(get_settings(), "ai_price_version", "test-missing")
    assert admit() is None
    assert active() == ["LEDGER_DRIFT"]


def test_price_for_another_model_pauses_for_review(monkeypatch):
    set_period(cap_micro=10 * BOUND)
    monkeypatch.setattr(get_settings(), "ai_model", "another-model")
    assert admit() is None
    assert active() == ["LEDGER_DRIFT"]


def test_settings_change_the_bound():
    set_period(cap_micro=10 * BOUND)
    sql("UPDATE settings SET value = '100' WHERE key = 'model_max_input_tokens'")
    try:
        # ceil((100 + 240) × 1.25) = 425
        assert attempt(admit()).reserved_micro == 425
    finally:
        sql("UPDATE settings SET value = '3000' WHERE key = 'model_max_input_tokens'")


def test_shadow_attempts_never_touch_the_live_budget():
    set_period(cap_micro=0)
    sql("INSERT INTO automation_blockers (kind, details) VALUES ('MANUAL_PAUSE', 'test')")
    attempt_id = admit("shadow")
    assert attempt(attempt_id).purpose == "shadow"
    assert settle(attempt_id, tokens_in=1000, tokens_out=10)
    assert (period().reserved_micro, period().settled_micro) == (0, 0)
    assert attempt(attempt_id).cost_micro == 1040


def test_shadow_budget_rejection_leaves_live_replies_alone():
    set_period(cap_micro=10 * BOUND)
    attempt_id = admit("shadow")
    assert settle(attempt_id, "budget_rejected")
    assert attempt(attempt_id).state == "uncertain"
    assert active() == []


def test_shadow_without_a_price_leaves_live_replies_alone(monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_price_version", "test-missing")
    assert admit("shadow") is None
    assert active() == []


def test_settle_with_a_reported_cost():
    set_period(cap_micro=10 * BOUND)
    attempt_id = admit()
    assert settle(attempt_id, cost_micro=900, tokens_in=800, tokens_out=20)
    row = attempt(attempt_id)
    assert (row.state, row.cost_micro, row.cost_source, row.outcome) == (
        "settled", 900, "confirmed", "selected",
    )  # fmt: skip
    assert (row.tokens_in, row.tokens_out, row.settled_at is not None) == (800, 20, True)
    assert (period().reserved_micro, period().settled_micro) == (0, 900)


def test_settle_with_usage_only():
    set_period(cap_micro=10 * BOUND)
    attempt_id = admit()
    assert settle(attempt_id, "invalid", tokens_in=1001, tokens_out=1)
    row = attempt(attempt_id)
    # 1,001 input tokens at 1 micro-USD each plus 1 output token at 4.
    assert (row.cost_micro, row.cost_source) == (1005, "estimated")


def test_settling_twice_counts_once():
    set_period(cap_micro=10 * BOUND)
    attempt_id = admit()
    assert settle(attempt_id, cost_micro=900)
    assert not settle(attempt_id, cost_micro=900)
    assert period().settled_micro == 900


def test_the_call_that_reaches_the_cap_latches_the_pause():
    set_period(cap_micro=BOUND)
    attempt_id = admit()
    assert active() == []
    settle(attempt_id, cost_micro=BOUND)
    assert active() == ["BUDGET"]
    assert admit() is None


def test_cap_lowered_under_spend_latches(user):
    set_period(cap_micro=10_000, settled_micro=3_000)
    with transaction() as session:
        ledger.set_cap(session, P, 3_000, user)
    assert active() == ["BUDGET"]
    change = sql("SELECT * FROM cap_changes ORDER BY id DESC LIMIT 1").one()
    assert (change.old_micro, change.new_micro, change.actor_id) == (10_000, 3_000, user)
    assert period().settled_micro == 3_000  # usage is kept (BUD-01)


def test_cap_raised_with_headroom_opens_nothing(user):
    set_period(cap_micro=10_000, settled_micro=3_000)
    with transaction() as session:
        ledger.set_cap(session, P, 20_000, user)
        ledger.set_cap(session, P, 20_000, user)  # no change, no record
    assert active() == []
    assert period().cap_micro == 20_000
    assert sql("SELECT count(*) FROM cap_changes WHERE actor_id = :u", u=user).scalar() == 1


def test_cap_zero_then_above_zero(user):
    set_period(cap_micro=10_000)
    with transaction() as session:
        ledger.set_cap(session, P, 0, user)
    assert active() == ["NO_CAP"]
    with transaction() as session:
        ledger.set_cap(session, P, 5_000, user)
    assert active() == []
    row = sql("SELECT * FROM automation_blockers WHERE kind = 'NO_CAP' ORDER BY id DESC").first()
    assert row.resolved_by == user


def test_negative_cap_is_refused(user):
    with transaction() as session, pytest.raises(ValueError, match="negative"):
        ledger.set_cap(session, P, -1, user)


def test_at_the_cap_rule_replies_stop_and_intake_continues(user):
    set_period(cap_micro=BOUND)
    settle(admit(), cost_micro=BOUND)
    post(wh.text("u1", "plain please"))
    flow.run_jobs("decide")
    assert decisions()[-1].handoff_reason == "BUDGET_PAUSED"
    assert open_handoff_reasons() == ["BUDGET_PAUSED"]
    assert outbound() is None
    assert sql("SELECT count(*) FROM events WHERE conversation_id = :c", c=conv().id).scalar()


@pytest.mark.parametrize(
    "values",
    [
        {"cap_micro": 0},  # a cap of 0 stops replies even without the NO_CAP row (BUD-01)
        {"cap_micro": 10_000, "settled_micro": 6_000, "reserved_micro": 4_000},
    ],
)
def test_full_budget_stops_rule_replies_without_a_blocker(user, values):
    set_period(**values)
    post(wh.text("u1", "plain please"))
    flow.run_jobs("decide")
    assert decisions()[-1].handoff_reason == "BUDGET_PAUSED"
    assert active() == []  # not latched: it clears when the reservations settle


def test_full_budget_stops_a_queued_reply_at_the_send_gate(user):
    set_period(cap_micro=10_000)
    outbound_id = queued_reply()
    set_period(settled_micro=6_000, reserved_micro=4_000)
    flow.run_jobs("send")
    row = sql("SELECT status FROM outbound_messages WHERE id = :i", i=outbound_id).scalar()
    assert row == "cancelled"
    assert open_handoff_reasons() == ["BUDGET_PAUSED"]


def test_room_left_after_reservations_lets_rule_replies_through(user):
    set_period(cap_micro=10_000, settled_micro=6_000, reserved_micro=3_999)
    queued_reply()


# --- T08: billing errors and reset ---------------------------------------------------------


@pytest.mark.parametrize("outcome", ["timeout", "invalid"])
def test_timeout_keeps_the_reservation(outcome):
    set_period(cap_micro=10 * BOUND)
    attempt_id = admit()
    assert settle(attempt_id, outcome)
    row = attempt(attempt_id)
    assert (row.state, row.cost_micro, row.settled_at) == ("uncertain", None, None)
    assert (period().reserved_micro, period().settled_micro) == (BOUND, 0)
    assert active() == []


def test_gateway_budget_rejection_pauses_every_page():
    set_period(cap_micro=10 * BOUND)
    attempt_id = admit()
    assert settle(attempt_id, "budget_rejected")
    assert attempt(attempt_id).state == "uncertain"
    assert period().reserved_micro == BOUND
    assert active() == ["BUDGET"]
    # The live key is shared, so the blocker is for every Page (BUD-08).
    assert sql("SELECT page_id FROM automation_blockers WHERE kind = 'BUDGET' "
               "AND resolved_at IS NULL").scalar() is None  # fmt: skip
    flow.add_page("p-other")
    assert admit(page_id="p-other") is None


def test_one_pages_cap_stops_only_that_page():
    """T18: each Page has its own budget (BUD-08)."""
    flow.add_page("p-other")
    set_period(cap_micro=BOUND)
    settle(admit(), cost_micro=BOUND)
    assert active() == ["BUDGET"]
    blocker = sql("SELECT page_id FROM automation_blockers WHERE kind = 'BUDGET' "
                  "AND resolved_at IS NULL").scalar()  # fmt: skip
    assert blocker == P
    assert admit() is None
    assert admit(page_id="p-other") is not None  # the other Page goes on
    with transaction() as session:
        assert blockers.paused(session, P) == "BUDGET_PAUSED"
        assert blockers.paused(session, "p-other") is None


def test_state_survives_a_restart():
    set_period(cap_micro=BOUND)
    settle(admit(), cost_micro=BOUND)
    get_engine().dispose()  # every connection is new, as after a restart
    assert active() == ["BUDGET"]
    assert period().settled_micro == BOUND
    assert admit() is None


def test_rollover_keeps_the_blocker_and_late_settlement_keeps_its_period(user):
    set_period(cap_micro=10 * BOUND)
    late = admit()
    old = period()
    with transaction() as session:
        blockers.open_blocker(session, "BUDGET", "test", page_id=P)
    # The month ends: move this period into the past.
    sql(
        "UPDATE budget_periods SET period_start = period_start - interval '100 years', "
        "period_end = period_end - interval '100 years' WHERE id = :i",
        i=old.id,
    )
    periods.budget_period_rollover()
    new = period()
    assert new.id != old.id
    assert (new.cap_micro, new.settled_micro, new.reserved_micro) == (10 * BOUND, 0, 0)
    assert active() == ["BUDGET"]  # an admin resumes explicitly (BUD-06)
    assert admit() is None

    assert settle(late, cost_micro=700)
    old_now = sql("SELECT * FROM budget_periods WHERE id = :i", i=old.id).one()
    assert (old_now.settled_micro, old_now.reserved_micro) == (700, 0)
    assert period().settled_micro == 0
    assert active() == ["BUDGET"]

    with transaction() as session:
        assert blockers.resolve_blocker(session, "BUDGET", user, P)
    assert admit() is not None


def test_rollover_does_nothing_mid_month():
    before = sql("SELECT count(*) FROM budget_periods").scalar()
    periods.budget_period_rollover()
    assert sql("SELECT count(*) FROM budget_periods").scalar() == before


def test_late_settlement_over_an_old_cap_does_not_pause():
    set_period(cap_micro=BOUND)
    late = admit()
    sql(
        "UPDATE budget_periods SET period_start = period_start - interval '100 years', "
        "period_end = period_end - interval '100 years' WHERE id = :i",
        i=period().id,
    )
    settle(late, cost_micro=BOUND)
    assert active() == []


def test_reconciliation_checks_the_key_total_against_every_page(user):
    set_period(cap_micro=10_000, settled_micro=3_000)
    flow.add_page("p-other")
    sql("UPDATE budget_periods SET settled_micro = 500 WHERE id = :i", i=period("p-other").id)
    with transaction() as session:
        assert not reconcile.record_gateway_total(session, 3_600, user, note="weekly")
        latest = reconcile.latest_total(session)
    row = sql("SELECT * FROM reconciliations ORDER BY id DESC LIMIT 1").one()
    assert (row.gateway_micro, row.local_micro, row.source, row.actor_id, row.note) == (
        3_600, 3_500, "manual", user, "weekly",
    )  # fmt: skip
    assert latest.id == row.id and row.period_start == period().period_start
    # Each Page's admission uses its own ledger: the key total is never split (BUD-08).
    set_period(cap_micro=3_000 + BOUND)
    assert admit() is not None


def test_reconciliation_releases_included_uncertain_attempts(user):
    set_period(cap_micro=10 * BOUND)
    included, pending = admit(), admit()
    settle(included, "timeout")
    settle(pending, "timeout")
    with transaction() as session:
        reconcile.record_gateway_total(session, 1_000, user, release_ids=[included, pending + 99])
    assert (attempt(included).state, attempt(pending).state) == ("released", "uncertain")
    assert period().reserved_micro == BOUND
    # A second reconciliation never releases it twice.
    with transaction() as session:
        reconcile.record_gateway_total(session, 1_000, user, release_ids=[included])
    assert period().reserved_micro == BOUND


def test_released_attempts_explain_a_higher_gateway_total(user):
    set_period(cap_micro=10_000_000)
    ids = [admit() for _ in range(300)]
    for attempt_id in ids:
        settle(attempt_id, "timeout")
    # Their real cost is in the Gateway total (up to 300 × 4,050 = 1,215,000), not in local.
    with transaction() as session:
        assert not reconcile.record_gateway_total(session, 600_000, user, release_ids=ids)
    assert active() == []
    assert period().reserved_micro == 0


def test_reconciliation_drift_pauses_for_review(user):
    set_period(cap_micro=10_000_000, settled_micro=1_000_000)
    with transaction() as session:
        assert reconcile.record_gateway_total(session, 1_600_000, user)
    assert active() == ["LEDGER_DRIFT"]
    details = sql("SELECT details FROM automation_blockers WHERE kind = 'LEDGER_DRIFT'").scalar()
    assert "1600000" in details and "1000000" in details


def test_reconciliation_never_latches_a_pages_budget(user):
    # The key total cannot be split by Page, so only drift pauses (BUD-08).
    set_period(cap_micro=1_000_000, settled_micro=900_000)
    with transaction() as session:
        assert not reconcile.record_gateway_total(session, 1_000_000, user)
    assert active() == []


def test_negative_gateway_total_is_refused(user):
    with transaction() as session, pytest.raises(ValueError, match="negative"):
        reconcile.record_gateway_total(session, -5, user)


# --- Blockers: side effects and resume ----------------------------------------------------


def queued_reply() -> int:
    post(wh.text("u1", "plain please"))
    flow.run_jobs("decide")
    row = outbound()
    assert row.status == "queued"
    return row.id


# Blocker jobs of this test: their blocker still exists (the cleanup deletes the test's).
MINE = "kind = 'blocker_handoff' AND ref_id IN (SELECT id FROM automation_blockers)"


def run_blocker_jobs() -> int:
    jobs = sql(
        f"SELECT id FROM jobs WHERE {MINE} AND status = 'pending' ORDER BY id"  # noqa: S608
    ).scalars().all()  # fmt: skip
    for job_id in jobs:
        tasks.run_job(job_id)
    return len(jobs)


@pytest.mark.parametrize(
    ("kind", "reason"),
    [("MANUAL_PAUSE", "MANUAL_PAUSE"), ("BUDGET", "BUDGET_PAUSED"), ("META_AUTH", "MANUAL_PAUSE")],
)
def test_opening_a_blocker_hands_off_queued_replies(user, kind, reason):
    outbound_id = queued_reply()
    with transaction() as session:
        assert blockers.open_blocker(session, kind, "test", user, P)
        assert not blockers.open_blocker(session, kind, "test again", page_id=P)  # one per kind
    job = sql(f"SELECT * FROM jobs WHERE {MINE}").one()  # noqa: S608
    assert (job.queue, job.status, job.conversation_id) == ("maintenance", "pending", None)
    assert run_blocker_jobs() == 1
    assert sql("SELECT status FROM jobs WHERE id = :i", i=job.id).scalar() == "done"
    assert sql("SELECT status FROM outbound_messages WHERE id = :i", i=outbound_id).scalar() == (
        "cancelled"
    )
    assert decisions()[-1].status == "handed_off"
    assert open_handoff_reasons() == [reason]
    send = sql("SELECT status FROM jobs WHERE kind = 'send' AND ref_id = :i", i=outbound_id)
    assert send.scalar() == "cancelled"
    audit = sql(
        "SELECT * FROM audit_log WHERE action = 'blocker_open' AND actor_id = :u", u=user
    ).one()
    assert (audit.actor_id, audit.details) == (user, {"kind": kind, "page": P})


def test_replies_prepared_before_the_pause_go_to_staff_even_after_resume(user):
    set_period(cap_micro=10 * BOUND)
    before = queued_reply()
    with transaction() as session:
        blockers.open_blocker(session, "MANUAL_PAUSE", "test", user)
    with transaction() as session:
        blockers.resolve_blocker(session, "MANUAL_PAUSE", user)  # every Page
    # A new turn after the resume, in another conversation, may still be answered.
    post(wh.text("u2", "plain please"))
    flow.run_jobs("decide")
    after = outbound("u2").id
    run_blocker_jobs()
    status = "SELECT status FROM outbound_messages WHERE id = :i"
    assert sql(status, i=before).scalar() == "cancelled"
    assert open_handoff_reasons() == ["MANUAL_PAUSE"]
    assert sql(status, i=after).scalar() == "queued"
    assert open_handoff_reasons("u2") == []


def test_resume_never_touches_handoffs(user):
    set_period(cap_micro=10 * BOUND)
    outbound_id = queued_reply()
    with transaction() as session:
        blockers.open_blocker(session, "MANUAL_PAUSE", "test", user)
    run_blocker_jobs()
    with transaction() as session:
        assert blockers.resolve_blocker(session, "MANUAL_PAUSE", user)
    assert active() == []
    assert open_handoff_reasons() == ["MANUAL_PAUSE"]
    assert conv().ownership == "human"
    assert sql("SELECT status FROM outbound_messages WHERE id = :i", i=outbound_id).scalar() == (
        "cancelled"
    )
    row = sql(
        "SELECT * FROM audit_log WHERE action = 'blocker_resolve' AND actor_id = :u", u=user
    ).one()
    assert (row.actor_id, row.details) == (user, {"kind": "MANUAL_PAUSE", "page": None})


@pytest.mark.parametrize("kind", ["BUDGET", "MANUAL_PAUSE"])
def test_budget_and_pause_resume_only_with_headroom(user, kind):
    set_period(cap_micro=BOUND, settled_micro=BOUND)
    sql(
        "INSERT INTO automation_blockers (kind, details, page_id) VALUES (:k, 'test', :p)",
        k=kind, p=P,
    )  # fmt: skip
    with transaction() as session, pytest.raises(blockers.CannotResolve, match="No budget"):
        blockers.resolve_blocker(session, kind, user, P)
    assert active() == [kind]
    set_period(cap_micro=BOUND + 1)
    with transaction() as session:
        assert blockers.resolve_blocker(session, kind, user, P)
    assert active() == []


def test_a_pause_for_every_page_resumes_without_headroom(user):
    # Each Page's own budget still gates it (design §26.6).
    set_period(cap_micro=BOUND, settled_micro=BOUND)
    sql("INSERT INTO automation_blockers (kind, details) VALUES ('MANUAL_PAUSE', 'test')")
    with transaction() as session:
        assert blockers.resolve_blocker(session, "MANUAL_PAUSE", user)
        assert blockers.paused(session, P) == "BUDGET_PAUSED"


def test_page_blockers_need_a_page():
    with transaction() as session, pytest.raises(ValueError, match="one Page"):
        blockers.open_blocker(session, "NO_CAP", "test")


def test_no_cap_resolves_only_with_a_cap(user):
    set_period(cap_micro=0)
    sql("INSERT INTO automation_blockers (kind, details, page_id) VALUES ('NO_CAP', 'test', :p)",
        p=P)  # fmt: skip
    with transaction() as session, pytest.raises(blockers.CannotResolve, match="cap above 0"):
        blockers.resolve_blocker(session, "NO_CAP", user, P)


@pytest.mark.parametrize("kind", ["LEDGER_DRIFT", "META_AUTH", "META_PERMISSION", "RESTORED"])
def test_other_blockers_resolve_without_headroom(user, kind):
    set_period(cap_micro=0)
    page = P if kind in blockers.PAGE_ONLY else None
    sql(
        "INSERT INTO automation_blockers (kind, details, page_id) VALUES (:k, 'test', :p)",
        k=kind, p=page,
    )  # fmt: skip
    with transaction() as session:
        assert blockers.resolve_blocker(session, kind, user, page)
        assert not blockers.resolve_blocker(session, kind, user, page)
    row = sql("SELECT * FROM automation_blockers WHERE kind = :k ORDER BY id DESC", k=kind).first()
    assert (row.resolved_by, row.resolved_at is not None) == (user, True)


def test_active_blockers_oldest_first():
    flow.add_page("p-other")
    sql(
        "INSERT INTO automation_blockers (kind, details, started_at, page_id) VALUES "
        "('META_AUTH', 'test', now() - interval '2 minutes', :p), ('BUDGET', 'test', now(), NULL),"
        "('META_PERMISSION', 'test', now() - interval '1 minute', 'p-other')",
        p=P,
    )
    with transaction() as session:
        everything = [b.kind for b in blockers.active_blockers(session)]
        assert everything == ["META_AUTH", "META_PERMISSION", "BUDGET"]
        # A Page sees its own and those for every Page, never another Page's.
        assert [b.kind for b in blockers.active_blockers(session, P)] == ["META_AUTH", "BUDGET"]
        assert blockers.active_blocker(session, P) == "META_AUTH"
        assert blockers.active_blocker(session, "p-other") == "META_PERMISSION"


def test_reply_that_left_the_queue_meanwhile_is_skipped(user, monkeypatch):
    outbound_id = queued_reply()
    with transaction() as session:
        blockers.open_blocker(session, "MANUAL_PAUSE", "test", user)
    real_lock = blockers.conversation_lock

    def staff_took_over_first(session, conversation_id, wait=False):
        sql("UPDATE outbound_messages SET status = 'cancelled' WHERE id = :i", i=outbound_id)
        return real_lock(session, conversation_id, wait)

    monkeypatch.setattr(blockers, "conversation_lock", staff_took_over_first)
    assert run_blocker_jobs() == 1
    assert decisions()[-1].status == "selected"  # left alone: no handoff from this job
    assert open_handoff_reasons() == []
