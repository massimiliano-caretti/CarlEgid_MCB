// @ts-check
/**
 * The Synthetic data page's calls (engine/api/routes/system/data_builder.py, owner only), through client.request.
 * A recipe travels as `recipe` (the page's own object) or `text` (YAML).
 *
 *   catalog      GET    /api/data-builder/catalog              block kinds, recipes (the owner's, then examples)
 *   read         GET    /api/data-builder/recipes/{name}       ?example=true for a shipped example
 *   save         PUT    /api/data-builder/recipes/{name}       {recipe, overwrite}   409 when it exists
 *   remove       DELETE /api/data-builder/recipes/{name}       to CarlEgid's Trash
 *   validate     POST   /api/data-builder/validate             {recipe | text}
 *   preview      POST   /api/data-builder/preview              {recipe, rows}
 *   run          POST   /api/data-builder/runs                 {recipe, confirm: true}
 *   runs         GET    /api/data-builder/runs                 every run, whether one is active
 *   status       GET    /api/data-builder/runs/{id}
 *   stop         POST   /api/data-builder/runs/{id}/stop
 *   resume       POST   /api/data-builder/runs/{id}/resume     {confirm: true}
 */

const part = (value) => encodeURIComponent(String(value));

export const builderApi = {
  catalog: (client) => client.request("/api/data-builder/catalog"),
  read: (client, name, example = false) => client.request(`/api/data-builder/recipes/${part(name)}${example ? "?example=true" : ""}`),
  save: (client, name, recipe, overwrite = false) =>
    client.request(`/api/data-builder/recipes/${part(name)}`, { method: "PUT", body: { recipe, overwrite } }),
  remove: (client, name) => client.request(`/api/data-builder/recipes/${part(name)}`, { method: "DELETE" }),
  validate: (client, body) => client.request("/api/data-builder/validate", { method: "POST", body }),
  preview: (client, recipe, rows) => client.request("/api/data-builder/preview", { method: "POST", body: { recipe, rows } }),
  run: (client, recipe) => client.request("/api/data-builder/runs", { method: "POST", body: { recipe, confirm: true } }),
  runs: (client) => client.request("/api/data-builder/runs"),
  status: (client, id) => client.request(`/api/data-builder/runs/${part(id)}`),
  stop: (client, id) => client.request(`/api/data-builder/runs/${part(id)}/stop`, { method: "POST" }),
  resume: (client, id) => client.request(`/api/data-builder/runs/${part(id)}/resume`, { method: "POST", body: { confirm: true } }),
};

/** "45 s", "12 min", "1 h 05 min" from seconds (nothing for a missing value). */
export function seconds(value) {
  if (typeof value !== "number" || !isFinite(value) || value < 0) return "";
  if (value < 90) return `${Math.round(value)} s`;
  const minutes = Math.round(value / 60);
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")} min`;
}

/**
 * Hands a dataset folder to the Training page: opens it through its own menu entry, then fills its dataset field
 * (the input named "data", the field of finetune_run's argument) as typing would. False when the page did not open.
 * @param {string} folder @param {{timeoutMs?: number}} [options]
 */
export async function sendToTraining(folder, { timeoutMs = 5000 } = {}) {
  document.getElementById("open-training")?.click();
  const until = Date.now() + timeoutMs;
  while (Date.now() < until) {
    const page = document.getElementById("training-page");
    const input = page ? [...page.querySelectorAll("input")].find((node) => node.getAttribute("name") === "data") : null;
    if (input) {
      input.value = folder;
      if (typeof input.dispatchEvent === "function") input.dispatchEvent(new Event("input", { bubbles: true }));
      return true;
    }
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  return false;
}
