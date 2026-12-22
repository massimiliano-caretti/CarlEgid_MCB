// The shop's tiny translation helper.

function interpolate(text, vars) {
  return text.replace(/\{(\w+)\}/g, (match, name) => (name in vars ? String(vars[name]) : match));
}

export function createTranslator(messages, locale = "en") {
  function t(key, vars = {}) {
    const message = messages[key];
    if (message === undefined) return key;
    return interpolate(message, vars);
  }
  t.locale = locale;
  return t;
}
