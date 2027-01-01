// @/components/ui/chart: ChartContainer (config: {key: {label, color | theme: {light, dark}, icon}}, a recharts chart
// as its child, sized by its box, 16:9 unless a class or style says otherwise), ChartTooltip and ChartLegend
// (recharts' Tooltip and Legend), ChartTooltipContent (indicator dot | line | dashed, hideLabel, hideIndicator,
// labelFormatter, formatter, nameKey, labelKey) and ChartLegendContent (hideIcon, nameKey), ChartStyle: shadcn/ui's
// chart on the vendored recharts. Each config key becomes var(--color-<key>) inside the chart, light and dark.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, Recharts = window.Recharts, Ctx = React.createContext(null);
  var DARK = [':root[data-theme="dark"] ', '@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) '];

  function useChart() {
    var found = React.useContext(Ctx);
    if (!found) throw new Error("useChart must be used within a <ChartContainer />");
    return found;
  }

  function safe(value) { return String(value).replace(/[^\w-]/g, "_"); }
  function colour(value) { return String(value).replace(/[;{}<>]/g, ""); }

  // the config's colours as custom properties of the chart: light, then dark (the page's choice or the system's)
  function ChartStyle(props) {
    var entries = Object.keys(props.config || {}).map(function (key) { return [key, props.config[key] || {}]; })
      .filter(function (entry) { return entry[1].theme || entry[1].color; });
    if (!entries.length) return null;
    function rules(theme) {
      return entries.map(function (entry) {
        var value = (entry[1].theme && entry[1].theme[theme]) || entry[1].color;
        return value ? "--color-" + safe(entry[0]) + ": " + colour(value) + ";" : "";
      }).join(" ");
    }
    var at = '[data-chart="' + safe(props.id) + '"]';
    var css = at + " { " + rules("light") + " }\n" + DARK[0] + at + " { " + rules("dark") + " }\n" + DARK[1] + at +
      " { " + rules("dark") + " } }";
    return h("style", { dangerouslySetInnerHTML: { __html: css } });
  }

  var ChartContainer = React.forwardRef(function ChartContainer(props, ref) {
    var made = React.useId(), id = "chart-" + safe(props.id || made);
    return h(Ctx.Provider, { value: { config: props.config || {} } }, h("div", Object.assign(
      lib.without(props, ["id", "config", "className", "children"]), {
        ref: ref, "data-slot": "chart", "data-chart": id, className: lib.cn("cui-chart", props.className)
      }), h(ChartStyle, { id: id, config: props.config }),
      h(Recharts.ResponsiveContainer, null, props.children)));
  });

  // the config entry of a tooltip or legend item: by nameKey / labelKey, its dataKey, its name
  function itemConfig(config, item, key) {
    if (!item || typeof item !== "object") return undefined;
    var inner = item.payload && typeof item.payload === "object" ? item.payload : null, name = key;
    if (typeof item[key] === "string") name = item[key];
    else if (inner && typeof inner[key] === "string") name = inner[key];
    return config[name] || config[key];
  }

  function ChartTooltipContent(props) {
    var chart = useChart(), payload = props.payload || [], indicator = props.indicator || "dot";
    if (!props.active || !payload.length) return null;
    var first = payload[0], labelKey = props.labelKey || first.dataKey || first.name || "value";
    var labelEntry = itemConfig(chart.config, first, labelKey);
    var label = !props.labelKey && typeof props.label === "string" ? (chart.config[props.label] || {}).label || props.label
      : labelEntry && labelEntry.label;
    var heading = null;
    if (!props.hideLabel && (label || props.labelFormatter)) {
      heading = h("div", { className: lib.cn("cui-chart-tip-label", props.labelClassName) },
        props.labelFormatter ? props.labelFormatter(label, payload) : label);
    }
    var nest = payload.length === 1 && indicator !== "dot";
    return h("div", { className: lib.cn("cui-chart-tip", props.className) }, nest ? null : heading,
      h("div", { className: "cui-chart-tip-items" }, payload.filter(function (item) { return item.type !== "none"; })
        .map(function (item, index) {
          var key = props.nameKey || item.name || item.dataKey || "value", entry = itemConfig(chart.config, item, key) || {};
          var fill = props.color || (item.payload && item.payload.fill) || item.color;
          if (props.formatter && item.value !== undefined && item.name) {
            return h("div", { key: item.dataKey || index, className: "cui-chart-tip-item" },
              props.formatter(item.value, item.name, item, index, item.payload));
          }
          var mark = entry.icon ? h(entry.icon) : props.hideIndicator ? null : h("span", {
            className: "cui-chart-ind cui-chart-ind-" + indicator, "aria-hidden": "true",
            style: { "--color-bg": fill, "--color-border": fill }
          });
          return h("div", { key: item.dataKey || index, className: "cui-chart-tip-item" }, mark,
            h("div", { className: "cui-chart-tip-row" }, h("div", null, nest ? heading : null,
              h("span", { className: "cui-chart-tip-name" }, entry.label || item.name)),
              item.value !== undefined && item.value !== null ? h("span", { className: "cui-chart-tip-value" },
                typeof item.value === "number" ? item.value.toLocaleString() : String(item.value)) : null));
        })));
  }

  function ChartLegendContent(props) {
    var chart = useChart(), payload = props.payload || [];
    if (!payload.length) return null;
    return h("div", {
      className: lib.cn("cui-chart-legend", props.verticalAlign === "top" ? "cui-chart-legend-top" : "", props.className)
    }, payload.filter(function (item) { return item.type !== "none"; }).map(function (item) {
      var key = props.nameKey || item.dataKey || "value", entry = itemConfig(chart.config, item, key) || {};
      return h("div", { key: item.value, className: "cui-chart-legend-item" },
        entry.icon && !props.hideIcon ? h(entry.icon) : h("span", {
          className: "cui-chart-legend-swatch", "aria-hidden": "true", style: { backgroundColor: item.color }
        }), entry.label || item.value);
    }));
  }

  lib.define("chart", {
    ChartContainer: ChartContainer, ChartTooltip: Recharts.Tooltip, ChartTooltipContent: ChartTooltipContent,
    ChartLegend: Recharts.Legend, ChartLegendContent: ChartLegendContent, ChartStyle: ChartStyle
  });
})(window.CarlEgidUI.lib);
