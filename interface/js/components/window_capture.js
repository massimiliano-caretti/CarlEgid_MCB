// @ts-check
/**
 * "Capture a window": ONE still image of a window the owner picks, attached to the message box as a PNG.
 *
 * The browser's own picker (getDisplayMedia with displaySurface "window") asks which window: on Wayland this is the
 * desktop portal, the only way a page may see another window; on X11, Windows and macOS the same picker. One frame is
 * drawn on a canvas and the stream stops at once: nothing is recorded, nothing is sent until the owner sends the
 * message. It runs only on the owner's click (Camera and screen > Capture a window) or the shortcut (Ctrl+Alt+S),
 * never by itself. Without getDisplayMedia (a phone, a non-secure page) the button is hidden and the shortcut says why.
 *
 * captureWindowFile() takes its browser objects as options (tested with node and fakes).
 */

const FRAME_WAIT_MS = 1500;

/** True when this page can ask the browser for a window (secure page with getDisplayMedia). */
export function windowCaptureSupported(scope = globalThis) {
  return Boolean(scope.isSecureContext && scope.navigator?.mediaDevices?.getDisplayMedia);
}

/** File name of a capture: window_YYYYMMDD_HHMMSS.png (local time). */
export function captureFileName(date = new Date()) {
  const pad = (value) => String(value).padStart(2, "0");
  return `window_${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}_${pad(date.getHours())}${pad(date.getMinutes())}${pad(date.getSeconds())}.png`;
}

/** Waits until the video has a frame (or FRAME_WAIT_MS passed). */
function firstFrame(video) {
  if (video.videoWidth > 0) return Promise.resolve();
  return new Promise((resolve) => {
    const done = () => resolve(undefined);
    video.addEventListener("loadeddata", done, { once: true });
    setTimeout(done, FRAME_WAIT_MS);
  });
}

/**
 * Asks the browser for a window and returns it as a PNG File (null when the owner cancelled the picker).
 * @param {{ mediaDevices?: any, doc?: Document, now?: () => Date }} [options]
 * @returns {Promise<File | null>}
 */
export async function captureWindowFile({ mediaDevices = globalThis.navigator?.mediaDevices, doc = globalThis.document,
  now = () => new Date() } = {}) {
  let stream;
  try {
    stream = await mediaDevices.getDisplayMedia({
      video: { displaySurface: "window" }, audio: false,
      selfBrowserSurface: "exclude", surfaceSwitching: "exclude", monitorTypeSurfaces: "exclude",
    });
  } catch (error) {
    if (error?.name === "NotAllowedError" || error?.name === "AbortError") return null;     // the picker was closed
    throw error;
  }
  try {
    const video = /** @type {HTMLVideoElement} */ (doc.createElement("video"));
    video.muted = true;
    video.srcObject = stream;
    await video.play();
    await firstFrame(video);
    const canvas = /** @type {HTMLCanvasElement} */ (doc.createElement("canvas"));
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
    if (!blob) throw new Error("no image");
    return new File([blob], captureFileName(now()), { type: "image/png" });
  } finally {
    stream.getTracks().forEach((track) => track.stop());       // one frame: the sharing ends at once
  }
}
