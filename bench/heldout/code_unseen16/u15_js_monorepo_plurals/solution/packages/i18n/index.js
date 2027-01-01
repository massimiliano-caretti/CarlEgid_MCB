// The shop's tiny translation helper, with plural forms.

function interpolate(text, vars, locale) {
  return text.replace(/\{(\w+)\}/g, (match, name) => {
    if (!(name in vars)) return match;
    if (name === "count" && typeof vars.count === "number") return new Intl.NumberFormat(locale).format(vars.count);
    return String(vars[name]);
  });
}

function pluralForm(forms, count, rules) {
  if (`=${count}` in forms) return forms[`=${count}`];
  const category = rules.select(count);
  return category in forms ? forms[category] : forms.other;
}

export function createTranslator(messages, locale = "en") {
  const rules = new Intl.PluralRules(locale);
  function t(key, vars = {}) {
    let message = messages[key];
    if (message === undefined) return key;
    if (typeof message === "object" && message !== null) {
      message = pluralForm(message, Number(vars.count ?? 0), rules);
    }
    return interpolate(message, vars, locale);
  }
  t.locale = locale;
  return t;
}
