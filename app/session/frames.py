"""Frames of a tab the user shared during a call, kept in its session folder.

The share page (`app/static/share/`) sends a still of the shared Chrome tab
when it changes; this is where those stills land. Claude Code reads stills,
not video, so a call keeps `frames/<seq>.webp` plus `frames.jsonl`, one line
per frame, with the frame's offset from the session's start so it can be laid
beside the transcript.

The bytes are written as received and never re-encoded. They are checked
first: size, then the declared type against the file's own magic bytes, so a
body labelled `image/webp` that is not one never reaches the disk. Every
record is flushed and fsync'd before `append` returns, the same contract
`store.py` keeps for the transcript. Frames are call content: `forget`
removes them with the rest of the session folder, and nothing here logs a
byte of them.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

FRAMES_DIRNAME = "frames"
FRAMES_INDEX_FILENAME = "frames.jsonl"
MAX_FRAME_BYTES = 2 * 1024 * 1024
FRAME_REASONS = frozenset({"first", "changed", "heartbeat"})
# A ceiling per call, so a long call with cameras on cannot fill the disk.
MAX_SESSION_FRAME_BYTES = 512 * 1024 * 1024
MAX_FRAME_EDGE = 16384
# Epoch milliseconds before the year 3000: past it, `fromtimestamp` overflows.
_MAX_CAPTURED_AT_MS = 32_503_680_000_000

_EXTENSIONS = {"image/webp": "webp", "image/jpeg": "jpg"}


class FrameRejected(ValueError):
    """A frame that is not kept. `status` is the HTTP code the server answers."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class FrameRecord:
    seq: int
    file: str
    captured_at: str
    offset_s: Optional[float]
    media_type: str
    width: int
    height: int
    bytes: int
    reason: str


def _magic_matches(data: bytes, media_type: str) -> bool:
    if media_type == "image/webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if media_type == "image/jpeg":
        return data[:3] == b"\xff\xd8\xff"
    return False


def _is_count(value: object, ceiling: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= ceiling


def _validate(data: bytes, media_type: str, width: int, height: int, captured_at_ms: int, reason: str) -> None:
    if len(data) > MAX_FRAME_BYTES:
        raise FrameRejected(413, f"frame is {len(data)} bytes, over the {MAX_FRAME_BYTES} cap")
    if media_type not in _EXTENSIONS or not _magic_matches(data, media_type):
        raise FrameRejected(415, "frame is not a WebP or JPEG image")
    if reason not in FRAME_REASONS:
        raise FrameRejected(422, "unknown frame reason")
    if not _is_count(captured_at_ms, _MAX_CAPTURED_AT_MS):
        raise FrameRejected(422, "capture time must be epoch milliseconds")
    if not (_is_count(width, MAX_FRAME_EDGE) and _is_count(height, MAX_FRAME_EDGE)) or not (width and height):
        raise FrameRejected(422, "frame width and height must be positive pixel counts")


def _existing(path: Path) -> "tuple[int, int]":
    """Frames already indexed, and their total bytes: a resumed call carries on
    numbering, and its frames count toward the cap."""
    if not path.exists():
        return 0, 0
    count = total = 0
    with open(path, "rb") as handle:
        for line in handle:
            if not line.endswith(b"\n"):
                continue
            count += 1
            try:
                total += int(json.loads(line).get("bytes", 0))
            except (ValueError, TypeError, AttributeError):
                continue
    return count, total


def _write_synced(path: Path, data: bytes, mode: str) -> None:
    with open(path, mode) as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


class FrameStore:
    """One per session folder. Thread-safe: two share pages may send at once."""

    def __init__(
        self, session_dir: Path, *, started_at: Optional[datetime], max_total_bytes: int = MAX_SESSION_FRAME_BYTES
    ) -> None:
        self._session_dir = Path(session_dir)
        self._started_at = started_at
        self._max_total_bytes = max_total_bytes
        self._lock = threading.Lock()
        self._seq, self._total_bytes = _existing(self._session_dir / FRAMES_INDEX_FILENAME)

    def append(
        self, data: bytes, *, media_type: str, width: int, height: int, captured_at_ms: int, reason: str
    ) -> FrameRecord:
        _validate(data, media_type, width, height, captured_at_ms, reason)
        captured = datetime.fromtimestamp(captured_at_ms / 1000, tz=timezone.utc)
        offset_s = (
            round(captured.timestamp() - self._started_at.timestamp(), 3) if self._started_at is not None else None
        )
        with self._lock:
            if self._total_bytes + len(data) > self._max_total_bytes:
                raise FrameRejected(507, "this call has kept as many frames as it may")
            seq = self._seq + 1
            relative = f"{FRAMES_DIRNAME}/{seq:06d}.{_EXTENSIONS[media_type]}"
            record = FrameRecord(
                seq=seq,
                file=relative,
                captured_at=captured.isoformat(timespec="milliseconds"),
                offset_s=offset_s,
                media_type=media_type,
                width=width,
                height=height,
                bytes=len(data),
                reason=reason,
            )
            (self._session_dir / FRAMES_DIRNAME).mkdir(parents=True, exist_ok=True)
            _write_synced(self._session_dir / relative, data, "wb")
            line = (json.dumps(asdict(record), ensure_ascii=False) + "\n").encode("utf-8")
            _write_synced(self._session_dir / FRAMES_INDEX_FILENAME, line, "ab")
            self._seq = seq
            self._total_bytes += len(data)
        logger.info("frame kept seq=%d bytes=%d reason=%s", seq, len(data), reason)
        return record


def session_started_at(session_dir: Path) -> Optional[datetime]:
    """The session's `started_at` from its `session.json`, or `None` when it
    cannot be read -- frames are then kept without an offset, never refused."""
    try:
        data = json.loads((Path(session_dir) / "session.json").read_text(encoding="utf-8"))
        return datetime.fromisoformat(data["started_at"])
    except (OSError, KeyError, TypeError, ValueError):
        return None
