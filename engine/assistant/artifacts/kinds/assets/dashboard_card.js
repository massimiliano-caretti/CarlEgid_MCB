// The dashboard kind, a card's own menu (after dashboard.js): a small button at the top right of every chart card
// opens "Download as PNG" and "Download as CSV" (assets/dashboard_card_save.js makes them: loaded on the first use
// from the file main.dashboard[data-save] names, so a reader who never downloads pays nothing for it; the html export
// carries it inline). A KPI or a table offers the CSV only. Keys: Enter / Space / ArrowDown open it, arrows move,
// Escape closes it and gives the focus back to its button.
(function () {
  "use strict";
  var main = document.querySelector("main.dashboard"), board = window.CarlEgidDashboard, D = window.CarlEgidDashboardDraw;
  var Office = window.CarlEgidOffice;
  if (!main || !board || !D || !Office) return;
  var t = Office.t, open = null, loading = null;

  function specOf(card) {
    var index = +card.getAttribute("data-chart");
    return (board.charts || []).filter(function (c) { return c.index === index; })[0] || null;
  }
  function saver() {                                     // the PNG / CSV maker, loaded once
    if (window.CarlEgidDashboardCard) return Promise.resolve(window.CarlEgidDashboardCard);
    if (!loading) {
      loading = new Promise(function (resolve, reject) {
        var src = main.getAttribute("data-save"), script = document.createElement("script");
        if (!src) { reject(new Error("no save code")); return; }
        script.src = src;
        script.onload = function () { if (window.CarlEgidDashboardCard) resolve(window.CarlEgidDashboardCard); else reject(new Error("no save code")); };
        script.onerror = reject;
        document.head.appendChild(script);
      });
      loading.catch(function () { loading = null; });
    }
    return loading;
  }

  // ----- the menu -----------------------------------------------------------------------------------------------
  function note(menu, text) {
    var said = menu.querySelector(".card-menu-note");
    if (!said) { said = document.createElement("p"); said.className = "card-menu-note"; said.setAttribute("role", "status"); menu.appendChild(said); }
    said.textContent = text;
  }
  function save(card, kind, menu) {
    if (!Office.downloadable()) { note(menu, t(Office.NO_DOWNLOAD)); return; }
    var spec = specOf(card), failed = function () { note(menu, t("The image could not be made")); };
    if (!spec) return;
    saver().then(function (Save) {
      if (kind === "csv") { Office.download(Save.fileName(card, "csv"), Save.csv(spec), "text/csv;charset=utf-8"); close(true); return; }
      var drawn = Save.picture(card), Pic = window.CarlEgidImage;
      if (!drawn || !Pic) { failed(); return; }
      return Pic.png(drawn.text, drawn.width, drawn.height, { scale: 2 }).then(function (blob) {
        Office.download(Save.fileName(card, "png"), blob, "image/png");
        close(true);
      });
    }).catch(failed);
  }
  function close(focus) {
    if (!open) return;
    var was = open;
    open = null;
    was.menu.hidden = true;
    was.button.setAttribute("aria-expanded", "false");
    if (focus) was.button.focus();
  }
  function items(menu) { return [].slice.call(menu.querySelectorAll("[role=menuitem]")); }
  function show(card, button, menu) {
    close(false);
    open = { card: card, button: button, menu: menu };
    var said = menu.querySelector(".card-menu-note");
    if (said) said.remove();
    items(menu)[0].hidden = !card.querySelector(".chart-svg");
    menu.hidden = false;
    button.setAttribute("aria-expanded", "true");
    items(menu).filter(function (b) { return !b.hidden; })[0].focus();
  }
  function add(card) {
    if (card.querySelector(":scope > .card-menu-button")) return;
    var button = document.createElement("button"), menu = document.createElement("div");
    button.type = "button";
    button.className = "card-menu-button";
    button.textContent = "⋯";
    button.title = t("Download");
    button.setAttribute("aria-label", t("Download"));
    button.setAttribute("aria-haspopup", "menu");
    button.setAttribute("aria-expanded", "false");
    menu.className = "card-menu";
    menu.setAttribute("role", "menu");
    menu.hidden = true;
    [["png", "Download as PNG"], ["csv", "Download as CSV"]].forEach(function (pair) {
      var item = document.createElement("button");
      item.type = "button";
      item.setAttribute("role", "menuitem");
      item.setAttribute("data-save", pair[0]);
      item.textContent = t(pair[1]);
      menu.appendChild(item);
    });
    button.addEventListener("click", function () { if (open && open.menu === menu) close(true); else show(card, button, menu); });
    button.addEventListener("keydown", function (event) {
      if (event.key === "ArrowDown") { event.preventDefault(); show(card, button, menu); }
    });
    menu.addEventListener("click", function (event) {
      var item = event.target.closest("[data-save]");
      if (item) save(card, item.getAttribute("data-save"), menu);
    });
    menu.addEventListener("keydown", function (event) {
      var all = items(menu).filter(function (b) { return !b.hidden; }), at = all.indexOf(document.activeElement);
      var step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
      if (step) { event.preventDefault(); all[(at + step + all.length) % all.length].focus(); }
      else if (event.key === "Home" || event.key === "End") { event.preventDefault(); all[event.key === "Home" ? 0 : all.length - 1].focus(); }
      else if (event.key === "Escape" || event.key === "Tab") { if (event.key === "Escape") event.preventDefault(); close(event.key === "Escape"); }
    });
    card.insertBefore(menu, card.firstChild);
    card.insertBefore(button, card.firstChild);
  }
  function all() { main.querySelectorAll("figure.card[data-chart]").forEach(add); }
  document.addEventListener("pointerdown", function (event) {
    if (open && !open.menu.contains(event.target) && event.target !== open.button) close(false);
  });
  document.addEventListener("carlegid-dashboard-cards", all);
  all();
})();
