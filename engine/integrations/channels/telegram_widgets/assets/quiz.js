// The quiz widget: one question or card at a time, the score on top. A question with one right choice is answered
// by its tap; one with several asks for "Check". After the answer the right choices are marked, a wrong pick too,
// and the explanation shows. A card shows its back on a tap. D: {q: [{t, c: [choices], a: [right indices], e} |
// {f: front, b: back}]}. Kept on the phone: where the reader is and one mark per item ("-" not yet, "1" right,
// "0" wrong, "2" a card seen).
var Q = D.q, S = ld(), P = Math.min(S.p | 0, Math.max(0, Q.length - 1)), pick = [];
var A = typeof S.a == "string" && S.a.length == Q.length ? S.a.split("") : Q.map(function () { return "-"; });
function save() { sv({ p: P, a: A.join("") }); }
function score() {
  var right = 0, total = 0;
  Q.forEach(function (q, i) { if (q.c) { total++; if (A[i] == "1") right++; } });
  return fm(L.sc, { right: right, total: total });
}
function go(p) { P = Math.max(0, Math.min(Q.length - 1, p)); pick = []; save(); draw(); }
function answer() {
  var q = Q[P], ok = q.a.length == pick.length && q.a.every(function (x) { return pick.indexOf(x) >= 0; });
  A[P] = ok ? "1" : "0";
  save();
  draw();
}
function draw() {
  clr();
  if (!Q.length) return;
  var q = Q[P], st = A[P];
  ad(R, ad(h("div", "w"), h("span", "m", fm(q.c ? L.q : L.c, { n: P + 1, total: Q.length })), h("span", "m", score())));
  if (q.c) {
    ad(R, h("b", 0, q.t), h("div", "m", q.a.length > 1 ? L.all : L.one));
    q.c.forEach(function (c, j) {
      var b = bt(c, function () {
        if (A[P] != "-") return;
        var at = pick.indexOf(j);
        if (at >= 0) pick.splice(at, 1); else pick.push(j);
        if (q.a.length < 2) answer(); else draw();
      });
      if (st != "-") {
        b.disabled = true;
        b.className = q.a.indexOf(j) >= 0 ? "k" : pick.indexOf(j) >= 0 ? "n" : "";
      } else if (pick.indexOf(j) >= 0) b.className = "s";
      ad(R, b);
    });
    if (st == "-" && q.a.length > 1) {
      var check = bt(L.ck, answer);
      check.disabled = !pick.length;
      ad(R, check);
    }
    if (st != "-") ad(R, h("b", st == "1" ? "k" : "n", st == "1" ? L.ok : L.no), q.e ? h("div", "m", q.e) : null);
  } else {
    ad(R, h("b", 0, q.f));
    ad(R, st == "2" ? h("div", "c", q.b) : bt(L.sh, function () { A[P] = "2"; save(); draw(); }));
  }
  ad(R, nav(P, Q.length, go));
  if (A.indexOf("-") < 0) ad(R, bt(L.ag, function () { A = Q.map(function () { return "-"; }); go(0); }));
}
draw();
done();
