// Key bindings of the notes app: key -> what the editor does.
const BINDINGS = {
  backspace: (editor) => editor.backspace(),
  home: (editor) => editor.moveCursor(0),
  end: (editor) => editor.moveCursor(editor.text.length),
  left: (editor) => editor.moveCursor(editor.cursor - 1),
  right: (editor) => editor.moveCursor(editor.cursor + 1),
  enter: (editor) => editor.type("\n"),
  "ctrl+z": (editor) => editor.undo(),
  "ctrl+y": (editor) => editor.redo(),
  "ctrl+shift+z": (editor) => editor.redo(),
};

export function normaliseKey(key) {
  return key.toLowerCase().split("+").map((part) => part.trim()).join("+");
}

// Returns true when the key was handled.
export function handleKey(editor, key) {
  const binding = BINDINGS[normaliseKey(key)];
  if (!binding) return false;
  binding(editor);
  return true;
}
