"""No customer data or secret in any log line (plan S15.6, design §17.1, NAME-02).

Runs whole flows (signed webhook, decide, send) with JSON logging on at DEBUG, including
failures that log warnings, and searches every line for names, texts, PSIDs, and tokens.
"""

import io
import json
import logging

import pytest

from app import logging as app_logging
from app.jobs import tasks
from app.meta import graph as meta_graph
from tests.conftest import TEST_VERIFY_TOKEN
from tests.support import flow
from tests.support import webhook as wh
from tests.support.flow import open_handoff_reasons, outbound, post, run_jobs

NAMED, REJECTED, NO_PROFILE, UNMATCHED = (
    "2468013579112233", "1357924680135791", "9988776655443322", "5566778899001122",
)  # fmt: skip
NAME = "Nimalka"
NAMED_TEXT, PLAIN_TEXT, OTHER_TEXT = (
    "link eka ewanna", "plain please", "mage number 0771234567 wada na",
)  # fmt: skip
SPECS = {
    "T_HELLO": {
        "variants": {"si-Latn": {"text": "Hari {first_name}, link eka", "text_no_name": "Hari"}},
        "triggers": [{"phrase": NAMED_TEXT}],
    },
    "T_PLAIN": {
        "variants": {"en": {"text": "Here is the app"}},
        "triggers": [{"phrase": PLAIN_TEXT}],
    },
}


@pytest.fixture
def logs():
    root = logging.getLogger()
    level, handlers = root.level, root.handlers[:]
    buffer = io.StringIO()
    app_logging.configure(level=logging.DEBUG, stream=buffer)
    yield buffer
    root.handlers, root.level = handlers, level


@pytest.fixture
def meta(fake_meta, monkeypatch):
    monkeypatch.setattr(tasks, "publish", lambda *args: True)
    client = meta_graph.Graph(fake_meta.url, "v23.0", "test-page-token", flow.PAGE)
    monkeypatch.setattr(meta_graph, "graph", lambda page_id: client)
    with flow.cleaned():
        flow.make_catalog(SPECS)
        yield fake_meta


def test_no_customer_data_or_secret_in_any_log_line(meta, logs):
    meta.configure(profiles={NAMED: NAME, NO_PROFILE: NAME})
    post(wh.text(NAMED, NAMED_TEXT))
    run_jobs("decide", "send")
    assert outbound(NAMED).rendered_text == f"Hari {NAME}, link eka"

    # A permanent Meta rejection: a warning and a handoff.
    post(wh.text(REJECTED, PLAIN_TEXT))
    run_jobs("decide")
    meta.script({"path": "/me/messages", "code": 551})
    run_jobs("send")
    assert outbound(REJECTED).status == "failed"

    # A failed profile lookup sends the no-name version.
    meta.script({"path": f"/{NO_PROFILE}", "status": 500})
    post(wh.text(NO_PROFILE, NAMED_TEXT))
    run_jobs("decide", "send")
    assert outbound(NO_PROFILE).rendered_text == "Hari"

    # No rule matches: a silent handoff.
    post(wh.text(UNMATCHED, OTHER_TEXT))
    run_jobs("decide")
    assert open_handoff_reasons(UNMATCHED)

    output = logs.getvalue()
    events = [json.loads(line)["event"] for line in output.splitlines()]
    # The failures were logged, so the search below covers those lines too.
    assert any(e.endswith(": recipient_unavailable") for e in events)
    assert any(e.endswith(": lookup failed (http_500)") for e in events)
    assert any(e.endswith(": handoff:NO_MATCH") for e in events)
    secrets = (NAME, NAMED, REJECTED, NO_PROFILE, UNMATCHED, NAMED_TEXT, PLAIN_TEXT, OTHER_TEXT,
               "0771234567", "test-page-token", wh.TEST_APP_SECRET, TEST_VERIFY_TOKEN,
               "Here is the app", "link eka")  # fmt: skip
    for secret in secrets:
        assert secret not in output, f"{secret!r} reached the logs"
