# notepad-core

The text model behind our small notes app: a document, an editor with a cursor, and the key bindings.

```js
import { Editor } from "./src/editor.js";
const editor = new Editor();
editor.type("Hello");
editor.backspace();
editor.text;    // "Hell"
```
