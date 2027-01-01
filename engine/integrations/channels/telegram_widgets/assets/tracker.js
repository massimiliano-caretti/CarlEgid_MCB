// The tracker (list / checklist) widget: how many are done with a bar, then the items a page at a time under their
// part's name; a tap on an item ticks it or unticks it, on this phone only (the AppliCE on the PC is not changed).
// D: {g: [part names], i: [[text, done 0 | 1, part index or -1]]}. Kept on the phone: the page and one "0" / "1" per
// item.
var I = D.i, G = D.g, S = ld(), N = 8, P = S.p | 0;
var X = typeof S.d == "string" && S.d.length == I.length ? S.d.split("") : I.map(function (t) { return t[1] ? "1" : "0"; });
function keep() { sv({ p: P, d: X.join("") }); }
function draw() {
  clr();
  var count = X.filter(function (x) { return x == "1"; }).length, fill = h("i"), m = pages(I.length, N), last = -2;
  fill.style.width = (I.length ? Math.round(100 * count / I.length) : 0) + "%";
  ad(R, h("div", "m", fm(L.dn, { done: count, total: I.length })), ad(h("div", "b"), fill));
  P = Math.min(P, m - 1);
  I.slice(P * N, P * N + N).forEach(function (t, k) {
    var i = P * N + k, on = X[i] == "1", row = h("div", "w c");
    if (t[2] != last && G[t[2]]) ad(R, h("div", "m", G[t[2]]));
    last = t[2];
    ad(row, h("span", on ? "d" : 0, t[0]), h("span", "k", on ? "☑" : "☐"));
    row.addEventListener("click", function () { X[i] = on ? "0" : "1"; keep(); draw(); });
    ad(R, row);
  });
  ad(R, nav(P, m, function (p) { P = p; keep(); draw(); }));
}
draw();
done();
