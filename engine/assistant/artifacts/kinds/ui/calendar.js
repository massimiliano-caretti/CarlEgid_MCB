// @/components/ui/calendar: Calendar, shadcn/ui's calendar on the vendored react-day-picker: DayPicker's props as
// written (mode single | multiple | range, selected, onSelect, month, onMonthChange, defaultMonth, disabled,
// numberOfMonths, captionLayout, showOutsideDays (true unless false), weekStartsOn, classNames and components to change
// a part), the page's theme; CalendarDayButton (the day's button, for components={{ DayButton }}). Without a locale
// or formatters the month and weekday names, the day labels and the first day of the week come from the browser in the
// page's language (Intl); the two month buttons are named in it. react-day-picker moves the focused day with the arrows,
// Page Up / Down (Shift: a year), Home / End; Enter or Space picks it.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, RDP = window.ReactDayPicker;
  var CLASSES = {
    root: "cui-cal", months: "cui-cal-months", month: "cui-cal-month", nav: "cui-cal-nav",
    button_previous: "cui-cal-nav-btn cui-ring", button_next: "cui-cal-nav-btn cui-ring",
    month_caption: "cui-cal-caption", caption_label: "cui-cal-caption-label", dropdowns: "cui-cal-dropdowns",
    dropdown_root: "cui-cal-dropdown-root", dropdown: "cui-cal-dropdown", month_grid: "cui-cal-grid",
    weekdays: "cui-cal-weekdays", weekday: "cui-cal-weekday", weeks: "cui-cal-weeks", week: "cui-cal-week",
    week_number_header: "cui-cal-weekday", week_number: "cui-cal-week-number", day: "cui-cal-day",
    day_button: "cui-cal-day-btn cui-ring", range_start: "cui-cal-range-start", range_middle: "cui-cal-range-middle",
    range_end: "cui-cal-range-end", selected: "cui-cal-selected", today: "cui-cal-today", outside: "cui-cal-outside",
    disabled: "cui-cal-disabled", hidden: "cui-cal-hidden", chevron: "cui-cal-chevron", footer: "cui-cal-footer"
  };
  var CHEVRONS = { left: "m15 18-6-6 6-6", right: "m9 18 6-6-6-6", up: "m18 15-6-6-6 6", down: "m6 9 6 6 6-6" };

  // the viewer's language, as the labels' (core.js t)
  function language() { return document.documentElement.getAttribute("data-lang") || navigator.language || "en"; }

  function format(date, options) {
    try { return new Intl.DateTimeFormat(language(), options).format(date); } catch (ignored) { return date.toDateString(); }
  }

  // the first day of the week in the page's language (0 Sunday ... 6 Saturday), undefined when the browser cannot say
  function firstDay() {
    try {
      var locale = new Intl.Locale(language()), info = locale.getWeekInfo ? locale.getWeekInfo() : locale.weekInfo;
      return info && info.firstDay ? info.firstDay % 7 : undefined;
    } catch (ignored) { return undefined; }
  }

  var FORMATTERS = {
    formatCaption: function (month) { return format(month, { month: "long", year: "numeric" }); },
    formatMonthDropdown: function (month) { return format(month, { month: "short" }); },
    formatWeekdayName: function (day) { return format(day, { weekday: "short" }); }
  };
  var LABELS = {
    labelPrevious: function () { return lib.t("Previous month"); },
    labelNext: function () { return lib.t("Next month"); },
    labelDayButton: function (date) { return format(date, { weekday: "long", day: "numeric", month: "long", year: "numeric" }); },
    labelGrid: function (month) { return format(month, { month: "long", year: "numeric" }); },
    labelWeekday: function (day) { return format(day, { weekday: "long" }); }
  };

  function Chevron(props) {
    return h("svg", {
      className: lib.cn("cui-icon", props.className), viewBox: "0 0 24 24", width: props.size || 16,
      height: props.size || 16, fill: "none", stroke: "currentColor", strokeWidth: 2, strokeLinecap: "round",
      strokeLinejoin: "round", "aria-hidden": "true", focusable: "false"
    }, h("path", { d: CHEVRONS[props.orientation] || CHEVRONS.left }));
  }

  // react-day-picker's day button: it takes the focus when its day is the focused one (the arrows move it)
  var CalendarDayButton = React.forwardRef(function CalendarDayButton(props, ref) {
    var own = React.useRef(null), merged = lib.useMergedRef(ref, own), modifiers = props.modifiers || {};
    React.useEffect(function () { if (modifiers.focused && own.current) own.current.focus(); }, [modifiers.focused]);
    var single = modifiers.selected && !modifiers.range_start && !modifiers.range_end && !modifiers.range_middle;
    return h("button", Object.assign(lib.without(props, ["day", "modifiers"]), {
      ref: merged, type: "button", className: lib.cn("cui-cal-day-btn cui-ring", props.className),
      "data-day": props.day && props.day.date ? props.day.date.toLocaleDateString("en-CA") : undefined,
      "data-selected-single": single || undefined, "data-range-start": modifiers.range_start || undefined,
      "data-range-middle": modifiers.range_middle || undefined, "data-range-end": modifiers.range_end || undefined
    }));
  });

  function merged(ours, theirs) {
    var out = Object.assign({}, ours);
    Object.keys(theirs || {}).forEach(function (key) { out[key] = lib.cn(ours[key], theirs[key]); });
    return out;
  }

  var Calendar = React.forwardRef(function Calendar(props, ref) {
    var own = !props.locale, start = own && props.weekStartsOn === undefined ? firstDay() : undefined;
    var rest = lib.without(props, ["buttonVariant", "className", "classNames", "formatters", "labels", "components"]);
    var element = h(RDP.DayPicker, Object.assign({ showOutsideDays: true }, start === undefined ? {} : { weekStartsOn: start },
      rest, {
        className: lib.cn("cui-cal", props.className), classNames: merged(CLASSES, props.classNames),
        formatters: Object.assign({}, own ? FORMATTERS : {}, props.formatters),
        labels: Object.assign({}, own ? LABELS : {}, props.labels),
        components: Object.assign({ Chevron: Chevron, DayButton: CalendarDayButton }, props.components)
      }));
    return ref ? h("div", { ref: ref, className: "cui-cal-frame" }, element) : element;
  });

  lib.define("calendar", { Calendar: Calendar, CalendarDayButton: CalendarDayButton });
})(window.CarlEgidUI.lib);
