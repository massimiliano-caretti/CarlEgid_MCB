// The parts of CodeMirror 6 the notebook kind uses (engine/assistant/artifacts/kinds/assets/notebook_editor.js), as
// one global, CodeMirror6. Built by build.sh into kinds/vendor/codemirror-<version>.min.js.
export { EditorState, Compartment, RangeSetBuilder, Prec } from "@codemirror/state";
export { EditorView, keymap, drawSelection, highlightActiveLine, placeholder, Decoration, ViewPlugin } from "@codemirror/view";
export { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
export { indentOnInput, bracketMatching, syntaxHighlighting, syntaxTree, StreamLanguage, indentUnit } from "@codemirror/language";
export { autocompletion, completionKeymap, completionStatus, closeBrackets, closeBracketsKeymap } from "@codemirror/autocomplete";
export { searchKeymap, highlightSelectionMatches } from "@codemirror/search";
export { python } from "@codemirror/lang-python";
export { julia } from "@codemirror/legacy-modes/mode/julia";
export { r } from "@codemirror/legacy-modes/mode/r";
export { shell } from "@codemirror/legacy-modes/mode/shell";
export { classHighlighter } from "@lezer/highlight";
