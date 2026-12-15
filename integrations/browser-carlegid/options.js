/**
 * Options: engine address, pairing token (from CarlEgid Settings > Integrations),
 * answer language (by default the language of the CarlEgid interface), menu items.
 */

const G = globalThis.CarlEgid;
const { message } = G;

const MENU_LABELS = {
  explain: "menuExplain", summarize: "menuSummarize", translate: "menuTranslate", ask: "menuAsk",
  describe_image: "menuDescribeImage", summarize_page: "menuSummarizeLink", summarize_tab: "menuSummarizeTab",
  annotate: "menuAnnotate",
};
const $ = (id) => document.getElementById(id);

function showResult(text, ok) {
  const result = $("result");
  result.textContent = text;
  result.className = ok ? "ok" : "error";
}

function readForm() {
  const menus = {};
  document.querySelectorAll("#menus input").forEach((input) => { menus[input.dataset.item] = input.checked; });
  return {
    engineUrl: $("engineUrl").value.trim().replace(/\/+$/, ""),
    token: $("token").value.trim(),
    interfaceUrl: $("interfaceUrl").value.trim().replace(/\/+$/, ""),
    language: $("language").value,
    sendImageData: $("sendImageData").checked,
    sendPageText: $("sendPageText").checked,
    sendScreenshot: $("sendScreenshot").checked,
    menus,
  };
}

async function start() {
  G.localizePage();
  const settings = await G.loadSettings();
  $("engineUrl").value = settings.engineUrl;
  $("token").value = settings.token;
  $("interfaceUrl").value = settings.interfaceUrl;
  $("sendImageData").checked = settings.sendImageData;
  $("sendPageText").checked = settings.sendPageText;
  $("sendScreenshot").checked = settings.sendScreenshot;

  const language = $("language");
  const automatic = document.createElement("option");
  automatic.value = "auto";
  automatic.textContent = message("optLanguageAuto");
  language.append(automatic);
  for (const [code, name] of G.LANGUAGES) {
    const option = document.createElement("option");
    option.value = code;
    option.textContent = name;
    language.append(option);
  }
  language.value = settings.language || "auto";

  for (const item of G.MENU_ITEMS) {
    const label = document.createElement("label");
    label.className = "check";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.dataset.item = item;
    input.checked = settings.menus[item] !== false;
    const text = document.createElement("span");
    text.textContent = message(MENU_LABELS[item]);
    label.append(input, text);
    $("menus").append(label);
  }

  $("form").addEventListener("submit", async (event) => {
    event.preventDefault();
    await G.saveSettings(readForm());
    showResult(message("optSaved"), true);
  });
  $("test").addEventListener("click", async () => {
    const values = readForm();
    showResult("…", true);
    try {
      const info = await (await G.engineFetch(values, "/api/browser/ping")).json();
      showResult(info.user ? message("optTestOkUser", [info.user]) : message("optTestOk"), true);
    } catch (error) {
      showResult(error.message, false);
    }
  });
}

start();
