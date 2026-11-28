package dev.carlegid.jetbrains.review

import com.google.gson.JsonObject

/**
 * The text a file-editing tool call is about to write (port of lib/live_edits.js of the VS Code extension):
 * write_file gives the content; edit_file / multi_edit replace old_text with new_text in the current text (once,
 * or everywhere with replace_all; the "[upto]" marker of the engine's editor between a unique head and a unique
 * tail). Null when the edit cannot be applied to the text at hand (the engine will say so itself).
 */
object LiveEdits {
    val EDIT_TOOLS: Set<String> = setOf("edit_file", "multi_edit", "write_file")
    private const val UPTO_MARKER = "[upto]"

    private fun count(text: String, fragment: String): Int {
        if (fragment.isEmpty()) return 0
        var found = 0
        var index = text.indexOf(fragment)
        while (index >= 0) {
            found += 1
            index = text.indexOf(fragment, index + fragment.length)
        }
        return found
    }

    private fun uptoSpan(content: String, oldText: String): IntRange? {
        if (count(oldText, UPTO_MARKER) != 1) return null
        val at = oldText.indexOf(UPTO_MARKER)
        val head = oldText.substring(0, at)
        val tail = oldText.substring(at + UPTO_MARKER.length).trimStart('\r', '\n')
        if (head.isBlank() || tail.isBlank() || count(content, head) != 1) return null
        val start = content.indexOf(head)
        val afterHead = start + head.length
        val rest = content.substring(afterHead)
        if (count(rest, tail) != 1) return null
        return start until afterHead + rest.indexOf(tail) + tail.length
    }

    fun replaceOnce(content: String, oldText: String?, newText: String?, replaceAll: Boolean): String? {
        val old = (oldText ?: "").replace("\r\n", "\n")
        val replacement = (newText ?: "").replace("\r\n", "\n")
        if (old.isEmpty() || old == replacement) return null
        val found = count(content, old)
        if (old.contains(UPTO_MARKER) && found != 1) {
            if (replaceAll) return null
            val span = uptoSpan(content, old) ?: return null
            return content.substring(0, span.first) + replacement + content.substring(span.last + 1)   // span.last is inclusive
        }
        if (found == 1) return content.replaceFirst(old, replacement)
        if (found > 1 && replaceAll) return content.replace(old, replacement)
        return null
    }

    private fun JsonObject.text(name: String): String? = get(name)?.takeIf { it.isJsonPrimitive }?.asString

    /** The proposed text of the file, or null. current = null: the file does not exist. */
    fun proposedText(name: String, args: JsonObject, current: String?): String? {
        if (name !in EDIT_TOOLS) return null
        if (name == "write_file") return args.text("content")
        if (current == null) return null
        val crlf = current.contains("\r\n")
        var content = if (crlf) current.replace("\r\n", "\n") else current
        val edits = if (name == "edit_file") listOf(args) else
            (args.get("edits")?.takeIf { it.isJsonArray }?.asJsonArray ?: return null).mapNotNull { it.takeIf { e -> e.isJsonObject }?.asJsonObject }
        if (edits.isEmpty()) return null
        for (edit in edits) {
            val replaceAll = edit.get("replace_all")?.takeIf { it.isJsonPrimitive }?.asBoolean ?: false
            content = replaceOnce(content, edit.text("old_text"), edit.text("new_text"), replaceAll) ?: return null
        }
        return if (crlf) content.replace("\n", "\r\n") else content
    }
}
