// The dates a timeline reads, for its editor (assets/timeline_edit.js): the same reading as kinds/timeline_dates.py
// (a year, a month, a day, BCE, a period, a century, a decade, "c." for an approximate date, in the interface
// languages), so the editor checks a date as it is typed and draws it where the page will. A test compares the two.
//   CarlEgidDates.when(text)  {start, end or null, approx} or null; start / end are {y, m, d} (m, d null when absent)
//   CarlEgidDates.key(point)  [y, m or 0, d or 0]          CarlEgidDates.value(point)   a number for the axis
(function (root) {
  "use strict";
  var MONTHS = {};
  ["gennaio january janvier enero janeiro januar januari jan gen ene",
   "febbraio february février fevrier febrero fevereiro februar februari feb fév fev",
   "marzo march mars marzo março marco märz maart mar mär mrt",
   "aprile april avril abril april apr avr abr",
   "maggio may mai mayo maio mei mag",
   "giugno june juin junio junho juni jun giu",
   "luglio july juillet julio julho juli jul lug juil",
   "agosto august août aout agosto augustus ago aug aoû",
   "settembre september septembre septiembre setembro sept set sep",
   "ottobre october octobre octubre outubro oktober okt oct ott out",
   "novembre november noviembre novembro nov",
   "dicembre december décembre decembre diciembre dezembro dezember dic dec déc dez"].forEach(function (names, i) {
    names.split(" ").forEach(function (name) { if (!(name in MONTHS)) MONTHS[name] = i + 1; });
  });
  var B = "(?<![\\p{L}\\p{N}_])", A = "(?![\\p{L}\\p{N}_])";
  var BCE = new RegExp("(?:" + B + "(?:a\\.\\s?c\\.|a\\.?c" + A + "|b\\.?\\s?c\\.?\\s?e?\\.?|bce|av\\.?\\s?j\\.?-?\\s?c\\.?|v\\.\\s?chr\\.?|" +
                       "p\\.?\\s?n\\.?\\s?e\\.?|f\\.?\\s?kr\\.?|π\\.?\\s?χ\\.?)" + A + "|до\\s+н\\.?\\s?э\\.?|до\\s+н\\.?\\s?е\\.?|公元前|紀元前|기원전)", "iu");
  var CE = new RegExp("(?:" + B + "(?:d\\.\\s?c\\.|d\\.?c" + A + "|a\\.?\\s?d\\.?|ce|ap\\.?\\s?j\\.?-?\\s?c\\.?|n\\.\\s?chr\\.?|n\\.?\\s?e\\.?|" +
                      "e\\.?\\s?kr\\.?|μ\\.?\\s?χ\\.?)" + A + "|н\\.?\\s?э\\.?|公元|西暦)", "iu");
  var APPROX = /^(?:c\.|ca\.?|circa|about|around|approx\.?|vers|hacia|um|ok\.|около|約|约|~|≈)\s*/iu;
  var RANGE = /\s*(?:–|—|→|->|\.\.|\s-\s|\s(?:to|until|al|a|au|à|bis|até|hasta|tot|till|do|až|ig|έως|по|до)\s)\s*/iu;
  var FROM = /^(?:from|dal|dall'|dalla|da|du|de|del|desde|von|van|vanaf|från|od|от|з|από)\s+/iu;
  var APPROX_AFTER = /\s+(?:circa|ca\.?|c\.|approx\.?|ungefähr|environ)$/iu;
  var FILLERS = { de: 1, del: 1, di: 1, of: 1, the: 1, le: 1, la: 1, der: 1, den: 1, el: 1, em: 1, im: 1, en: 1, il: 1, lo: 1, "do": 1, da: 1 };
  var ROMAN = /^[ivxlc]+$/i;
  var CENTURY = /^(?:(\d{1,2})(?:st|nd|rd|th|°|º|e|er|ème|\.)?|([ivxlc]+))\s*(?:secolo|sec\.?|century|siècle|siecle|siglo|século|seculo|jahrhundert|jh\.?|eeuw|wiek|století|század|århundradet|век)$|^(?:secolo|sec\.?|siglo|século|seculo|siècle)\s+([ivxlc]+|\d{1,2})$/iu;
  var DECADE = /^(?:(\d{3})0s|(\d{3})0er(?: jahre)?|anni\s*'?(\d)0|the\s*'?(\d)0s|années\s*(\d{3}0|\d0))$/iu;

  function roman(text) {
    var values = { i: 1, v: 5, x: 10, l: 50, c: 100 }, total = 0, low = text.toLowerCase();
    for (var i = 0; i < low.length; i++) {
      var v = values[low[i]];
      total += i + 1 < low.length && values[low[i + 1]] > v ? -v : v;
    }
    return total;
  }
  function point(y, m, d) {
    if ((m !== null && (m < 1 || m > 12)) || (d !== null && (d < 1 || d > 31)) || Math.abs(y) > 100000) return null;
    return { y: y, m: m, d: d };
  }
  function strip(text) { return text.replace(/^[ ,.;]+|[ ,.;]+$/g, ""); }
  function single(text, bce) {
    text = strip(text).toLowerCase();
    var sign = bce ? -1 : 1, found = /^(-?\d{1,5})(?:-(\d{1,2})(?:-(\d{1,2}))?)?$/.exec(text);
    if (found) {
      var year = Number(found[1]);
      return point(bce ? -Math.abs(year) : year, found[2] ? Number(found[2]) : null, found[3] ? Number(found[3]) : null);
    }
    found = /^(\d{1,2})[/.](\d{1,2})[/.](\d{1,5})$/.exec(text);
    if (found) {
      var first = Number(found[1]), second = Number(found[2]);
      var swap = second > 12 && 12 >= first;
      return point(sign * Number(found[3]), swap ? first : second, swap ? second : first);
    }
    found = /^(\d{1,2})[/.](\d{3,5})$/.exec(text);
    if (found) return point(sign * Number(found[2]), Number(found[1]), null);
    var words = text.match(/[\p{L}\p{M}]+\.?|\d+/gu) || [];
    var month = null, numbers = [], others = [];
    words.forEach(function (word) {
      var bare = word.replace(/\.$/, "");
      if (/^\d+$/.test(word)) numbers.push(Number(word));
      else if (bare in MONTHS) { if (month === null) month = MONTHS[bare]; }
      else if (!FILLERS[word]) others.push(word);
    });
    if (month && numbers.length && !others.length && numbers.length <= 2) {
      var y = numbers.length === 2 ? Math.max(numbers[0], numbers[1]) : numbers[0];
      var d = numbers.length === 2 ? Math.min(numbers[0], numbers[1]) : null;
      if (numbers.length === 1 && y <= 31 && !/\d{3,}/.test(text)) return null;
      return point(sign * y, month, d);
    }
    return null;
  }
  function special(text, bce) {
    var found = CENTURY.exec(strip(text));
    if (found) {
      var given = found[1] || found[2] || found[3];
      var n = /^\d+$/.test(given) ? Number(given) : ROMAN.test(given) ? roman(given) : 0;
      if (n < 1 || n > 40) return null;
      if (bce) return [{ y: -n * 100, m: null, d: null }, { y: -(n - 1) * 100 - 1, m: null, d: null }];
      return [{ y: (n - 1) * 100 + 1, m: null, d: null }, { y: n * 100, m: null, d: null }];
    }
    found = DECADE.exec(strip(text));
    if (found) {
      var part = found.slice(1).filter(Boolean)[0];
      var start = part.length === 3 ? Number(part) * 10 : part.length === 4 ? Number(part) : 1900 + Number(part) * 10;
      return [{ y: start, m: null, d: null }, { y: start + 9, m: null, d: null }];
    }
    return null;
  }
  function key(p) { return [p.y, p.m || 0, p.d || 0]; }
  function before(a, b) { var x = key(a), y = key(b); return x[0] !== y[0] ? x[0] < y[0] : x[1] !== y[1] ? x[1] < y[1] : x[2] < y[2]; }
  function same(a, b) { return a.y === b.y && a.m === b.m && a.d === b.d; }
  function when(text) {
    var raw = String(text || "").replace(/ /g, " ").split(/\s+/).filter(Boolean).join(" ");
    if (!raw || raw.length > 60) return null;
    raw = raw.replace(/−/g, "-");
    var approx = APPROX.test(raw) || APPROX_AFTER.test(raw);
    raw = raw.replace(APPROX, "").replace(APPROX_AFTER, "").replace(FROM, "");
    raw = raw.replace(/^(\d{3,4})\/(\d{3,4})$/, "$1 – $2");
    raw = raw.replace(/^(公元前|紀元前|기원전)\s*(\d+)\s*[年년]?$/, "$2 bc").replace(/^(\d{1,5})\s*[年년]$/, "$1");
    var found = /^(-?\d{3,4})-(\d{2}|\d{4})$/.exec(raw);
    if (found && (found[2].length === 4 || Number(found[2]) > 12)) {
      var first = found[1], second = found[2];
      if (second.length === 2 && Number(second) <= Number(first.slice(-2))) return null;
      raw = first + " – " + (second.length === 2 ? first.slice(0, first.length - 2) + second : second);
    }
    var at = RANGE.exec(raw), parts = at ? [raw.slice(0, at.index), raw.slice(at.index + at[0].length)] : [raw];
    var bceAll = BCE.test(parts[parts.length - 1]), points = [];
    for (var i = 0; i < parts.length; i++) {
      var part = parts[i], bce = BCE.test(part) || (bceAll && parts.length === 2 && !CE.test(part));
      var clean = part.replace(new RegExp(BCE.source, "giu"), "").replace(new RegExp(CE.source, "giu"), "").trim().replace(APPROX, "");
      var extra = special(clean, bce);
      if (extra && parts.length === 1) return { start: extra[0], end: extra[1], approx: approx };
      if (extra) { points.push(points.length ? extra[1] : extra[0]); continue; }
      var p = single(clean, bce);
      if (!p) return null;
      points.push(p);
    }
    if (points.length === 2) {
      var s = points[0], e = points[1];
      if (before(e, s)) { s = points[1]; e = points[0]; }
      return { start: s, end: same(s, e) ? null : e, approx: approx };
    }
    return { start: points[0], end: null, approx: approx };
  }
  function value(p) { return p.y + ((p.m || 1) - 1) / 12 + ((p.d || 1) - 1) / 372; }
  root.CarlEgidDates = { when: when, key: key, value: value, before: before };
})(window);
