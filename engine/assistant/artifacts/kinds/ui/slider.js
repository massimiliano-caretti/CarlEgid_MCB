// @/components/ui/slider: Slider (value / defaultValue: an array, one thumb per number; min 0, max 100, step 1,
// onValueChange, onValueCommit, orientation, disabled). Each thumb is a role="slider": arrows move one step (Shift or
// Page Up / Down ten), Home and End go to the ends; a press or a drag on the track moves the nearest thumb. The
// slider's aria-label / aria-labelledby (or a <Label htmlFor> naming its id) name the thumbs.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h;
  var OWN = ["value", "defaultValue", "onValueChange", "onValueCommit", "min", "max", "step", "orientation", "disabled",
    "inverted", "minStepsBetweenThumbs", "name", "aria-label", "aria-labelledby", "aria-valuetext", "className", "id"];

  function decimals(step) { var text = String(step); return text.indexOf(".") < 0 ? 0 : text.split(".")[1].length; }

  var Slider = React.forwardRef(function Slider(props, ref) {
    var min = isFinite(props.min) ? +props.min : 0, max = isFinite(props.max) ? +props.max : 100;
    var stepSize = props.step > 0 ? +props.step : 1, vertical = props.orientation === "vertical";
    var state = lib.useControllable(props.value, props.defaultValue || [min], props.onValueChange);
    var values = Array.isArray(state[0]) ? state[0] : [state[0]];
    var track = React.useRef(null), thumbs = React.useRef([]), drag = React.useRef(-1);
    var labelled = React.useState(null);

    React.useLayoutEffect(function () {                  // <Label htmlFor={id}> names the thumbs
      if (!props.id || props["aria-label"] || props["aria-labelledby"]) return;
      var label = document.querySelector('label[for="' + CSS.escape(props.id) + '"]');
      if (!label) return;
      if (!label.id) label.id = props.id + "-label";
      if (labelled[0] !== label.id) labelled[1](label.id);
    });

    function snap(raw) {
      var next = Math.round((raw - min) / stepSize) * stepSize + min;
      return Number(Math.min(max, Math.max(min, next)).toFixed(decimals(stepSize)));
    }
    function change(index, raw, commit) {
      var next = values.slice(), low = index > 0 ? next[index - 1] : min, high = index < next.length - 1 ? next[index + 1] : max;
      next[index] = Math.min(high, Math.max(low, snap(raw)));
      if (next[index] !== values[index]) state[1](next);
      if (commit && props.onValueCommit) props.onValueCommit(next);
    }
    function fromPointer(event) {
      var box = track.current.getBoundingClientRect();
      var share = vertical ? (box.bottom - event.clientY) / box.height : (event.clientX - box.left) / box.width;
      return min + Math.min(1, Math.max(0, share)) * (max - min);
    }
    function onPointerDown(event) {
      if (props.disabled || event.button !== 0) return;
      var raw = fromPointer(event), nearest = 0;
      values.forEach(function (value, index) {
        if (Math.abs(value - raw) < Math.abs(values[nearest] - raw) || (value === values[nearest] && raw > value)) nearest = index;
      });
      drag.current = nearest;
      event.currentTarget.setPointerCapture(event.pointerId);
      change(nearest, raw, false);
      lib.focus(thumbs.current[nearest]);
      event.preventDefault();
    }
    function onPointerMove(event) { if (drag.current >= 0) change(drag.current, fromPointer(event), false); }
    function onPointerUp(event) {
      if (drag.current < 0) return;
      change(drag.current, fromPointer(event), true);
      drag.current = -1;
    }
    function onKeyDown(index, event) {
      var big = stepSize * Math.max(1, Math.round((max - min) / stepSize / 10)), value = values[index], next = null;
      var unit = event.shiftKey ? big : stepSize;
      if (event.key === "ArrowRight" || event.key === "ArrowUp") next = value + unit;
      else if (event.key === "ArrowLeft" || event.key === "ArrowDown") next = value - unit;
      else if (event.key === "PageUp") next = value + big;
      else if (event.key === "PageDown") next = value - big;
      else if (event.key === "Home") next = min;
      else if (event.key === "End") next = max;
      if (next === null || props.disabled) return;
      event.preventDefault();
      change(index, next, true);
    }

    var share = function (value) { return max > min ? ((value - min) / (max - min)) * 100 : 0; };
    var low = values.length > 1 ? share(Math.min.apply(null, values)) : 0, high = share(Math.max.apply(null, values));
    var range = vertical ? { bottom: low + "%", height: (high - low) + "%" } : { left: low + "%", width: (high - low) + "%" };
    return h("span", Object.assign(lib.without(props, OWN), {
      ref: ref, id: props.id, "data-orientation": vertical ? "vertical" : "horizontal",
      "data-disabled": props.disabled ? "" : undefined, className: lib.cn("cui-slider", props.className),
      onPointerDown: lib.chain(props.onPointerDown, onPointerDown), onPointerMove: onPointerMove, onPointerUp: onPointerUp
    }), h("span", { ref: track, className: "cui-slider-track" }, h("span", { className: "cui-slider-range", style: range })),
    values.map(function (value, index) {
      var where = vertical ? { bottom: share(value) + "%" } : { left: share(value) + "%" };
      return h("span", {
        key: index, ref: function (node) { thumbs.current[index] = node; }, role: "slider", tabIndex: props.disabled ? -1 : 0,
        "aria-valuemin": min, "aria-valuemax": max, "aria-valuenow": value, "aria-orientation": vertical ? "vertical" : "horizontal",
        "aria-disabled": props.disabled || undefined, "aria-label": props["aria-label"],
        "aria-labelledby": props["aria-labelledby"] || labelled[0] || undefined,
        "aria-valuetext": typeof props["aria-valuetext"] === "function" ? props["aria-valuetext"](value) : undefined,
        className: "cui-slider-thumb cui-ring", style: where, onKeyDown: function (event) { onKeyDown(index, event); }
      });
    }), props.name ? values.map(function (value, index) {
      return h("input", { key: "v" + index, type: "hidden", name: values.length > 1 ? props.name + "[]" : props.name, value: value });
    }) : null);
  });
  lib.define("slider", { Slider: Slider });
})(window.CarlEgidUI.lib);
