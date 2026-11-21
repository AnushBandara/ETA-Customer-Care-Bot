"""Fake Meta Graph API: Send API, profile, custom labels, Messenger profile (design §21.1).

Script shortcut: `code` (with optional `subcode`, `status`, `message`) answers with a Graph
error body, for example {"path": "/me/messages", "code": 10, "subcode": 2018278}. A bare
`status` of 400 or more (for example 500) answers with a generic Graph error.

Extra control routes:
- POST /_config {"echo_url": ..., "profiles": {psid: first_name}, "labels": [names]}
- GET /_state: labels, assignments, the last Messenger profile, and file uploads

With an echo_url, each accepted text send is followed by a signed `message_echoes` event
that carries the request's `metadata`, as Meta does (design §12.3). Requests without a
`message` (sender actions) get no message_id and no echo. Bodies must be JSON objects.
"""

import itertools

import httpx
from fastapi import BackgroundTasks, Body, FastAPI, Request
from fastapi.responses import JSONResponse

from tests.fakes.common import Fake, create_fake_app, error_status, is_object, raw_response
from tests.support import webhook


def graph_error(step: dict) -> JSONResponse | None:
    if "code" in step:
        error = {
            "message": step.get("message", "Scripted Graph error"),
            "type": "OAuthException",
            "code": step["code"],
            "fbtrace_id": "fake",
        }
        if "subcode" in step:
            error["error_subcode"] = step["subcode"]
        return JSONResponse({"error": error}, status_code=step.get("status", 400))
    if status := error_status(step):
        error = {"message": "Scripted server error", "type": "OAuthException", "code": 2}
        return JSONResponse({"error": error}, status_code=status)
    return raw_response(step)


INVALID_BODY = {"code": 100, "message": "Invalid parameter: body must be a JSON object"}


class MetaFake(Fake):
    def __init__(self, app_secret: str, app_id: str, page_id: str) -> None:
        self.app_secret, self.app_id, self.page_id = app_secret, app_id, page_id
        # Kept across resets, so mids and label ids never repeat within a test session.
        self.ids = itertools.count(1)
        super().__init__()

    def reset(self) -> None:
        super().reset()
        self.echo_url: str | None = None
        self.profiles: dict[str, str] = {}
        self.labels: dict[str, str] = {}  # label id -> name
        self.assigned: set[tuple[str, str]] = set()  # (label id, psid)
        self.messenger_profile: dict = {}
        # Page tokens an admin may paste: token -> {"id", "name"} (design §26.3).
        self.tokens: dict[str, dict] = {}
        self.subscribed: set[str] = set()  # Page ids the app is subscribed to
        self.uploads: list[dict] = []  # Attachment Upload API calls (§27.3)

    def add_label(self, name: str) -> str:
        label_id = f"label_{next(self.ids)}"
        self.labels[label_id] = name
        return label_id


async def post_signed(url: str, body: dict, secret: str) -> None:
    raw, headers = webhook.signed(body, secret)
    async with httpx.AsyncClient(timeout=5) as client:
        await client.post(url, content=raw, headers=headers)


def create_app(
    app_secret: str = webhook.TEST_APP_SECRET,
    app_id: str = webhook.TEST_APP_ID,
    page_id: str = webhook.TEST_PAGE_ID,
) -> FastAPI:
    fake = MetaFake(app_secret, app_id, page_id)
    app = create_fake_app("Fake Meta Graph API", fake)

    @app.post("/_config")
    async def config(cfg: dict = Body(...)):  # noqa: B008
        if "echo_url" in cfg:
            fake.echo_url = cfg["echo_url"]
        fake.profiles.update(cfg.get("profiles", {}))
        for name in cfg.get("labels", []):
            fake.add_label(name)
        fake.tokens.update(cfg.get("tokens", {}))
        return {"ok": True}

    @app.get("/_state")
    async def state():
        return {
            "labels": fake.labels,
            "assigned": sorted([label, psid] for label, psid in fake.assigned),
            "messenger_profile": fake.messenger_profile,
            "subscribed": sorted(fake.subscribed),
            "uploads": fake.uploads,
        }

    async def scripted(request: Request, needs_body: bool = False):
        """Record and script a call. Returns (call, error response or None)."""
        call, step = await fake.take_step(request)
        error = graph_error(step)
        if error is None and needs_body and not is_object(call):
            error = graph_error(INVALID_BODY)
        return call, error

    @app.post("/{v}/me/messages")
    async def send(request: Request, background: BackgroundTasks):
        call, error = await scripted(request, needs_body=True)
        if error:
            return error
        psid = call["body"].get("recipient", {}).get("id")
        message = call["body"].get("message")
        if message is None:  # sender_action: typing_on, mark_seen
            return {"recipient_id": psid}
        mid = f"m_sent_{next(fake.ids)}"
        # The echo comes from the Page whose token sent it (several Pages, design §26).
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        page_id = fake.tokens.get(token, {}).get("id", fake.page_id)
        if fake.echo_url and ("text" in message or "attachment" in message):
            if "text" in message:
                echo = webhook.bot_echo(
                    psid, message["text"], message.get("metadata"), app_id=fake.app_id,
                    mid=mid, page_id=page_id,
                )  # fmt: skip
            else:
                echo = webhook.bot_file_echo(
                    psid, message["attachment"].get("type"), message.get("metadata"),
                    app_id=fake.app_id, mid=mid, page_id=page_id,
                )  # fmt: skip
            event = webhook.event(echo, page_id=page_id)
            background.add_task(post_signed, fake.echo_url, event, fake.app_secret)
        return {"recipient_id": psid, "message_id": mid}

    @app.post("/{v}/{node}/message_attachments")
    async def upload(node: str, request: Request):
        """Attachment Upload API (§27.3): multipart with `message` and `filedata`."""
        call, error = await scripted(request)
        if error:
            return error
        form = await request.form()
        upload = form.get("filedata")
        attachment_id = f"att_{next(fake.ids)}"
        fake.uploads.append({
            "page": node, "message": form.get("message"), "attachment_id": attachment_id,
            "filename": getattr(upload, "filename", None),
            "content_type": getattr(upload, "content_type", None),
            "size": len(await upload.read()) if upload is not None else 0,
        })  # fmt: skip
        return {"attachment_id": attachment_id}

    @app.post("/{v}/me/messenger_profile")
    async def messenger_profile(request: Request):
        call, error = await scripted(request, needs_body=True)
        if error:
            return error
        fake.messenger_profile.update(call["body"])
        return {"result": "success"}

    @app.get("/{v}/{node}/custom_labels")
    async def list_labels(request: Request):
        _, error = await scripted(request)
        if error:
            return error
        return {"data": [{"id": i, "page_label_name": n} for i, n in fake.labels.items()]}

    @app.post("/{v}/{node}/custom_labels")
    async def create_label(request: Request):
        call, error = await scripted(request, needs_body=True)
        if error:
            return error
        return {"id": fake.add_label(call["body"].get("page_label_name", ""))}

    @app.post("/{v}/{label_id}/label")
    async def assign_label(label_id: str, request: Request):
        call, error = await scripted(request, needs_body=True)
        if error := error or unknown_label(label_id):
            return error
        fake.assigned.add((label_id, call["body"].get("user")))
        return {"success": True}

    @app.delete("/{v}/{label_id}/label")
    async def remove_label(label_id: str, request: Request):
        call, error = await scripted(request)
        if error := error or unknown_label(label_id):
            return error
        fake.assigned.discard((label_id, call["query"].get("user")))
        return {"success": True}

    @app.get("/{v}/me")
    async def me(request: Request):
        """Which Page a token belongs to. An unknown token is refused, as Meta does."""
        _, error = await scripted(request)
        if error:
            return error
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        page = fake.tokens.get(token)
        if page is None:
            return graph_error({"code": 190, "message": "Invalid OAuth access token"})
        return page

    @app.post("/{v}/{node}/subscribed_apps")
    async def subscribe(node: str, request: Request):
        _, error = await scripted(request, needs_body=True)
        if error:
            return error
        fake.subscribed.add(node)
        return {"success": True}

    @app.delete("/{v}/{node}/subscribed_apps")
    async def unsubscribe(node: str, request: Request):
        _, error = await scripted(request)
        if error:
            return error
        fake.subscribed.discard(node)
        return {"success": True}

    @app.get("/{v}/{psid}")
    async def profile(psid: str, request: Request):
        _, error = await scripted(request)
        if error:
            return error
        name = fake.profiles.get(psid)
        return {"id": psid, "first_name": name} if name else {"id": psid}

    def unknown_label(label_id: str) -> JSONResponse | None:
        if label_id in fake.labels:
            return None
        return graph_error({"code": 100, "message": "Unknown custom label"})

    return app


app = create_app()
