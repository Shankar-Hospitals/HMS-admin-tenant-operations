"""HMS-R055: the browser's refresh token lives in a cookie that no script can read.

The web app asks for it with ``X-Session-Cookie: 1`` when it signs in or changes the password; the answer then carries the
short-lived access token only. Other clients of the staff API still get the refresh token in the answer.
"""
from __future__ import annotations

import uuid

from fastapi import Request, Response
from jwt import PyJWTError

from app.core.config import settings
from app.core.security import decode_token
from app.schemas.auth import TokenResponse

NAME = "hms_refresh"
PATH = "/api/v1/auth"       # sent with renewing and signing out only
ASKED = "x-session-cookie"


def _attributes(request: Request) -> dict:
    # Behind nginx the scheme is the browser's (X-Forwarded-Proto). Over plain http a secure cookie would be dropped.
    return {"path": PATH, "httponly": True, "samesite": "strict", "secure": request.url.scheme == "https"}


def asked(request: Request | None) -> bool:
    return request is not None and request.headers.get(ASKED) == "1"


def deliver(tokens: TokenResponse, request: Request, response: Response) -> TokenResponse:
    """Move the refresh token from the answer into the cookie."""
    response.set_cookie(NAME, tokens.refresh_token or "", max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400, **_attributes(request))
    response.headers["Cache-Control"] = "no-store"
    tokens.refresh_token = None
    return tokens


def forget(request: Request, response: Response) -> None:
    response.delete_cookie(NAME, **_attributes(request))


def read(request: Request | None, user_id: uuid.UUID | None) -> str | None:
    """The cookie's token, if it belongs to the person this page is signed in as: one browser has one cookie, but its
    tabs may be signed in as different people."""
    token = request.cookies.get(NAME) if request is not None and user_id is not None else None
    if not token:
        return None
    try:
        return token if decode_token(token).get("sub") == str(user_id) else None
    except PyJWTError:
        return None
