// The notebook kind (CodiCEBook), widgets: the core controls of ipywidgets drawn by this page's own code, on the
// kinds' tokens (light and dark), never a Jupyter page pasted inside it. notebook_widgets.js keeps the models and the
// comms; each drawer here gets a view context and returns {node, update}: update() draws the model's state again in
// place (the element kept, so a slider being dragged keeps the pointer and the focus).
//
//   CodiCEBookControls.draw(view)   view: {model, state, set(patch, now), custom(content), child(id), live()}
//   CodiCEBookControls.known(name)  a view name this page draws
// Text of a Label, a description, an option is always text; an HTML widget's value goes through DOMPurify.
(function (root) {
  "use strict";
  var R = root.CodiCEBookRender;
  if (!R) return;
  var named = 0;

  function el(tag, cls, text) { return R.el(tag, cls, text); }
  function number(value, fallback) { var n = Number(value); return isFinite(n) ? n : fallback; }
  function decimals(format, step) {
    var found = /\.(\d+)[ef%]?$/.exec(String(format || ""));
    if (found) return Math.min(12, +found[1]);
    var text = String(step || ""), at = text.indexOf(".");
    return at < 0 ? 0 : Math.min(12, text.length - at - 1);
  }
  function readout(value, state, integer) {
    if (integer) return String(Math.round(value));
    return Number(value).toFixed(decimals(state.readout_format || ".2f", state.step));
  }

  // the description on the left of a control, as Jupyter draws it (its width from the style, its text as text)
  function described(view, control, cls) {
    var row = el("div", "nb-w nb-w-row " + (cls || "")), label = el("label", "nb-w-desc");
    var id = "nbw-" + (++named);
    control.id = control.id || id;
    label.htmlFor = control.id;
    row.appendChild(label);
    row.appendChild(control);
    return { row: row, label: label };
  }
  function describe(view, label) {
    var state = view.state, style = view.style();
    if (state.description_allow_html) label.innerHTML = R.sanitize(String(state.description || ""));
    else label.textContent = String(state.description || "");
    label.hidden = !state.description;
    if (style.description_width) label.style.width = String(style.description_width);
  }
  function common(view, node, control) {
    var state = view.state;
    if (control) control.disabled = !!state.disabled || !view.live();
    node.title = state.tooltip ? String(state.tooltip) : (state.description_tooltip ? String(state.description_tooltip) : "");
  }

  // ----- sliders: Int, Float, FloatLog, SelectionSlider ---------------------------------------------------------
  function slider(view) {
    var input = document.createElement("input"), out = el("output", "nb-w-readout");
    input.type = "range";
    var parts = described(view, input, "nb-w-slider"), name = view.model.view;
    var log = name === "FloatLogSliderView", choice = name === "SelectionSliderView", integer = name === "IntSliderView" || choice;
    parts.row.appendChild(out);
    function toValue(position) {
      var base = number(view.state.base, 10);
      return log ? Math.pow(base, position) : integer ? Math.round(position) : position;
    }
    function shown(value) {
      if (choice) return String((view.state._options_labels || [])[value] || "");
      return readout(value, view.state, integer);
    }
    function send(now) {
      var value = toValue(Number(input.value));
      out.textContent = shown(value);
      view.set(choice ? { index: value } : { value: value }, now);
    }
    input.addEventListener("input", function () { if (view.state.continuous_update !== false) send(false); else out.textContent = shown(toValue(Number(input.value))); });
    input.addEventListener("change", function () { send(true); });
    function update() {
      var state = view.state;
      var low = choice ? 0 : number(state.min, 0), high = choice ? Math.max(0, (state._options_labels || []).length - 1) : number(state.max, 100);
      input.min = String(low);
      input.max = String(high);
      input.step = choice ? "1" : String(number(state.step, integer ? 1 : 0.1));
      var value = choice ? number(state.index, 0) : number(state.value, low);
      var position = log ? Math.log(Math.max(value, 1e-300)) / Math.log(number(state.base, 10)) : value;
      if (document.activeElement !== input || Number(input.value) !== position) input.value = String(position);
      out.textContent = shown(value);
      out.hidden = state.readout === false;
      parts.row.classList.toggle("is-vertical", state.orientation === "vertical");
      describe(view, parts.label);
      common(view, parts.row, input);
    }
    return { node: parts.row, update: update };
  }

  // ----- numbers and text -------------------------------------------------------------------------------------
  function numeric(view) {
    var input = document.createElement("input"), integer = view.model.view === "IntTextView";
    input.type = "number";
    input.className = "nb-w-input";
    var parts = described(view, input, "nb-w-number");
    function send() {
      var value = number(input.value, number(view.state.value, 0)), state = view.state;
      if (integer) value = Math.round(value);
      if (state.min !== undefined && state.min !== null) value = Math.max(number(state.min, value), value);
      if (state.max !== undefined && state.max !== null) value = Math.min(number(state.max, value), value);
      input.value = String(value);
      view.set({ value: value }, true);
    }
    input.addEventListener("change", send);
    input.addEventListener("input", function () { if (view.state.continuous_update) send(); });
    input.addEventListener("keydown", function (event) { if (event.key === "Enter") send(); });
    function update() {
      var state = view.state;
      input.step = String(state.step === null || state.step === undefined ? (integer ? 1 : "any") : state.step);
      if (state.min !== undefined && state.min !== null) input.min = String(state.min);
      if (state.max !== undefined && state.max !== null) input.max = String(state.max);
      if (document.activeElement !== input) input.value = String(number(state.value, 0));
      describe(view, parts.label);
      common(view, parts.row, input);
    }
    return { node: parts.row, update: update };
  }

  function text(view) {
    var area = view.model.view === "TextareaView";
    var input = document.createElement(area ? "textarea" : "input");
    if (!area) input.type = view.model.view === "PasswordView" ? "password" : "text";
    input.className = "nb-w-input";
    var parts = described(view, input, area ? "nb-w-textarea" : "nb-w-text");
    input.addEventListener("input", function () { if (view.state.continuous_update !== false) view.set({ value: input.value }, false); });
    input.addEventListener("change", function () { view.set({ value: input.value }, true); });
    input.addEventListener("keydown", function (event) {
      if (event.key !== "Enter" || area) return;
      view.set({ value: input.value }, true);
      view.custom({ event: "submit" });
    });
    function update() {
      var state = view.state;
      if (document.activeElement !== input && input.value !== String(state.value || "")) input.value = String(state.value || "");
      input.placeholder = String(state.placeholder || "");
      if (area && state.rows) input.rows = number(state.rows, 3);
      describe(view, parts.label);
      common(view, parts.row, input);
    }
    return { node: parts.row, update: update };
  }

  // ----- booleans ---------------------------------------------------------------------------------------------
  function checkbox(view) {
    var row = el("label", "nb-w nb-w-check"), input = document.createElement("input"), words = el("span", "nb-w-check-text");
    input.type = "checkbox";
    row.appendChild(input);
    row.appendChild(words);
    input.addEventListener("change", function () { view.set({ value: input.checked }, true); });
    function update() {
      input.checked = !!view.state.value;
      words.textContent = String(view.state.description || "");
      row.classList.toggle("is-indented", view.state.indent !== false);
      common(view, row, input);
    }
    return { node: row, update: update };
  }

  function styled(node, state) {
    ["primary", "success", "info", "warning", "danger"].forEach(function (name) {
      node.classList.toggle("is-" + name, state.button_style === name || state.bar_style === name);
    });
  }
  function toggle(view) {
    var button = el("button", "nb-w nb-w-button nb-w-toggle");
    button.type = "button";
    button.addEventListener("click", function () { view.set({ value: !view.state.value }, true); update(); });
    function update() {
      button.textContent = String(view.state.description || "");
      button.setAttribute("aria-pressed", view.state.value ? "true" : "false");
      styled(button, view.state);
      common(view, button, button);
    }
    return { node: button, update: update };
  }

  // ----- selections: the options' labels, the chosen index -------------------------------------------------------
  function choices(view) {
    var kind = view.model.view, group = el("div", "nb-w-choices"), select = null;
    var parts = null, name = "nbw-group-" + (++named);
    if (kind === "DropdownView" || kind === "SelectView") {
      select = document.createElement("select");
      select.className = "nb-w-input";
      select.addEventListener("change", function () { view.set({ index: select.value === "" ? null : Number(select.value) }, true); });
      parts = described(view, select, "nb-w-select");
    } else {
      group.setAttribute("role", kind === "RadioButtonsView" ? "radiogroup" : "group");
      parts = described(view, group, kind === "RadioButtonsView" ? "nb-w-radios" : "nb-w-toggles");
    }
    var drawn = "";
    function update() {
      var state = view.state, labels = (state._options_labels || []).map(String), index = state.index;
      var shape = JSON.stringify(labels);
      if (select) {
        if (shape !== drawn) {
          select.textContent = "";
          if (kind === "DropdownView") select.appendChild(el("option", "", "")).value = "";
          labels.forEach(function (label, at) { var option = el("option", "", label); option.value = String(at); select.appendChild(option); });
          drawn = shape;
        }
        if (kind === "SelectView") select.size = Math.max(2, number(state.rows, 5));
        select.value = index === null || index === undefined ? "" : String(index);
      } else {
        if (shape !== drawn) {
          group.textContent = "";
          labels.forEach(function (label, at) {
            if (kind === "RadioButtonsView") {
              var item = el("label", "nb-w-radio"), input = document.createElement("input");
              input.type = "radio";
              input.name = name;
              input.value = String(at);
              input.addEventListener("change", function () { if (input.checked) view.set({ index: at }, true); });
              item.appendChild(input);
              item.appendChild(el("span", "", label));
              group.appendChild(item);
            } else {
              var button = el("button", "nb-w-button", label);
              button.type = "button";
              button.addEventListener("click", function () { view.set({ index: at }, true); update(); });
              group.appendChild(button);
            }
          });
          drawn = shape;
        }
        Array.prototype.forEach.call(group.children, function (child, at) {
          var control = child.tagName === "BUTTON" ? child : child.querySelector("input");
          if (child.tagName === "BUTTON") { child.setAttribute("aria-pressed", at === index ? "true" : "false"); styled(child, state); }
          else control.checked = at === index;
          control.disabled = !!state.disabled || !view.live();
        });
      }
      describe(view, parts.label);
      common(view, parts.row, select);
    }
    return { node: parts.row, update: update };
  }

  // ----- a button: its click goes to the kernel as Jupyter sends it ------------------------------------------------
  function button(view) {
    var node = el("button", "nb-w nb-w-button");
    node.type = "button";
    node.addEventListener("click", function () { view.custom({ event: "click" }); });
    function update() {
      node.textContent = String(view.state.description || "");
      node.setAttribute("aria-label", String(view.state.description || view.state.tooltip || ""));
      styled(node, view.state);
      if (view.style().button_color) node.style.background = String(view.style().button_color);
      common(view, node, node);
    }
    return { node: node, update: update };
  }

  // ----- text that only shows -----------------------------------------------------------------------------------
  function label(view) {
    var html = view.model.view !== "LabelView";
    var value = el("div", html ? "nb-w-html" : "nb-w-label");
    var parts = described(view, value, "nb-w-show");
    function update() {
      if (html) value.innerHTML = R.sanitize(String(view.state.value || ""));
      else value.textContent = String(view.state.value || "");
      describe(view, parts.label);
      common(view, parts.row, null);
    }
    return { node: parts.row, update: update };
  }

  function progress(view) {
    var track = el("div", "nb-w-track"), fill = el("div", "nb-w-fill");
    track.setAttribute("role", "progressbar");
    track.appendChild(fill);
    var parts = described(view, track, "nb-w-progress");
    function update() {
      var state = view.state, low = number(state.min, 0), high = number(state.max, 100), value = number(state.value, low);
      var share = high > low ? Math.max(0, Math.min(1, (value - low) / (high - low))) : 0;
      fill.style.width = (share * 100).toFixed(2) + "%";
      track.setAttribute("aria-valuemin", String(low));
      track.setAttribute("aria-valuemax", String(high));
      track.setAttribute("aria-valuenow", String(value));
      styled(fill, state);
      if (view.style().bar_color) fill.style.background = String(view.style().bar_color);
      describe(view, parts.label);
      common(view, parts.row, null);
    }
    return { node: parts.row, update: update };
  }

  function image(view) {
    var img = el("img", "nb-w nb-w-image");
    img.alt = "";
    function update() {
      var state = view.state, data = view.buffer(["value"]), format = String(state.format || "png").replace(/[^\w.+-]/g, "");
      if (data && format !== "url") img.src = "data:image/" + (format === "svg" ? "svg+xml" : format) + ";base64," + data;
      if (state.width) img.style.width = /^\d+$/.test(String(state.width)) ? state.width + "px" : String(state.width);
      if (state.height) img.style.height = /^\d+$/.test(String(state.height)) ? state.height + "px" : String(state.height);
    }
    return { node: img, update: update };
  }

  // ----- the layout boxes and Output: other views inside ------------------------------------------------------------
  function box(view) {
    var kind = view.model.view, node = el("div", "nb-w nb-w-box " + (kind === "HBoxView" ? "is-row" : kind === "VBoxView" ? "is-column" : kind === "GridBoxView" ? "is-grid" : "is-row"));
    var drawn = "";
    function update() {
      var children = (view.state.children || []).map(String), shape = JSON.stringify(children);
      if (shape !== drawn) {
        node.textContent = "";
        children.forEach(function (ref) { var child = view.child(ref); if (child) node.appendChild(child); });
        drawn = shape;
      }
    }
    return { node: node, update: update };
  }

  function output(view) {
    var node = el("div", "nb-w nb-w-output"), drawn = "";
    function update() {
      var outputs = view.state.outputs || [], shape = JSON.stringify(outputs);
      if (shape === drawn) return;
      drawn = shape;
      node.textContent = "";
      R.outputs({ outputs: outputs }).forEach(function (item) { node.appendChild(item); });
    }
    return { node: node, update: update };
  }

  var DRAW = {
    IntSliderView: slider, FloatSliderView: slider, FloatLogSliderView: slider, SelectionSliderView: slider,
    IntTextView: numeric, FloatTextView: numeric, TextView: text, PasswordView: text, TextareaView: text,
    ComboboxView: text, CheckboxView: checkbox, ToggleButtonView: toggle, ToggleButtonsView: choices,
    DropdownView: choices, SelectView: choices, RadioButtonsView: choices, ButtonView: button,
    LabelView: label, HTMLView: label, HTMLMathView: label, ProgressView: progress, ImageView: image,
    HBoxView: box, VBoxView: box, BoxView: box, GridBoxView: box, OutputView: output
  };

  root.CodiCEBookControls = {
    known: function (name) { return Object.prototype.hasOwnProperty.call(DRAW, name); },
    draw: function (view) { return DRAW[view.model.view](view); }
  };
})(window);
