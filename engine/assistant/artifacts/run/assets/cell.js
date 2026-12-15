/*
 * CarlEgid's browser kernel for a CodiCEBook (docs/ARTIFACTS.md §5 "notebook", the browser kernel): loaded by
 * worker.js at the first cell, in the Run panel's own worker, so under the runner page's policy (an opaque origin, no
 * connection but the Pyodide folder). self.CarlEgidCell(api) -> {run(pyodide, code, name)}, api = {post, imports:
 * {module: package of the local copy}, limited(): the limit that stopped the cell ("" = none), running(on)}.
 *
 * One namespace for the worker's life: the variables stay from cell to cell until the worker ends (Stop, a memory
 * limit, Shut down). A cell:
 *   - "%matplotlib ..." lines are dropped (figures are always drawn); any other IPython magic or shell line (% !) is
 *     named and the cell does not run;
 *   - the modules it imports that the local copy holds are loaded from it (never from anywhere else); one it does not
 *     hold is named "not available in the browser kernel" when the import fails (pyerror.missing);
 *   - runs with Python's own top-level await; its outputs go out as Jupyter's: stdout / stderr (Pyodide's streams),
 *     display {data: MIME bundle, metadata, result} (the last expression's value, display(), IPython.display's
 *     classes, every matplotlib figure as a PNG), clear {wait} (clear_output), pyerror {ename, evalue, traceback}
 *     with the frames of the cell only.
 * IPython itself is not in Pyodide: a small IPython.display stands in when a cell imports it (display, clear_output,
 * HTML, Markdown, Latex, Math, SVG, JSON, Image), get_ipython() is None; nothing else sees an IPython.
 */
(function () {
  "use strict";
  var HELPER = [
    "import ast as _ast, base64 as _b64, importlib.util as _iu, io as _io, json as _json, linecache as _lines",
    "import os as _os, re as _re, sys as _sys, traceback as _tb",
    "_os.environ['MPLBACKEND'] = 'agg'",
    "from pyodide.code import eval_code_async as _eval, find_imports as _find",
    "_space = None",
    "_MAGIC = _re.compile(r'^\\s*[%!]')",
    "_INLINE = _re.compile(r'^\\s*%matplotlib\\b')",
    "_REPRS = (('text/html', '_repr_html_'), ('text/markdown', '_repr_markdown_'), ('image/svg+xml', '_repr_svg_'),",
    "          ('image/png', '_repr_png_'), ('image/jpeg', '_repr_jpeg_'), ('text/latex', '_repr_latex_'),",
    "          ('application/json', '_repr_json_'))",
    "def _put(data, mime, value):",
    "    if isinstance(value, (bytes, bytearray)):",
    "        data[mime] = _b64.b64encode(bytes(value)).decode('ascii')",
    "    elif mime == 'application/json' and isinstance(value, (dict, list)):",
    "        data[mime] = value",
    "    elif value is not None:",
    "        data[mime] = str(value)",
    "def carlegid_bundle(value):",
    "    data, meta = {}, {}",
    "    if not isinstance(value, type):",
    "        bundle = getattr(value, '_repr_mimebundle_', None)",
    "        if callable(bundle):",
    "            try:",
    "                found = bundle()",
    "                if isinstance(found, tuple):",
    "                    found, meta = found[0], found[1] or {}",
    "                for mime, item in (found or {}).items():",
    "                    _put(data, str(mime), item)",
    "            except Exception:",
    "                data, meta = {}, {}",
    "        for mime, method in _REPRS:",
    "            fn = getattr(value, method, None)",
    "            if mime in data or not callable(fn):",
    "                continue",
    "            try:",
    "                found = fn()",
    "            except Exception:",
    "                continue",
    "            _put(data, mime, found[0] if isinstance(found, tuple) else found)",
    "    if 'text/plain' not in data:",
    "        try:",
    "            data['text/plain'] = repr(value)",
    "        except Exception as error:",
    "            data['text/plain'] = '<%s: repr failed: %s>' % (type(value).__name__, error)",
    "    try:",
    "        _json.dumps(data)",
    "        _json.dumps(meta)",
    "    except (TypeError, ValueError):",
    "        data, meta = {'text/plain': data.get('text/plain', '')}, {}",
    "    return {'data': data, 'metadata': meta if isinstance(meta, dict) else {}}",
    "def _send(kind, payload):",
    "    _sys.stdout.flush()",
    "    _sys.stderr.flush()",
    "    _emit(kind, _json.dumps(payload))",
    "def display(*values, **options):",
    "    for value in values:",
    "        _send('display', carlegid_bundle(value))",
    "def clear_output(wait=False):",
    "    _send('clear', {'wait': bool(wait)})",
    "def carlegid_figures():",
    "    plt = _sys.modules.get('matplotlib.pyplot')",
    "    if plt is None:",
    "        return",
    "    for number in plt.get_fignums():",
    "        figure = plt.figure(number)",
    "        buffer = _io.BytesIO()",
    "        figure.savefig(buffer, format='png', dpi=110, bbox_inches='tight')",
    "        _send('display', {'data': {'image/png': _b64.b64encode(buffer.getvalue()).decode('ascii'),",
    "                                   'text/plain': repr(figure)}, 'metadata': {}})",
    "    plt.close('all')",
    "def _drawing():",
    "    import matplotlib",
    "    matplotlib.use('agg')",
    "    import matplotlib.pyplot as plt",
    "    if getattr(plt.show, '__name__', '') != 'carlegid_show':",
    "        def carlegid_show(*args, **kwargs):",
    "            carlegid_figures()",
    "        plt.show = carlegid_show",
    "class _Shown:",
    "    _binary = False",
    "    def __init__(self, data=None, url=None, filename=None, **options):",
    "        if data is None and filename:",
    "            with open(filename, 'rb' if self._binary else 'r') as handle:",
    "                data = handle.read()",
    "        self.data = data",
    "    def __repr__(self):",
    "        return '<IPython.display.%s object>' % type(self).__name__",
    "class HTML(_Shown):",
    "    def _repr_html_(self): return self.data",
    "class Markdown(_Shown):",
    "    def _repr_markdown_(self): return self.data",
    "class Latex(_Shown):",
    "    def _repr_latex_(self): return self.data",
    "class Math(_Shown):",
    "    def _repr_latex_(self): return '$\\\\displaystyle %s$' % self.data",
    "class SVG(_Shown):",
    "    def _repr_svg_(self): return self.data",
    "class JSON(_Shown):",
    "    def _repr_json_(self): return self.data",
    "class Image(_Shown):",
    "    _binary = True",
    "    def __init__(self, data=None, url=None, filename=None, format=None, **options):",
    "        super().__init__(data, url, filename)",
    "        jpeg = str(filename or '').lower().endswith(('.jpg', '.jpeg'))",
    "        self.format = str(format or ('jpeg' if jpeg else 'png')).lower()",
    "    def _repr_png_(self): return self.data if self.format == 'png' else None",
    "    def _repr_jpeg_(self): return self.data if self.format in ('jpeg', 'jpg') else None",
    "class _StandIn:",
    "    def find_spec(self, name, path=None, target=None):",
    "        if name in ('IPython', 'IPython.display'):",
    "            return _iu.spec_from_loader(name, self, is_package=name == 'IPython')",
    "        return None",
    "    def create_module(self, spec):",
    "        return None",
    "    def exec_module(self, module):",
    "        if module.__name__ == 'IPython':",
    "            module.version_info = (9, 0, 0, '')",
    "            module.get_ipython = lambda: None",
    "            from IPython import display as shown",
    "            module.display = shown",
    "            return",
    "        for item in (display, clear_output, HTML, Markdown, Latex, Math, SVG, JSON, Image):",
    "            setattr(module, item.__name__, item)",
    "def carlegid_setup(space):",
    "    global _space",
    "    _space = space",
    "    space['display'] = display",
    "    try:",
    "        present = _iu.find_spec('IPython') is not None",
    "    except (ImportError, ValueError):",
    "        present = True",
    "    if not present:",
    "        _sys.meta_path.append(_StandIn())",
    "def _parses(source):",
    "    try:",
    "        _ast.parse(source)",
    "        return True",
    "    except (SyntaxError, ValueError):",
    "        return False",
    "def _wanted(source):",
    "    try:",
    "        names = _find(source)",
    "    except Exception:",
    "        return []",
    "    out = []",
    "    for name in names:",
    "        top = str(name).split('.')[0]",
    "        if not top or top in out or top in _sys.modules:",
    "            continue",
    "        try:",
    "            found = _iu.find_spec(top)",
    "        except (ImportError, ValueError):",
    "            found = None",
    "        if found is None:",
    "            out.append(top)",
    "    return out",
    "def carlegid_prepare(code):",
    "    source = code",
    "    if not _parses(source):",
    "        lines = source.split('\\n')",
    "        source = '\\n'.join('' if _INLINE.match(line) else line for line in lines)",
    "        if not _parses(source):",
    "            for at, line in enumerate(source.split('\\n')):",
    "                if _MAGIC.match(line):",
    "                    return _json.dumps({'magic': at + 1, 'line': line.strip()[:200]})",
    "    return _json.dumps({'source': source, 'wanted': _wanted(source), 'drawing': 'matplotlib' in source})",
    "def _failure(error, name):",
    "    frames = _tb.extract_tb(error.__traceback__)",
    "    first = next((at for at, frame in enumerate(frames) if frame.filename == name), None)",
    "    lines = []",
    "    if first is not None:",
    "        lines = ['Traceback (most recent call last):'] + [line.rstrip('\\n') for line in _tb.format_list(frames[first:])]",
    "    lines += [line.rstrip('\\n') for line in _tb.format_exception_only(type(error), error)]",
    "    missing = ''",
    "    if isinstance(error, ModuleNotFoundError) and error.name:",
    "        top = error.name.split('.')[0]",
    "        try:",
    "            missing = top if top not in _sys.modules and _iu.find_spec(top) is None else ''",
    "        except (ImportError, ValueError):",
    "            missing = top",
    "    return {'ok': False, 'ename': type(error).__name__, 'evalue': str(error), 'traceback': lines,",
    "            'missing': missing}",
    "async def carlegid_cell(source, name, drawing):",
    "    _lines.cache[name] = (len(source), None, source.splitlines(True), name)",
    "    try:",
    "        if drawing:",
    "            _drawing()",
    "        value = await _eval(source, _space, filename=name)",
    "    except BaseException as error:",
    "        _sys.stdout.flush()",
    "        _sys.stderr.flush()",
    "        return _json.dumps(_failure(error, name))",
    "    if value is not None:",
    "        _space['_'] = value",
    "        _send('result', carlegid_bundle(value))",
    "    carlegid_figures()",
    "    _sys.stdout.flush()",
    "    _sys.stderr.flush()",
    "    return _json.dumps({'ok': True})",
  ].join("\n");

  self.CarlEgidCell = function (api) {
    var helper = null, space = null;

    function emit(kind, payload) {
      var found;
      try { found = JSON.parse(String(payload)); } catch (_) { return; }
      if (kind === "clear") api.post({ type: "clear", wait: !!found.wait });
      else api.post({ type: "display", data: found.data || {}, metadata: found.metadata || {}, result: kind === "result" });
    }

    function setup(py) {
      if (helper) return;
      helper = py.globals.get("dict")();
      helper.set("_emit", emit);
      py.runPython(HELPER, { globals: helper });
      space = py.globals.get("dict")();
      space.set("__name__", "__main__");
      helper.get("carlegid_setup")(space);
    }

    function packagesOf(wanted) {
      var found = [];
      wanted.forEach(function (module) {
        var name = Object.prototype.hasOwnProperty.call(api.imports, module) ? api.imports[module] : "";
        if (name && found.indexOf(name) < 0) found.push(name);
      });
      return found;
    }

    async function run(py, code, name) {
      setup(py);
      var prepared = JSON.parse(helper.get("carlegid_prepare")(code));
      if (prepared.magic) {
        api.post({ type: "pyerror", ename: "NotImplementedError", evalue: String(prepared.line || ""), traceback: [],
                   missing: "", magic: prepared.magic });
        return;
      }
      var packages = packagesOf(prepared.wanted || []);
      if (packages.length) {
        api.post({ type: "status", text: "packages" });
        await py.loadPackage(packages, { messageCallback: function () {},
          errorCallback: function (text) { api.post({ type: "stderr", text: String(text) + "\n" }); } });
      }
      api.post({ type: "status", text: "running" });
      helper.set("_cell_source", prepared.source);
      helper.set("_cell_name", name);
      helper.set("_cell_drawing", !!prepared.drawing);
      var answer;
      api.running(true);
      try {
        answer = JSON.parse(String(await py.runPythonAsync("await carlegid_cell(_cell_source, _cell_name, _cell_drawing)",
                                                           { globals: helper })));
      } finally {
        api.running(false);
      }
      if (answer && answer.ok === false && !api.limited()) {
        api.post({ type: "pyerror", ename: String(answer.ename || "Error"), evalue: String(answer.evalue || ""),
                   traceback: answer.traceback || [], missing: String(answer.missing || "") });
      }
    }

    return { run: run };
  };
})();
