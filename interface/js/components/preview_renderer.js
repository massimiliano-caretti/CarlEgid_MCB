/**
 * Rendering of the previews shown by CarlEgid in the right panel
 * (show_to_user tool): embedded videos, web pages, result cards
 * (e.g. listings), image galleries, local files.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { imageSource } from "../utils/photo_files.js";
import { renderChart, renderTable } from "./data_views.js";
import { isSafeHttpUrl } from "../utils/markdown.js";

/** Builds the content of the panel for a preview. */
export function renderPreview(preview, client, onImageClick) {
  const builders = {
    video_embed: renderVideoEmbed,
    video_file: renderVideoFile,
    webpage: renderWebpage,
    link: renderLink,
    images: renderImages,
    cards: renderCards,
    file: renderFile,
    table: renderTable,           // interactive data views (show_data)
    chart: renderChart,
  };
  const builder = builders[preview.preview_kind] || renderLink;
  return builder(preview, client, onImageClick);
}

/** Usable URL: a file of the engine (/api/...) or http/https; everything else (javascript:, data:...) is discarded. */
function absolute(client, url) {
  if (url && url.startsWith("/api/")) return client.withToken(client.url(url));
  return isSafeHttpUrl(url) ? url : "";
}

/** What stands in for an image that cannot be shown (a raw local path, a failed load): visible, never a blank. */
function missingImage() {
  return el("div.preview-image-missing", { text: t("Image not available") });
}

/** An <img> for a preview address, or the placeholder when the address is unusable or the image fails to load. */
function previewImage(client, url, attributes) {
  const src = absolute(client, url);
  if (!src) return missingImage();
  const image = el("img", { src, loading: "lazy", referrerpolicy: "no-referrer", ...attributes });
  image.addEventListener("error", () => image.replaceWith(missingImage()));
  return image;
}

function renderVideoEmbed(preview) {
  if (!isSafeHttpUrl(preview.embed_url)) return renderLink(preview);     // javascript:, data:... never become a frame
  return el("div.preview-video", {}, [
    el("iframe", {
      src: preview.embed_url,
      allow: "autoplay; encrypted-media; picture-in-picture; fullscreen",
      allowfullscreen: true,
      referrerpolicy: "strict-origin-when-cross-origin",
      title: preview.title,
    }),
  ]);
}

function renderVideoFile(preview) {
  if (!isSafeHttpUrl(preview.video_url)) return renderLink(preview);
  return el("div.preview-video", {}, [el("video", { src: preview.video_url, controls: true, autoplay: true })]);
}

/** Web page: embedded if the site allows it, otherwise a clickable screenshot. */
function renderWebpage(preview, client, onImageClick) {
  const container = el("div.preview-webpage");
  if (preview.embeddable) {
    if (isSafeHttpUrl(preview.source_url)) {
      container.append(el("iframe", { src: preview.source_url, title: preview.title, sandbox: "allow-scripts allow-same-origin allow-popups allow-forms" }));
    }
  } else if (preview.screenshot_url) {
    const shot = el("img.preview-screenshot", { src: absolute(client, preview.screenshot_url), alt: preview.title });
    shot.addEventListener("click", () => onImageClick(shot.src));
    container.append(
      el("p.muted.preview-note", {
        text: t("The site does not allow itself to be embedded: this is how it looks. Use \"Open in the browser\" to browse it."),
      }),
      shot,
    );
  }
  return container;
}

function renderLink(preview) {
  return el("div.preview-link", {}, [
    el("p", { text: t("This content cannot be shown here.") }),
    isSafeHttpUrl(preview.source_url)
      ? el("a.button.primary", { href: preview.source_url, target: "_blank", rel: "noopener", text: t("Open in the browser") })
      : null,
  ]);
}

function renderImages(preview, client, onImageClick) {
  return el("div.preview-gallery", {}, (preview.items || []).map((item) => {
    const image = previewImage(client, item.url, { alt: item.caption || "" });
    if (image.tagName === "IMG") image.addEventListener("click", () => onImageClick(image.src));
    return el("figure", {}, [image, item.caption ? el("figcaption", { text: item.caption }) : null]);
  }));
}

/** Result cards: photo, title, price, description, source and link. A card without image (a poem, a story) shows its whole text. */
function renderCards(preview, client) {
  return el("div.preview-cards", {}, (preview.items || []).map((item) => {
    const image = item.image ? previewImage(client, item.image, { alt: "" }) : null;
    // a link to a file of the engine (a local file the tool served) opens it too
    const href = isSafeHttpUrl(item.url) ? item.url : (item.url?.startsWith("/api/") ? absolute(client, item.url) : null);
    return el("a.preview-card", { href, target: "_blank", rel: "noopener noreferrer" }, [
      image ? el("div.preview-card-image", {}, [image]) : null,
      el("div.preview-card-body", {}, [
        item.price ? el("div.preview-card-price", { text: item.price }) : null,
        el("div.preview-card-title", { text: item.title || item.url }),
        item.description
          ? el(image ? "div.preview-card-description" : "div.preview-card-text", { text: item.description })
          : null,
        el("div.preview-card-source", { text: item.source || hostname(item.url) }),
      ]),
    ]);
  }));
}

function renderFile(preview, client, onImageClick) {
  const file = preview.file;
  const url = client.fileUrl(file);
  if (file.kind === "image") {
    const image = el("img.preview-screenshot", { src: imageSource(file, client), alt: file.name });
    image.addEventListener("click", () => onImageClick(imageSource(file, client)));
    return el("div.preview-webpage", {}, [image]);
  }
  if (file.kind === "video") return el("div.preview-video", {}, [el("video", { src: url, controls: true })]);
  if (file.kind === "audio") return el("div.preview-link", {}, [el("audio", { src: url, controls: true, autoplay: true })]);
  // Sandbox without allow-same-origin: a generated HTML cannot act with the permissions of the engine
  return el("div.preview-webpage", {}, [el("iframe", { src: url, title: file.name, sandbox: "" })]);
}

function hostname(url) {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch (_) { return ""; }
}

/** URL to open in the browser for a preview (if there is one). */
export function previewExternalUrl(preview, client) {
  if (isSafeHttpUrl(preview.source_url)) return preview.source_url;
  if (preview.file) return client.fileUrl(preview.file);
  return null;
}
