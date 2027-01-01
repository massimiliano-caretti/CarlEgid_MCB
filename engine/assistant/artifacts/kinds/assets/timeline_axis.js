// The timeline's axis arithmetic (kinds/timeline.py, used by assets/timeline.js; no DOM, tested with node):
//   CarlEgidTimeAxis.scale(times)        positions along the axis in "units": years, but a stretch far longer than
//                                        the usual one between events is folded (its length grows with its log) and
//                                        listed in .breaks, so 44 BC and the 1960s fit on one readable line.
//                                        .at(t) -> units, .total, .breaks [{u0, u1}], .points, .cum
//   CarlEgidTimeAxis.ticks(sc, px, min)  [{t, u}]: round dates (months, years, decades, centuries...) at least min px
//                                        apart at px pixels a unit, only on unfolded stretches
//   CarlEgidTimeAxis.lanes(items, gap)   {lane: [index per item], count}: items [{left, right}] put in the first
//                                        row where they do not touch the one before (gap px between them)
//   CarlEgidTimeAxis.stack(xs, width, gap, hang)   {lane, left, count} for cards of `width` px whose stems stand at
//                                        xs (ascending): a card may slide left of its stem (the stem kept `hang` px
//                                        inside it), each one as far left as its row allows, so a crowded stretch
//                                        needs fewer rows than with lanes (the cards then sit on either side)
(function (root) {
  "use strict";
  var FOLD = 4;                                       // a stretch over FOLD times the usual one is folded
  var STEPS = [1 / 12, 2 / 12, 3 / 12, 6 / 12, 1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000, 10000,
               50000];

  function scale(times) {
    var points = times.filter(function (t) { return typeof t === "number" && isFinite(t); })
      .sort(function (a, b) { return a - b; })
      .filter(function (t, i, all) { return i === 0 || t !== all[i - 1]; });
    var gaps = [], cum = [0], lengths = [], breaks = [];
    for (var i = 1; i < points.length; i++) gaps.push(points[i] - points[i - 1]);
    var sorted = gaps.slice().sort(function (a, b) { return a - b; });
    var usual = sorted.length ? sorted[Math.floor(sorted.length / 2)] : 0;
    var cap = Math.max(usual * FOLD, 1 / 12);
    gaps.forEach(function (gap, index) {
      var length = gap <= cap ? gap : cap * (1 + Math.log10(gap / cap));
      lengths.push(length);
      cum.push(cum[index] + length);
      if (gap > cap) breaks.push({ u0: cum[index], u1: cum[index + 1], t0: points[index], t1: points[index + 1] });
    });
    function at(t) {
      if (!points.length) return 0;
      if (t <= points[0]) return 0;
      var last = points.length - 1;
      if (t >= points[last]) return cum[last];
      var low = 0, high = last;
      while (high - low > 1) {
        var mid = (low + high) >> 1;
        if (points[mid] <= t) low = mid; else high = mid;
      }
      return cum[low] + (t - points[low]) / gaps[low] * lengths[low];
    }
    return { at: at, total: cum[cum.length - 1], breaks: breaks, points: points, cum: cum, lengths: lengths, gaps: gaps };
  }

  function ticks(sc, px, min) {
    var step = STEPS[STEPS.length - 1];
    for (var s = 0; s < STEPS.length; s++) if (STEPS[s] * px >= min) { step = STEPS[s]; break; }
    var out = [], seen = {};
    for (var i = 0; i < sc.gaps.length; i++) {
      if (sc.gaps[i] !== sc.lengths[i]) continue;                    // a folded stretch: no ticks inside
      var first = Math.ceil(sc.points[i] / step - 1e-9), last = Math.floor(sc.points[i + 1] / step + 1e-9);
      for (var n = first; n <= last && out.length < 4000; n++) {
        var t = Math.round(n * step * 12) / 12;
        if (seen[t]) continue;
        seen[t] = true;
        out.push({ t: t, u: sc.at(t), step: step });
      }
    }
    return out;
  }

  function lanes(items, gap) {
    var ends = [], lane = [];
    items.forEach(function (item) {
      var row = 0;
      while (row < ends.length && ends[row] + gap > item.left) row += 1;
      ends[row] = item.right;
      lane.push(row);
    });
    return { lane: lane, count: ends.length };
  }

  function stack(xs, width, gap, hang) {
    var ends = [], lane = [], left = [];
    xs.forEach(function (x) {
      var low = Math.max(0, x - width + hang), high = Math.max(low, x - hang), row = 0;
      while (row < ends.length && Math.max(low, ends[row] + gap) > high) row += 1;
      var at = row < ends.length ? Math.max(low, ends[row] + gap) : low;
      ends[row] = at + width;
      lane.push(row);
      left.push(at);
    });
    return { lane: lane, left: left, count: ends.length };
  }

  root.CarlEgidTimeAxis = { scale: scale, ticks: ticks, lanes: lanes, stack: stack };
})(typeof window !== "undefined" ? window : this);
