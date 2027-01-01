package dev.carlegid.jetbrains.engine

/**
 * Requests sent to CarlEgid by the actions of the plugin: the same texts as the VS Code extension
 * (integrations/vscode-carlegid/lib/prompts.js; tests/test_jetbrains_plugin.py checks they stay identical).
 *
 * The message carries the editor context explicitly (file, lines, selection, problems) so the request is
 * self-contained in the chat history; the same context also goes to POST /api/editor/context.
 * The requests are in English (the model's working language); CarlEgid answers in the language of the plugin
 * (the "language" field of /api/chat).
 */
object Prompts {
    const val MAX_SELECTION_CHARS = 6000
    const val MAX_DIAGNOSTICS = 12

    val ACTIONS: Map<String, String> = linkedMapOf(
        "explain" to "Explain what this code does, step by step, and point out anything surprising. Do not change any file.",
        "refactor" to "Refactor this code to make it clearer and simpler without changing its behaviour. Keep the public " +
            "interface, then run the relevant tests.",
        "tests" to "Write tests for this code (cover the normal cases, the edge cases and the error paths), put them where " +
            "the project keeps its tests and run them.",
        "bugs" to "Find bugs in this code: check edge cases, error handling, off-by-one errors, resource leaks and wrong " +
            "assumptions. Report each problem with its line and a concrete failing input; do not change files unless " +
            "I ask.",
        "fix" to "Fix this problem reported by the editor. Find the root cause, make the smallest correct change and verify it.",
    )

    /** A problem reported by the IDE (inspection, compiler, linter). */
    data class Diagnostic(val file: String, val line: Int, val severity: String, val message: String, val source: String = "")

    /** What a request is about: file (relative), 1-based lines, selected text (or the lines around a problem). */
    data class ActionContext(
        val file: String,
        val language: String,
        val selection: String,
        val startLine: Int,
        val endLine: Int,
        val diagnostics: List<Diagnostic>,
    )

    fun fence(text: String, language: String): String {
        // longer than any run of backticks in the text, so the block cannot be closed from inside
        val longest = Regex("`+").findAll(text).maxOfOrNull { it.value.length } ?: 0
        val ticks = "`".repeat(maxOf(3, longest + 1))
        return "$ticks$language\n$text\n$ticks"
    }

    fun diagnosticLine(d: Diagnostic): String {
        val where = d.file + if (d.line > 0) ":${d.line}" else ""
        val source = if (d.source.isNotEmpty()) " (${d.source})" else ""
        return "- $where [${d.severity.ifEmpty { "error" }}] ${d.message.take(300)}$source"
    }

    /** The message of an action: explain | refactor | tests | bugs | fix. */
    fun buildActionPrompt(kind: String, context: ActionContext): String {
        val task = ACTIONS[kind] ?: throw IllegalArgumentException("Unknown action: $kind")
        val parts = mutableListOf(task)
        if (context.file.isNotEmpty()) {
            val lines = if (context.startLine > 0) " (lines ${context.startLine}-${maxOf(context.endLine, context.startLine)})" else ""
            parts.add("File: ${context.file}$lines")
        }
        if (context.selection.isNotBlank()) {
            val shown = if (context.selection.length > MAX_SELECTION_CHARS)
                context.selection.take(MAX_SELECTION_CHARS) + "\n… (selection truncated)" else context.selection
            parts.add(fence(shown, context.language))
        }
        val diagnostics = context.diagnostics.take(MAX_DIAGNOSTICS)
        if (diagnostics.isNotEmpty()) {
            parts.add("Problems reported by the editor:\n" + diagnostics.joinToString("\n", transform = ::diagnosticLine))
        }
        return parts.joinToString("\n\n")
    }

    fun workspaceVerificationPrompt(folder: String): String =
        "Verify this workspace" + (if (folder.isNotEmpty()) " ($folder)" else "") + ": run the test suite and the static and security " +
            "checks of the project, then report every problem with its file:line. Do not change any file."
}
