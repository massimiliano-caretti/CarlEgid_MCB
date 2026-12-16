// The quiz's time limits (kinds/quiz.py adds this script, before assets/quiz.js, only to a timed quiz): the root's
// data-time for the whole quiz, data-each and a step's data-time for a question. The deadlines are kept with the
// progress, so a reload or another tab does not pause them; at zero the step is locked and counted as unanswered, the
// whole quiz's goes to the results. A live region says the time left at a few moments (start, 5 m, 1 m, 30 s, 10 s).
// quiz.js calls window.CarlEgidQuizTimer(api) and then clock(index) on every step shown, stop() on the results.
(function () {
  "use strict";
  window.CarlEgidQuizTimer = function (api) {
    var root = api.root, state = api.state, steps = api.steps, t = api.t;
    var timer = root.querySelector(".qz-timer");
    var speak = root.querySelector(".qz-sr");
    var WHOLE = Number(root.dataset.time) || 0, EACH = Number(root.dataset.each) || 0;
    var said = {}, ticking = 0;

    function limitOf(step) { return api.isCard(step) ? 0 : Number(step.dataset.time) || EACH; }
    function format(ms) {
      var s = Math.max(0, Math.ceil(ms / 1000)), h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
      return (h ? h + ":" + String(m).padStart(2, "0") : String(m)) + ":" + String(r).padStart(2, "0");
    }
    function announce(left, key) {
      if (!speak) return;
      var s = Math.ceil(left / 1000), moments = [300, 60, 30, 10], crossed = null;
      if (!(key in said)) crossed = s;
      else moments.forEach(function (m) { if (s <= m && said[key] > m) crossed = m; });
      said[key] = s;
      if (crossed === null || s <= 0) return;
      speak.textContent = s >= 120 ? t("{n} minutes left", { n: Math.ceil(s / 60) }) : t("{n} seconds left", { n: s });
    }
    // The deadline that applies now: the question's (started the first time it shows) or the whole quiz's, the sooner
    function clock(index) {
      if (!state.started) return;
      var step = steps[index], now = Date.now(), limit = limitOf(step), changed = false;
      if (WHOLE && !state.deadline) { state.deadline = now + WHOLE * 1000; changed = true; }
      state.ends = state.ends || {};
      if (limit && !api.answered(index) && !state.ends[index]) { state.ends[index] = now + limit * 1000; changed = true; }
      if (changed) api.save();
      tick();
      if (!ticking) ticking = setInterval(tick, 250);
    }
    function tick() {
      var now = Date.now();
      if (state.done || !state.started) { timer.hidden = true; return; }
      if (state.deadline && now >= state.deadline) { timeUp(); return; }
      var index = api.current(), step = steps[index], open = !api.answered(index);
      var own = open && state.ends && state.ends[index] ? state.ends[index] : 0;
      if (own && now >= own) { expire(index); return; }
      var end = 0, span = 0, key = "";
      if (own) { end = own; span = limitOf(step) * 1000; key = "q" + index; }
      if (state.deadline && (!end || state.deadline < end)) { end = state.deadline; span = WHOLE * 1000; key = "all"; }
      timer.hidden = !end;
      if (!end) return;
      var left = end - now;
      timer.querySelector(".qz-clock").textContent = format(left);
      timer.querySelector(".qz-fuse span").style.width = Math.max(0, Math.min(100, 100 * left / span)) + "%";
      timer.classList.toggle("qz-low", left <= Math.min(10000, span / 4));
      announce(left, key);
    }
    function expire(index) {                          // a question's time is up: locked, counted as unanswered
      var step = steps[index];
      state.marks[index] = Object.assign(api.kept(step, index), { ok: false, timeout: true });
      if (speak) speak.textContent = t("Time is up");
      api.paint(step, index);
      api.label();
      tick();
      api.save();
      api.go.focus({ preventScroll: true });
    }
    function timeUp() {                               // the whole quiz's time is up: the results
      api.order().forEach(function (index) {
        if (api.answered(index)) return;
        state.marks[index] = api.isCard(steps[index]) ? { flipped: true, known: false, timeout: true } : { ok: false, timeout: true };
      });
      state.timeout = true;
      if (speak) speak.textContent = t("Time is up");
      api.finish();
    }
    return { clock: clock, stop: function () { timer.hidden = true; } };
  };
})();
