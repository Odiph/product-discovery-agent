// share-worker.js -- runs off the page so a hidden page is not throttled.
// Holds the newest picture of the shared tab, and every SAMPLE_MS decides
// whether to keep it (share-core.mjs). A kept frame is scaled down, encoded
// as WebP and sent to the call; the page is told whether that worked.

import {
  SAMPLE_MS, DIFF_W, DIFF_H, MAX_EDGE, WEBP_QUALITY, toGray, decide, fitWithin, uploadOutcome,
} from "./share-core.mjs";

let latest = null;
let prevGray = null;
let lastSentAt = 0;
let uploadUrl = "";
let timer = null;
let busy = false;

const small = new OffscreenCanvas(DIFF_W, DIFF_H);
const smallCtx = small.getContext("2d", { willReadFrequently: true });

function replaceLatest(frame) {
  if (latest !== null) latest.close();
  latest = frame;
}

async function pump(readable) {
  const reader = readable.getReader();
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    replaceLatest(value);
  }
}

async function upload(blob, size, capturedAt, reason) {
  try {
    const response = await fetch(uploadUrl, {
      method: "POST",
      body: blob,
      headers: {
        "Content-Type": blob.type,
        "X-Frame-Captured-At": String(capturedAt),
        "X-Frame-Reason": reason,
        "X-Frame-Width": String(size.w),
        "X-Frame-Height": String(size.h),
      },
    });
    return uploadOutcome(response.status);
  } catch {
    return uploadOutcome(null);
  }
}

async function sample() {
  if (latest === null || busy) return;
  busy = true;
  try {
    const frame = latest;
    const w = frame.displayWidth ?? frame.width;
    const h = frame.displayHeight ?? frame.height;
    smallCtx.drawImage(frame, 0, 0, DIFF_W, DIFF_H);
    const gray = toGray(smallCtx.getImageData(0, 0, DIFF_W, DIFF_H).data, DIFF_W, DIFF_H);
    const now = Date.now();
    const reason = decide(prevGray, gray, now - lastSentAt);
    if (reason === null) return;
    const size = fitWithin(w, h, MAX_EDGE);
    const big = new OffscreenCanvas(size.w, size.h);
    big.getContext("2d").drawImage(frame, 0, 0, size.w, size.h);
    const blob = await big.convertToBlob({ type: "image/webp", quality: WEBP_QUALITY });
    const outcome = await upload(blob, size, now, reason);
    if (outcome === "skipped") return;
    if (outcome === "upload-ok") {
      prevGray = gray;
      lastSentAt = now;
    }
    postMessage({ type: outcome });
  } finally {
    busy = false;
  }
}

onmessage = (e) => {
  const message = e.data;
  if (message.type === "start") {
    uploadUrl = message.uploadUrl;
    if (message.readable) pump(message.readable);
    timer = setInterval(sample, SAMPLE_MS);
  } else if (message.type === "bitmap") {
    replaceLatest(message.bitmap);
  } else if (message.type === "stop") {
    if (timer !== null) clearInterval(timer);
    timer = null;
    replaceLatest(null);
  }
};
