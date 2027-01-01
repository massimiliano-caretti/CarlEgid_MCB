// The react kind, runner: the component, compiled at publish into _build/app.<sha>.js (it defines
// window.__carlegidApp) or, without Node.js on the server, transpiled here by the vendored Babel from the JSON island
// carlegid-source {path, code} (presets react + typescript, imports as CommonJS), runs with `require` mapping each
// importable module to its vendored global (the island's "modules": {"recharts": "Recharts", "lodash/debounce":
// "_.debounce"}), and its default export is mounted under an error boundary. The artifact CSP has no 'unsafe-eval',
// so an in-page transpiled module runs as an inline <script> element. Every error is shown in #carlegid-error and
// thrown again (asynchronously) so the page's error handler sees it.
// Other files (react_modules.py): compiled in window.__carlegidModules or the island's "files"; "links" maps each
// relative import to its file; each runs once (CommonJS cache); a .css import is {} (its text is in the page).
(function () {
  "use strict";
  var MODULES = { "react": "React", "react-dom": "ReactDOM", "react-dom/client": "ReactDOM" };

  function compile(Babel, code, path) {
    var typed = /\.tsx?$/.test(path);
    var presets = [["react", { runtime: "classic" }]];
    if (typed) presets.push(["typescript", { isTSX: /x$/.test(path), allExtensions: true }]);
    return Babel.transform(code, {
      filename: path, presets: presets, plugins: ["transform-modules-commonjs"], sourceType: "module",
      retainLines: true
    }).code;
  }

  function lookup(globals, path) {
    return String(path).split(".").reduce(function (found, key) { return found == null ? found : found[key]; }, globals);
  }

  function requireFrom(globals, modules) {
    var known = modules || MODULES;
    return function (name) {
      if (Object.prototype.hasOwnProperty.call(known, name)) {
        var found = lookup(globals, known[name]);
        if (found == null) throw new Error('The library of "' + name + '" did not load (_vendor/ file missing)');
        return found;
      }
      throw new Error('Cannot find module "' + name + '": available offline: ' + Object.keys(known).join(", "));
    };
  }

  function component(exports) {
    if (typeof exports === "function") return exports;
    var found = exports && (exports["default"] || exports.App);
    if (found && typeof found === "object" && found["default"]) found = found["default"];
    return found || null;
  }

  // ----- in the page ---------------------------------------------------- //

  function message(error) {
    if (!error) return "Unknown error";
    var stack = error.stack && error.name !== "SyntaxError" ? "\n\n" + error.stack : "";
    return String(error.message || error) + stack;
  }

  function report(stage, error) {
    var box = document.getElementById("carlegid-error");
    if (box) {
      box.textContent = "";
      var head = document.createElement("strong");
      head.textContent = stage + " error";
      box.appendChild(head);
      box.appendChild(document.createTextNode("\n" + message(error)));
      box.hidden = false;
    }
    setTimeout(function () { throw error; });
  }

  function factoryOf(code) {
    var key = "__carlegidModule" + Math.random().toString(36).slice(2);
    var script = document.createElement("script");
    script.textContent = "window[" + JSON.stringify(key) + "] = function (require, module, exports, React, ReactDOM) {\n"
      + code + "\n};";
    document.head.appendChild(script);
    var factory = window[key];
    try { delete window[key]; } catch (ignored) { window[key] = undefined; }
    script.remove();
    return factory;
  }

  function loader(source, entryFactory) {
    var links = source.links || {};
    var codes = source.files || {};
    var compiled = window.__carlegidModules || {};
    var outside = requireFrom(window, source.modules);
    var cache = {};
    function factoryFor(path) {
      if (path === source.path) return entryFactory;
      if (typeof compiled[path] === "function") return compiled[path];
      if (Object.prototype.hasOwnProperty.call(codes, path) && window.Babel) {
        return factoryOf(compile(window.Babel, codes[path], path));
      }
      return null;
    }
    function load(path) {
      if (cache[path]) return cache[path].exports;
      if (/\.css$/.test(path)) return {};
      var factory = factoryFor(path);
      if (typeof factory !== "function") throw new Error('the file "' + path + '" could not be loaded');
      var module = { exports: {} };
      cache[path] = module;
      factory(function (name) {
        var own = links[path];
        if (own && Object.prototype.hasOwnProperty.call(own, name)) return load(own[name]);
        return outside(name);
      }, module, module.exports, window.React, window.ReactDOM);
      return module.exports;
    }
    return load;
  }

  function evaluate(factory, source) {
    if (typeof factory !== "function") throw new Error("the component could not be loaded");
    return loader(source, factory)(source.path || "App.jsx");
  }

  function boundary(React) {
    function Boundary(props) {
      React.Component.call(this, props);
      this.state = { failed: false };
    }
    Boundary.prototype = Object.create(React.Component.prototype);
    Boundary.prototype.constructor = Boundary;
    Boundary.getDerivedStateFromError = function () { return { failed: true }; };
    Boundary.prototype.componentDidCatch = function (error) { report("Render", error); };
    Boundary.prototype.render = function () { return this.state.failed ? null : this.props.children; };
    return Boundary;
  }

  function start() {
    var island = document.getElementById("carlegid-source");
    var source = JSON.parse((island && island.textContent) || "{}");
    var factory = source.compiled ? window.__carlegidApp : null;
    if (!window.React || !window.ReactDOM || !(factory || window.Babel)) {
      report("Load", new Error("React, ReactDOM or the component did not load (_vendor/ or _build/ files missing)"));
      return;
    }
    if (!factory) {
      try {
        factory = factoryOf(compile(window.Babel, source.code || "", source.path || "App.jsx"));
      } catch (error) {
        report("Syntax", error);
        return;
      }
    }
    var App;
    try {
      App = component(evaluate(factory, source));
      if (typeof App !== "function" && !(App && App.$$typeof)) {
        throw new Error("the file has no default export that is a component (export default function App() {...})");
      }
    } catch (error) {
      report("Load", error);
      return;
    }
    var React = window.React;
    var root = window.ReactDOM.createRoot(document.getElementById("root"));
    root.render(React.createElement(boundary(React), null, React.createElement(App)));
    if (window.performance && performance.mark) {
      requestAnimationFrame(function () { performance.mark("carlegid-rendered"); });
    }
  }

  if (typeof module === "object" && module && module.exports) {
    module.exports = { compile: compile, requireFrom: requireFrom, component: component, MODULES: MODULES };
  } else {
    start();
  }
})();
