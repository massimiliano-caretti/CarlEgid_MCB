/**
 * Security cameras (owner only): the cameras added to the cameras agent (engine/domains/everyday/cameras,
 * /api/cameras), their live view and the live sessions with an HLS output.
 *
 * - Live view: an MJPEG stream produced by ffmpeg on the engine. It stops when the dialog closes (the image is removed,
 *   the browser closes the connection, the engine kills ffmpeg) or after cameras.live_max_minutes.
 * - Video (HLS): a live session (POST /api/cameras/{id}/hls) played by the browser's own HLS player; offered only when
 *   the browser plays HLS. A session that nobody watches ends by itself; Stop or closing the dialog ends it at once.
 * - Blink: the Blink cameras are read only on request (Blink is an online service: the dialog asks first, unless the
 *   owner already allowed it in Settings); a Blink live view is a live session too, shown as HLS, or as MJPEG made from
 *   the session where the browser has no HLS player. Blink ends each live view by itself after a while.
 * Nothing is recorded. Not the user's own webcam (camera mode of the chat).
 *
 * Opened by the "/cameras" command.
 */

import { t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { askConfirm, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const HLS_TYPE = "application/vnd.apple.mpegurl";

/** Whether this browser plays an HLS playlist by itself (no player library is loaded). */
function playsHls() {
  try { return Boolean(document.createElement("video").canPlayType(HLS_TYPE)); } catch { return false; }
}

export async function openSecurityCamerasDialog(client) {
  let viewer = null;
  let session = null;                                  // the live session shown, ended with the dialog
  let countdown = null;
  const endSession = () => {
    if (!session) return;
    const id = session.id;
    session = null;
    client.request(`/api/cameras/live-sessions/${encodeURIComponent(id)}`, { method: "DELETE" }).catch(() => {});
  };
  const stop = () => {
    if (countdown) { clearInterval(countdown); countdown = null; }
    if (viewer) { viewer.removeAttribute("src"); if (viewer.load) viewer.load(); viewer.remove(); viewer = null; }
    endSession();
  };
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
  const hls = playsHls();

  const showMjpeg = (camera) => {
    stop();
    clear(screen);
    const src = client.url(`/api/cameras/${encodeURIComponent(camera.id)}/live`);
    viewer = el("img.security-camera-image", { alt: camera.name, src });
    viewer.addEventListener("error", () => showToast(t("The live view could not be opened"), { error: true }));
    screen.append(el("h3", { text: camera.name }), viewer,
      el("button.button.small", { text: t("Stop"), onclick: () => { stop(); clear(screen); } }));
  };

  const showSession = (live) => {
    stop();
    clear(screen);
    session = live;
    viewer = hls
      ? el("video.security-camera-image",
        { autoplay: true, muted: true, playsInline: true, controls: true, src: client.url(live.playlist) })
      : el("img.security-camera-image", { alt: live.camera, src: client.url(live.mjpeg) });
    viewer.addEventListener("error", () => showToast(t("The live view could not be opened"), { error: true }));
    const left = el("span.muted");
    let seconds = live.seconds_left;
    const tick = () => {
      left.textContent = t("Stops by itself in {seconds} s", { seconds: Math.max(0, seconds) });
      seconds -= 1;
    };
    tick();
    countdown = setInterval(tick, 1000);
    screen.append(el("h3", { text: live.camera }), viewer, el("div.security-camera-row", {}, [
      el("button.button.small", { text: t("Stop"), onclick: () => { stop(); clear(screen); } }), left,
    ]));
  };

  const startSession = async (button, path, body) => {
    button.disabled = true;
    const label = button.textContent;
    button.textContent = t("Starting the live view…");
    try {
      showSession(await client.request(path, { method: "POST", body }));
    } catch (error) {
      showToast(error.message || t("The live view could not be opened"), { error: true });
    } finally {
      button.disabled = false;
      button.textContent = label;
    }
  };

  if (!data.cameras.length) {
    list.append(el("p.muted",
      { text: t("No camera added yet: ask the cameras agent to add one (RTSP URL or ONVIF).") }));
  }
  for (const camera of data.cameras) {
    const usable = data.live && camera.rtsp_url;
    const live = el("button.button.small",
      { text: t("Live view"), disabled: !usable, onclick: () => showMjpeg(camera) });
    const video = hls && usable ? el("button.button.small", {
      text: t("Video (HLS)"), title: t("Video in the browser's own player; it ends when nobody watches"),
      onclick: () => startSession(video, `/api/cameras/${encodeURIComponent(camera.id)}/hls`),
    }) : null;
    list.append(el("div.security-camera-row", {}, [
      el("strong", { text: camera.name }),
      camera.place ? el("span.muted", { text: ` · ${camera.place}` }) : null,
      el("span.muted", { text: ` · ${camera.kind.toUpperCase()}${camera.ptz ? " · PTZ" : ""}` }),
      live, video,
    ]));
  }
  if (!data.live) list.append(el("p.muted", { text: t("FFmpeg is not installed: the live view needs it") }));

  for (const running of data.sessions || []) {
    list.append(el("div.security-camera-row", {}, [
      el("strong", { text: running.camera }),
      el("span.muted", { text: ` · ${t("live view running")}` }),
      el("button.button.small", { text: t("Watch"), onclick: () => showSession(running) }),
    ]));
  }
  if (data.blink && data.blink.installed) list.append(blinkSection(client, data, startSession));
  return dialog;
}

/** The Blink part: read the cameras on request (online), then start a live view of one. */
function blinkSection(client, data, startSession) {
  const box = el("div.security-camera-blink");
  box.append(el("h3", { text: "Blink" }));
  if (!data.blink.logged_in) {
    box.append(el("p.muted", { text: t("Blink is not set up: ask the cameras agent to log in") }));
    return box;
  }
  box.append(el("p.muted", { text: [
    t("A Blink live view wakes the camera and uses its battery."),
    t("Blink ends it by itself after a while (it depends on the camera and the Blink plan)."),
    t("CarlEgid stops it after {seconds} s.", { seconds: data.blink.live_max_seconds }),
  ].join(" ") }));
  let allowed = data.blink.allowed;
  const askOnline = async () => allowed || (allowed = await askConfirm(
    t("Blink is an online service (Amazon cloud): CarlEgid will contact it now. Continue?"),
    { title: "Blink", label: t("Contact Blink") }));
  const cameras = el("div.security-camera-list");
  const show = el("button.button.small", {
    text: t("Show the Blink cameras"),
    onclick: async () => {
      if (!(await askOnline())) return;
      show.disabled = true;
      try {
        const answer = await client.request("/api/cameras/blink?online_ok=true");
        clear(cameras);
        if (!answer.cameras.length) cameras.append(el("p.muted", { text: t("Blink lists no camera") }));
        for (const camera of answer.cameras) {
          const button = el("button.button.small", {
            text: t("Live view"),
            onclick: () => startSession(button, "/api/cameras/blink/live", { camera: camera.name, online_ok: true }),
          });
          cameras.append(el("div.security-camera-row", {}, [
            el("strong", { text: camera.name }),
            camera.sync_module ? el("span.muted", { text: ` · ${camera.sync_module}` }) : null,
            button,
          ]));
        }
      } catch (error) {
        showToast(error.message, { error: true });
      } finally {
        show.disabled = false;
      }
    },
  });
  const usb = el("div.security-camera-list");
  const showUsb = el("button.button.small", {
    text: t("USB clips of the sync module"),
    title: t("The clips a Sync Module 2 keeps on its USB drive"),
    onclick: async () => { if (await askOnline()) await usbClips(client, usb, showUsb); },
  });
  box.append(el("div.security-camera-row", {}, [show, showUsb]), cameras, usb);
  return box;
}

/** The USB clips of the sync modules: download one into the camera archive, delete an archived one from the drive. */
async function usbClips(client, box, button) {
  button.disabled = true;
  const act = async (action, clip, label) => {
    label.disabled = true;
    label.textContent = action === "download" ? t("Downloading…") : t("Deleting…");
    try {
      const outcome = await client.request(`/api/cameras/blink/usb-clips/${action}`,
        { method: "POST", body: { ids: [clip.id], sync_module: clip.sync_module, online_ok: true } });
      for (const problem of outcome.problems) showToast(problem, { error: true });
      if (outcome.done.length) {
        showToast(action === "download" ? t("Clip saved in the camera archive") : t("Clip deleted from the USB drive"));
      }
    } catch (error) {
      showToast(error.message, { error: true });
    }
    await usbClips(client, box, button);
  };
  try {
    const answer = await client.request("/api/cameras/blink/usb-clips?online_ok=true");
    clear(box);
    if (!answer.clips.length) box.append(el("p.muted", { text: t("No clip on the USB drive") }));
    for (const clip of answer.clips) {
      const when = clip.time ? new Date(clip.time).toLocaleString() : "";
      const action = clip.archived
        ? el("button.button.small.danger", {
          text: t("Delete from the drive"),
          onclick: async () => {
            const question = t("Delete this clip from the USB drive? Its copy stays in the camera archive.");
            const sure = await askConfirm(question, { title: "Blink", label: t("Delete"), danger: true });
            if (sure) await act("delete", clip, action);
          },
        })
        : el("button.button.small", { text: t("Download"), onclick: () => act("download", clip, action) });
      box.append(el("div.security-camera-row", {}, [
        el("strong", { text: clip.camera }),
        el("span.muted", { text: ` · ${when} · ${clip.size ?? ""}` }),
        clip.archived ? el("span.muted", { text: ` · ${t("in the archive")}` }) : null,
        action,
      ]));
    }
  } catch (error) {
    showToast(error.message, { error: true });
  } finally {
    button.disabled = false;
  }
}
