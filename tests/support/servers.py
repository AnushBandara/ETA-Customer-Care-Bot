"""Run fake services (or any ASGI app) in a background uvicorn thread for tests.

Fixtures `fake_meta`, `fake_gateway`, and `fake_telegram` give a `FakeServer` handle. Each
server starts once per test session and is reset before every test that uses it.
"""

import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import httpx
import pytest
import uvicorn

from tests.fakes import gateway, meta, telegram


@contextmanager
def serve(app) -> Iterator[str]:
    """Serve an app on a free 127.0.0.1 port. Yields the base URL."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    config = uvicorn.Config(app, log_level="warning", lifespan="off", timeout_graceful_shutdown=1)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("test server did not start")
            time.sleep(0.01)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(5)
        sock.close()


@dataclass
class FakeServer:
    """Talks to a fake's control routes. Works the same for the Compose fakes (S18)."""

    url: str

    def _post(self, path: str, body=None) -> dict:
        response = httpx.post(f"{self.url}{path}", json=body)
        response.raise_for_status()
        return response.json()

    def script(self, *steps: dict) -> None:
        self._post("/_script", list(steps))

    def calls(self, path: str = "") -> list[dict]:
        calls = httpx.get(f"{self.url}/_calls").raise_for_status().json()
        return [c for c in calls if path in c["path"]]

    def reset(self) -> None:
        self._post("/_reset")

    def configure(self, **config) -> None:
        """Meta only: echo_url, profiles, labels."""
        self._post("/_config", config)

    def state(self) -> dict:
        """Meta only: labels, assignments, Messenger profile."""
        return httpx.get(f"{self.url}/_state").raise_for_status().json()


def _session_server(module):
    @pytest.fixture(scope="session")
    def server():
        with serve(module.create_app()) as url:
            yield FakeServer(url)

    return server


_meta_server = _session_server(meta)
_gateway_server = _session_server(gateway)
_telegram_server = _session_server(telegram)


@pytest.fixture
def fake_meta(_meta_server) -> FakeServer:
    _meta_server.reset()
    return _meta_server


@pytest.fixture
def fake_gateway(_gateway_server) -> FakeServer:
    _gateway_server.reset()
    return _gateway_server


@pytest.fixture
def fake_telegram(_telegram_server) -> FakeServer:
    _telegram_server.reset()
    return _telegram_server
