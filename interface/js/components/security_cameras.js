/**
 * Security cameras (owner only): the cameras added to the cameras agent (engine/domains/everyday/cameras, /api/cameras) and their
 * live view, an MJPEG stream produced by ffmpeg on the engine. The stream stops when the dialog closes (the image is
 * removed, the browser closes the connection, the engine kills ffmpeg) or after cameras.live_max_minutes. Nothing is
 * recorded. Not the user's own webcam (camera mode of the chat).
 *
 * Opened by the "/cameras" command.
 */

import { t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

export async function openSecurityCamerasDialog(client) {
  let viewer = null;
  const stop = () => { if (viewer) { viewer.removeAttribute("src"); viewer.remove(); viewer = null; } };
  const dialog = openDialog({ title: t("Security cameras"), wide: true, onClose: stop });
  const list = el("div.security-camera-list");
  const screen = el("div.security-camera-live");
  dialog.body.append(list, screen);
  let data;
  try {
    data = await client.request("/api/cameras");
  } catch (error) {
    showToast(error.message, { error: true });
    return dialog;
  }
  if (!data.cameras.length) {
    list.append(el("p.muted", { text: t("No camera added yet: ask the cameras agent to add one (RTSP URL or ONVIF).") }));
    return dialog;
  }
  for (const camera of data.cameras) {
    const live = el("button.button.small", {
      text: t("Live view"), disabled: !data.live || !camera.rtsp_url,
      onclick: () => {
        stop();
        clear(screen);
        viewer = el("img.security-camera-image", { alt: camera.name, src: client.url(`/api/cameras/${encodeURIComponent(camera.id)}/live`) });
        viewer.addEventListener("error", () => showToast(t("The live view could not be opened"), { error: true }));
        screen.append(el("h3", { text: camera.name }), viewer,
          el("button.button.small", { text: t("Stop"), onclick: () => { stop(); clear(screen); } }));
      },
    });
    list.append(el("div.security-camera-row", {}, [
      el("strong", { text: camera.name }),
      camera.place ? el("span.muted", { text: ` · ${camera.place}` }) : null,
      el("span.muted", { text: ` · ${camera.kind.toUpperCase()}${camera.ptz ? " · PTZ" : ""}` }),
      live,
    ]));
  }
  if (!data.live) list.append(el("p.muted", { text: t("FFmpeg is not installed: the live view needs it") }));
  return dialog;
}
