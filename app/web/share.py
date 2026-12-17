"""The share page and its frame upload, on the call's own loopback server.

During a call the user opens `/s/<token>/share`, shares ONE Chrome tab (the
Meet or Zoom tab), and the page sends a still of it when it changes
(`app/static/share/`). `POST /s/<token>/frames` is the first route on this
server that takes data IN from a page, so it is guarded like the socket and
then some:

  - the per-call token, compared in constant time (the caller's matcher);
  - a browser Origin that is this host -- REQUIRED here, unlike the socket,
    because nothing but the share page has any business posting a frame;
  - WebP or JPEG only, checked against the bytes themselves (`FrameStore`);
  - at most `MAX_FRAME_BYTES`, refused before the body is read past it;
  - at most `RATE_CAP_PER_SECOND` frames in any rolling second.

The WebSocket protocol is untouched: `ping` is still the only message a
client sends over it. Frame bytes are never logged.

Nothing is added to the session's transcript: `frames.jsonl` is the record.
An event per frame (about 30 a minute with a camera on) would flood the
rendered transcript, split every speaker turn, and fsync under the store lock
on the event loop.

Every route returns the generic 404 when the run has no `FrameStore`, so a
server built without one serves exactly what it served before.
"""

from __future__ import annotations

import collections
import logging
import time
from pathlib import Path
from typing import Callable, Optional, Sequence

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from starlette.concurrency import run_in_threadpool

from app.session.frames import MAX_FRAME_BYTES, FrameRejected, FrameStore

logger = logging.getLogger(__name__)

RATE_CAP_PER_SECOND = 5
SHARE_DIRNAME = "share"

_NOT_FOUND = PlainTextResponse("Not Found", status_code=404)
_ASSET_TYPES = {
    "share.js": "application/javascript",
    "share-worker.js": "application/javascript",
    "share-core.mjs": "text/javascript",
}


def _refuse(status: int, message: str) -> PlainTextResponse:
    return PlainTextResponse(message, status_code=status)


class _RateCap:
    """At most `limit` accepted frames in any rolling second."""

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._recent: "collections.deque[float]" = collections.deque()

    def allow(self, now: float) -> bool:
        while self._recent and now - self._recent[0] >= 1.0:
            self._recent.popleft()
        if len(self._recent) >= self._limit:
            return False
        self._recent.append(now)
        return True


async def _read_capped(request: Request, cap: int) -> Optional[bytes]:
    """The body, or `None` once it runs past `cap` bytes."""
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > cap:
        return None
    chunks: "list[bytes]" = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > cap:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _small_int(raw: Optional[str], max_digits: int) -> Optional[int]:
    """A header's plain ASCII digits as an int, or `None`. Capped in length
    before `int()`, so a 5,000-digit header costs nothing."""
    if raw is None or not raw.isascii() or not raw.isdigit() or len(raw) > max_digits:
        return None
    return int(raw)


def register_share_routes(
    app: FastAPI,
    *,
    token_matches: Callable[[str], bool],
    origin_allowed: Callable[[str, Sequence[str]], bool],
    page_policy: Callable[[Optional[str]], str],
    static_dir: Path,
    frame_store: Optional[FrameStore],
) -> None:
    """Adds the share routes to `app`. Must run before the catch-all is added."""
    if frame_store is None:
        # The catch-all only answers GET; without this a POST would get
        # Starlette's 405, which says a route lives here when none does.
        @app.post("/s/{candidate_token}/frames")
        async def no_frames(candidate_token: str) -> Response:
            return _NOT_FOUND

        return
    share_dir = static_dir / SHARE_DIRNAME
    page = (share_dir / "index.html").read_bytes()
    assets = {name: (share_dir / name).read_bytes() for name in _ASSET_TYPES}
    rate_cap = _RateCap(RATE_CAP_PER_SECOND)
    app.state.share_clock = time.monotonic

    @app.get("/s/{candidate_token}/share")
    async def get_share_page(candidate_token: str, request: Request) -> Response:
        if not token_matches(candidate_token):
            return _NOT_FOUND
        return Response(
            content=page,
            media_type="text/html",
            headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": page_policy(request.headers.get("host")) + "; worker-src 'self'",
            },
        )

    @app.get("/s/{candidate_token}/share/{asset}")
    async def get_share_asset(candidate_token: str, asset: str) -> Response:
        if not token_matches(candidate_token) or asset not in assets:
            return _NOT_FOUND
        return Response(content=assets[asset], media_type=_ASSET_TYPES[asset], headers={"Cache-Control": "no-store"})

    @app.post("/s/{candidate_token}/frames")
    async def post_frame(candidate_token: str, request: Request) -> Response:
        if not token_matches(candidate_token):
            return _NOT_FOUND
        origin = request.headers.get("origin")
        if origin is None or not origin_allowed(origin, [request.headers.get("host") or ""]):
            return _refuse(403, "frames are taken from this call's own share page only")
        captured_at_ms = _small_int(request.headers.get("x-frame-captured-at"), 15)
        width = _small_int(request.headers.get("x-frame-width"), 5)
        height = _small_int(request.headers.get("x-frame-height"), 5)
        if captured_at_ms is None or width is None or height is None:
            return _refuse(422, "X-Frame-Captured-At, X-Frame-Width and X-Frame-Height must be whole numbers")
        if not rate_cap.allow(request.app.state.share_clock()):
            return _refuse(429, "too many frames")
        data = await _read_capped(request, MAX_FRAME_BYTES)
        if data is None:
            return _refuse(413, "frame too large")
        media_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
        reason = request.headers.get("x-frame-reason") or ""
        try:
            record = await run_in_threadpool(
                frame_store.append,
                data,
                media_type=media_type,
                width=width,
                height=height,
                captured_at_ms=captured_at_ms,
                reason=reason,
            )
        except FrameRejected as exc:
            return _refuse(exc.status, str(exc))
        return JSONResponse({"seq": record.seq}, status_code=201)
