// The board (kanban) widget, read only: one tab per column with its number of cards, the chosen column's cards a page
// at a time with their due date and tags. D: {c: [[title, [[text, due, [tags]]]]]}. Kept on the phone: the column.
var C = D.c, S = ld(), T = Math.max(0, Math.min(S.t | 0, C.length - 1)), N = 5, P = 0;
function day(s) {
  if (!/^\d{4}-\d\d-\d\d$/.test(s || "")) return s || "";
  try { return new Date(s + "T00:00:00Z").toLocaleDateString(undefined, { timeZone: "UTC" }); } catch (e) { return s; }
}
function draw() {
  clr();
  var tabs = h("div", "x"), cards = C[T] ? C[T][1] : [], m = pages(cards.length, N);
  C.forEach(function (c, j) {
    ad(tabs, bt(c[0] + " · " + c[1].length, function () { T = j; P = 0; sv({ t: T }); draw(); }, j == T ? "s" : 0));
  });
  ad(R, tabs);
  cards.slice(P * N, P * N + N).forEach(function (k) {
    var meta = [k[1] ? "📅 " + day(k[1]) : "", (k[2] || []).map(function (t) { return "#" + t; }).join(" ")];
    meta = meta.filter(Boolean).join(" · ");
    ad(R, ad(h("div", "c"), h("div", 0, k[0]), meta ? h("div", "m", meta) : null));
  });
  ad(R, nav(P, m, function (p) { P = p; draw(); }));
}
draw();
done();
