"""Load test against the test stack (plan S18.4, REL-03, design §22).

    make stack-up && ACCEPTANCE=1 uv run python scripts/load.py [--per-minute 135] [--seconds 120]

The export's busiest minute had 45 customer messages, so the default is three times that.
Each message is a new customer's rule-matched turn, sent as a signed webhook on schedule from
a thread pool. Reports the webhook's answer time (target p95 under 1 s) and the time from
receipt to Meta accepting the reply (target p95 under 10 s, the 1.5 s debounce included).
"""

import argparse
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tests.conftest  # noqa: E402, F401  (points settings at the test stack)
from tests.acceptance.conftest import GATEWAY, SPECS, busy, post, wait  # noqa: E402
from tests.support import flow  # noqa: E402
from tests.support import webhook as wh  # noqa: E402
from tests.support.flow import PAGE, sql  # noqa: E402


def p95(values: list[float]) -> float:
    return statistics.quantiles(values, n=20)[-1] if len(values) > 1 else values[0]


def run(per_minute: int, seconds: int, ai_delay: float = 0) -> dict:
    total = max(1, per_minute * seconds // 60)
    gap = 60 / per_minute
    stamp = int(time.time())
    text = "plain please"  # a rule match: no AI call
    if ai_delay:
        # Free text the rules miss, so every turn asks the fake AI, which takes ai_delay
        # seconds and picks T_MODEL (like acceptance T03).
        text = "how do I begin with this game please"
        sql("INSERT INTO model_prices VALUES ('test-v1', 'test-model', 1000000, 4000000, "
            "now()) ON CONFLICT DO NOTHING")  # fmt: skip
        GATEWAY.reset()
        answer = {"language": "en", "suitability": "high", "choice": "T_MODEL"}
        GATEWAY.script(*[{**answer, "delay": ai_delay}] * total)

    def send(n: int) -> float:
        started = start + n * gap  # the scheduled time: a wait for a free thread counts
        response = post(wh.text(f"load-{stamp}-{n}", text))
        if response.status_code != 200:
            raise RuntimeError(f"webhook answered {response.status_code}")
        return time.monotonic() - started

    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=32) as pool:
        futures = []
        for n in range(total):
            time.sleep(max(0, start + n * gap - time.monotonic()))
            futures.append(pool.submit(send, n))
        answers = [f.result() for f in futures]
    wait(lambda: busy() == 0, timeout=300, what="the workers to finish")
    rows = sql(
        "SELECT extract(epoch FROM o.accepted_at - e.received_at) FROM outbound_messages o "
        "JOIN decisions d ON d.id = o.decision_id JOIN events e ON e.id = d.trigger_event_id "
        "JOIN conversations c ON c.id = o.conversation_id "
        "WHERE c.page_id = :p AND c.psid LIKE :like AND o.status = 'sent'",
        p=PAGE, like=f"load-{stamp}-%",
    ).scalars().all()  # fmt: skip
    replies = [float(r) for r in rows]
    stages = sql(
        "SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM "
        "d.created_at - e.received_at)), percentile_cont(0.95) WITHIN GROUP (ORDER BY "
        "extract(epoch FROM o.dispatched_at - d.created_at)), percentile_cont(0.95) WITHIN "
        "GROUP (ORDER BY extract(epoch FROM o.accepted_at - o.dispatched_at)) "
        "FROM outbound_messages o JOIN decisions d ON d.id = o.decision_id "
        "JOIN events e ON e.id = d.trigger_event_id "
        "JOIN conversations c ON c.id = o.conversation_id "
        "WHERE c.page_id = :p AND c.psid LIKE :like AND o.status = 'sent'",
        p=PAGE, like=f"load-{stamp}-%",
    ).one()  # fmt: skip
    handed = sql(
        "SELECT h.primary_reason, count(*) FROM handoffs h "
        "JOIN conversations c ON c.id = h.conversation_id "
        "WHERE c.page_id = :p AND c.psid LIKE :like GROUP BY 1",
        p=PAGE, like=f"load-{stamp}-%",
    ).all()  # fmt: skip
    return {
        "sent": total, "replied": len(replies),
        "handed_off": dict(handed) or 0,
        "webhook_p50_ms": round(statistics.median(answers) * 1000),
        "webhook_p95_ms": round(p95(answers) * 1000),
        "reply_p50_s": round(statistics.median(replies), 2) if replies else None,
        "reply_p95_s": round(p95(replies), 2) if replies else None,
        # Where the time goes, p95 seconds: to the decision (debounce and queue), to the
        # Send API call, and Meta's answer.
        "decide_p95_s": round(stages[0] or 0, 2), "queue_to_send_p95_s": round(stages[1] or 0, 2),
        "send_p95_s": round(stages[2] or 0, 2),
    }  # fmt: skip


def main() -> int:
    parser = argparse.ArgumentParser(prog="scripts/load.py")
    parser.add_argument("--per-minute", type=int, default=135)
    parser.add_argument("--seconds", type=int, default=120)
    # Seconds the fake AI takes per answer; 0 means rule replies only.
    parser.add_argument("--ai-delay", type=float, default=0)
    args = parser.parse_args()
    with flow.cleaned():
        flow.make_catalog(SPECS)
        result = run(args.per_minute, args.seconds, args.ai_delay)
    print(" ".join(f"{k}={v}" for k, v in result.items()))
    ok = (result["replied"] == result["sent"] and result["webhook_p95_ms"] < 1000
          and (result["reply_p95_s"] or 99) < 10)  # fmt: skip
    print("PASS" if ok else "FAIL: below the REL-03 targets")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
