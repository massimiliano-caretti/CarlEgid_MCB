// The timeline widget: the events in time order, a page at a time, each with its date, category, title and text.
// Read only. D: {e: [[when, title, text, category]]}.
var E = D.e, N = 4, P = 0;
function draw() {
  clr();
  var m = pages(E.length, N);
  E.slice(P * N, P * N + N).forEach(function (e) {
    ad(R, ad(h("div", "c"), h("div", "m", e[0] + (e[3] ? " · " + e[3] : "")), h("b", 0, e[1]), e[2] ? h("div", 0, e[2]) : null));
  });
  ad(R, nav(P, m, function (p) { P = p; draw(); }));
}
draw();
done();
