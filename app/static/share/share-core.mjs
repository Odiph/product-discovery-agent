// share-core.mjs -- the share page's pure logic: no DOM, no timers, no network.
// The page (share.js) and its worker (share-worker.js) both import it, and
// app/tests/js/share_core.test.mjs drives it under node.
//
// A frame is kept when the shared tab's picture changed, plus one heartbeat a
// minute so a still slide is not silent. The change test runs on a small
// grayscale copy, compared against the last frame SENT: more than 2% of its
// pixels must move by more than 14 grey levels, so a cursor or a uniform
// brightness drift does not count but a new bullet on a slide does.

export const SAMPLE_MS = 2000;
export const HEARTBEAT_MS = 60000;
export const DIFF_W = 160;
export const DIFF_H = 90;
export const MAX_EDGE = 1568;
export const WEBP_QUALITY = 0.85;
export const FAIL_LIMIT = 3;

const PIXEL_DELTA = 14;
const CHANGED_SHARE = 0.02;

// The tab's picture only. Frozen so nothing on the page can add audio to it.
export const DISPLAY_MEDIA_OPTIONS = Object.freeze({
  video: Object.freeze({ displaySurface: "browser" }),
  audio: false,
  selfBrowserSurface: "exclude",
  surfaceSwitching: "include",
  monitorTypeSurfaces: "exclude",
});

export function toGray(rgba, w, h) {
  const out = new Uint8Array(w * h);
  for (let i = 0, p = 0; i < out.length; i++, p += 4) {
    out[i] = Math.round(0.299 * rgba[p] + 0.587 * rgba[p + 1] + 0.114 * rgba[p + 2]);
  }
  return out;
}

export function changed(prev, next) {
  if (prev === null) return true;
  let moved = 0;
  for (let i = 0; i < next.length; i++) {
    if (Math.abs(next[i] - prev[i]) > PIXEL_DELTA) moved++;
  }
  return moved > next.length * CHANGED_SHARE;
}

export function decide(prevGray, nextGray, msSinceLastSent) {
  if (prevGray === null) return "first";
  if (changed(prevGray, nextGray)) return "changed";
  if (msSinceLastSent >= HEARTBEAT_MS) return "heartbeat";
  return null;
}

export function fitWithin(w, h, maxEdge) {
  const scale = Math.min(1, maxEdge / Math.max(w, h));
  return { w: Math.round(w * scale), h: Math.round(h * scale) };
}

// What the call's answer to an upload means for the page.
export function uploadOutcome(status) {
  if (status === null || status === 404) return "upload-failed";
  if (status === 429) return "skipped";
  if (status >= 200 && status < 300) return "upload-ok";
  return "upload-rejected";
}

export function initialState() {
  return { status: "idle", failures: 0 };
}

export function nextState(state, event) {
  if (state.status === "ended") return state;
  switch (event) {
    case "start-ok":
      return { status: "sharing", failures: 0 };
    case "start-refused":
      return { status: "refused", failures: 0 };
    case "ended":
      return { ...state, status: "stopped" };
    case "upload-rejected":
      return { status: "rejected", failures: 0 };
    case "upload-ok":
      return { ...state, failures: 0 };
    case "upload-failed": {
      const failures = state.failures + 1;
      return { status: failures >= FAIL_LIMIT ? "ended" : state.status, failures };
    }
    default:
      return state;
  }
}
