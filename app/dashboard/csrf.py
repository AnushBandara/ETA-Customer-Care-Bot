"""CSRF check for every request that changes something (design §16.1).

Forms send `csrf_token`; HTMX sends the `X-CSRF-Token` header through `hx-headers`.
"""

import hmac

from fastapi import HTTPException, Request

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
HEADER = "x-csrf-token"
FIELD = "csrf_token"


async def check(request: Request, expected: str) -> None:
    if request.method in SAFE_METHODS:
        return
    given = request.headers.get(HEADER)
    if given is None:
        given = (await request.form()).get(FIELD)  # cached, so the route can read it again
    if not isinstance(given, str) or not hmac.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(403, "The form expired. Reload the page and try again.")


def same_origin(request: Request) -> bool:
    """For the login form, which has no session yet: a browser always sends Origin on a
    POST, so a form posted from another site is refused."""
    origin = request.headers.get("origin")
    if origin is None:
        return True  # not a browser form post
    return origin == f"{request.url.scheme}://{request.url.netloc}"
