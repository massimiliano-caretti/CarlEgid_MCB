package dev.carlegid.jetbrains.engine

import com.google.gson.JsonObject
import com.google.gson.JsonParser

/**
 * Server-Sent Events parser for the answers of the engine (engine/core/stream_events.py); same behaviour as
 * integrations/vscode-carlegid/lib/sse.js.
 *
 * The engine sends one JSON object per event ("data: {...}\n\n"). Network chunks can cut an event anywhere, so the
 * parser keeps what is left between two [feed] calls. Handles "\r\n" line endings, comment lines (": keep-alive"),
 * several "data:" lines in one event (joined with "\n") and the "event:" field (kept as `_event`). A payload that is
 * not a JSON object becomes {"type": "raw", "text": ...}.
 */
class SseParser {
    private val buffer = StringBuilder()
    private var pendingCr = false

    /** Adds a chunk of text; returns the complete events found (possibly none). */
    fun feed(chunk: String): List<JsonObject> {
        for (char in chunk) {
            when {
                char == '\r' -> {
                    buffer.append('\n')
                    pendingCr = true
                }
                char == '\n' && pendingCr -> pendingCr = false          // "\r\n" already counted as one "\n"
                else -> {
                    buffer.append(char)
                    pendingCr = false
                }
            }
        }
        val events = mutableListOf<JsonObject>()
        while (true) {
            val separator = buffer.indexOf("\n\n")
            if (separator < 0) break
            val block = buffer.substring(0, separator)
            buffer.delete(0, separator + 2)
            parseBlock(block)?.let(events::add)
        }
        return events
    }

    /** End of the stream: an event not followed by the blank line is still delivered. */
    fun flush(): List<JsonObject> {
        val rest = buffer.toString()
        buffer.setLength(0)
        pendingCr = false
        return if (rest.isNotBlank()) listOfNotNull(parseBlock(rest)) else emptyList()
    }

    companion object {
        fun parseBlock(block: String): JsonObject? {
            val data = mutableListOf<String>()
            var name = ""
            for (line in block.split('\n')) {
                if (line.isEmpty() || line.startsWith(":")) continue
                val colon = line.indexOf(':')
                val field = if (colon < 0) line else line.substring(0, colon)
                var value = if (colon < 0) "" else line.substring(colon + 1)
                if (value.startsWith(" ")) value = value.substring(1)
                when (field) {
                    "data" -> data.add(value)
                    "event" -> name = value
                }
            }
            if (data.isEmpty()) return null
            val text = data.joinToString("\n")
            val event = try {
                val parsed = JsonParser.parseString(text)
                if (parsed.isJsonObject) parsed.asJsonObject else raw(text)
            } catch (_: Exception) {
                raw(text)
            }
            if (name.isNotEmpty()) event.addProperty("_event", name)
            return event
        }

        private fun raw(text: String) = JsonObject().apply {
            addProperty("type", "raw")
            addProperty("text", text)
        }
    }
}
