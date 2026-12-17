// share.js -- the share page. Asks Chrome to share ONE tab (the picture only),
// hands the picture to the worker, and shows where things stand. The worker
// decides which frames to keep and sends them; this file only reacts.

import { DISPLAY_MEDIA_OPTIONS, SAMPLE_MS, initialState, nextState } from "./share-core.mjs";

const STATUS_TEXT = {
  idle: "Not sharing.",
  sharing: "Sharing. Frames are being kept when the tab changes.",
  stopped: "Stopped. Share again to keep going.",
  ended: "The call has ended. Nothing more is being kept.",
  refused: "Sharing was refused or cancelled. Try again.",
  rejected: "The call stopped taking frames (it may have kept as many as it can). Share again to retry.",
};

let state = initialState();
let worker = null;
let track = null;
let grabber = null;

const button = document.getElementById("share");
const status = document.getElementById("status");

// The upload goes beside the page: /s/<token>/share -> /s/<token>/frames.
const uploadUrl = location.pathname.replace(/\/share$/, "/frames");

function apply(event) {
  state = nextState(state, event);
  status.textContent = STATUS_TEXT[state.status];
  button.disabled = state.status === "sharing" || state.status === "ended";
  if (state.status !== "sharing") stopCapture();
}

function stopCapture() {
  if (grabber !== null) clearInterval(grabber);
  grabber = null;
  if (worker !== null) {
    worker.postMessage({ type: "stop" });
    worker.terminate();
  }
  worker = null;
  if (track !== null && track.readyState === "live") track.stop();
  track = null;
}

function startWorker(videoTrack) {
  worker = new Worker("share/share-worker.js", { type: "module" });
  worker.onmessage = (e) => apply(e.data.type);
  if ("MediaStreamTrackProcessor" in window) {
    const readable = new MediaStreamTrackProcessor({ track: videoTrack }).readable;
    worker.postMessage({ type: "start", uploadUrl, readable }, [readable]);
    return;
  }
  // Older Chrome: grab a still on this page and hand it over.
  worker.postMessage({ type: "start", uploadUrl });
  const capture = new ImageCapture(videoTrack);
  grabber = setInterval(async () => {
    try {
      const bitmap = await capture.grabFrame();
      worker?.postMessage({ type: "bitmap", bitmap }, [bitmap]);
    } catch {
      // A grab can fail while the tab is mid-navigation; the next one retries.
    }
  }, SAMPLE_MS);
}

button.addEventListener("click", async () => {
  try {
    const stream = await navigator.mediaDevices.getDisplayMedia(DISPLAY_MEDIA_OPTIONS);
    track = stream.getVideoTracks()[0];
    track.addEventListener("ended", () => apply("ended"));
    apply("start-ok");
    startWorker(track);
  } catch {
    apply("start-refused");
  }
});
