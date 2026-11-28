package dev.carlegid.jetbrains.review

import com.google.gson.JsonElement
import com.google.gson.JsonObject

/**
 * Files changed by CarlEgid's latest turn, as GET /api/editor/changes/{chat} lists them
 * (engine/integrations/editor_review/):
 *   {checkpoint: {id, label, created_at} | null, files: [...], pending}
 *   file: {path, relative, status: modified|added|deleted|unchanged, too_large, original, current, hunks, added,
 *          removed, pending}
 *   hunk: {id, old_start, old_lines, new_start, new_lines, removed: [lines], added: [lines], status: pending|accepted}
 */
private fun JsonObject.str(name: String): String = get(name)?.takeIf { it.isJsonPrimitive }?.asString ?: ""
private fun JsonObject.int(name: String): Int = get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isNumber }?.asInt ?: 0
private fun JsonElement?.lines(): List<String> =
    this?.takeIf { it.isJsonArray }?.asJsonArray?.mapNotNull { it.takeIf { e -> e.isJsonPrimitive }?.asString } ?: emptyList()

data class Hunk(
    val id: String,
    val oldStart: Int,
    val oldLines: Int,
    val newStart: Int,
    val newLines: Int,
    val removed: List<String>,
    val added: List<String>,
    val status: String,
    /** The hunk exactly as the engine listed it (sent back with a rejection). */
    val json: JsonObject,
) {
    val accepted: Boolean get() = status == "accepted"

    /** 0-based first line of the hunk in the file now. */
    val currentLine: Int get() = maxOf(0, newStart - 1)

    /** "@@ -12,3 +12,5 @@" */
    val header: String get() = "@@ -$oldStart,$oldLines +$newStart,$newLines @@"

    /** One-line preview for lists ("+ def greet():" or "- old line"). */
    fun preview(width: Int = 60): String {
        val pick = added.firstOrNull { it.isNotBlank() } ?: removed.firstOrNull { it.isNotBlank() } ?: ""
        val sign = if (pick in added) "+" else "-"
        val text = pick.trimEnd('\n', '\r').trim()
        return if (text.isEmpty()) sign else "$sign ${if (text.length > width) text.take(width - 1) + "…" else text}"
    }

    companion object {
        fun from(json: JsonObject) = Hunk(
            id = json.str("id"), oldStart = json.int("old_start"), oldLines = json.int("old_lines"),
            newStart = json.int("new_start"), newLines = json.int("new_lines"),
            removed = json.get("removed").lines(), added = json.get("added").lines(),
            status = json.str("status").ifEmpty { "pending" }, json = json,
        )
    }
}

data class ChangedFile(
    val path: String,
    val relative: String,
    val status: String,
    val tooLarge: Boolean,
    val original: String?,
    val added: Int,
    val removed: Int,
    val pending: Int,
    val hunks: List<Hunk>,
) {
    companion object {
        fun from(json: JsonObject) = ChangedFile(
            path = json.str("path"), relative = json.str("relative"), status = json.str("status"),
            tooLarge = json.get("too_large")?.takeIf { it.isJsonPrimitive }?.asBoolean ?: false,
            original = json.get("original")?.takeIf { it.isJsonPrimitive }?.asString,
            added = json.int("added"), removed = json.int("removed"), pending = json.int("pending"),
            hunks = json.getAsJsonArray("hunks")?.mapNotNull { it.takeIf { h -> h.isJsonObject }?.asJsonObject?.let(Hunk::from) } ?: emptyList(),
        )
    }
}

data class Checkpoint(val id: Int, val label: String)

data class Changes(val checkpoint: Checkpoint?, val files: List<ChangedFile>, val pending: Int) {
    companion object {
        fun from(json: JsonObject) = Changes(
            checkpoint = json.get("checkpoint")?.takeIf { it.isJsonObject }?.asJsonObject?.let { Checkpoint(it.int("id"), it.str("label")) },
            files = json.getAsJsonArray("files")?.mapNotNull { it.takeIf { f -> f.isJsonObject }?.asJsonObject?.let(ChangedFile::from) } ?: emptyList(),
            pending = json.int("pending"),
        )
    }
}

/** Older engines (no /api/editor/changes): the restore points of the chat, which can only be undone. */
data class LegacyPoint(val id: Int, val label: String, val files: List<String>) {
    companion object {
        fun from(json: JsonObject) = LegacyPoint(json.int("id"), json.str("label"), json.get("files").lines())
    }
}
