package dev.carlegid.jetbrains.context

import com.intellij.lang.annotation.HighlightSeverity
import com.intellij.openapi.editor.Editor
import com.intellij.openapi.fileEditor.FileDocumentManager
import com.intellij.openapi.project.Project
import com.intellij.openapi.util.TextRange
import dev.carlegid.jetbrains.engine.Prompts

/**
 * Editor context of an action request (port of actionContext in src/code_actions.js of the VS Code extension):
 * the file, the selected lines (or the lines around a problem), the selected text and the problems of the range.
 * Call inside a read action.
 */
object ActionContexts {
    /** Problems (warning and up) whose start is on lines [firstLine]..[lastLine] (0-based). */
    fun problemsOnLines(project: Project, editor: Editor, firstLine: Int, lastLine: Int): List<Prompts.Diagnostic> {
        val document = editor.document
        val file = FileDocumentManager.getInstance().getFile(document) ?: return emptyList()
        return EditorContextCollector.problems(project, document, HighlightSeverity.WEAK_WARNING)
            .filter {
                val line = document.getLineNumber(it.startOffset.coerceIn(0, document.textLength))
                line in firstLine..lastLine
            }
            .map { EditorContextCollector.diagnostic(project, file, document, it) }
    }

    /** The selection of the editor; null when nothing is selected. */
    fun forSelection(project: Project, editor: Editor): Prompts.ActionContext? {
        val selection = editor.selectionModel
        if (!selection.hasSelection()) return null
        val document = editor.document
        val file = FileDocumentManager.getInstance().getFile(document) ?: return null
        val start = document.getLineNumber(selection.selectionStart)
        var end = document.getLineNumber(selection.selectionEnd)
        // A selection ending at the start of a line does not include that line
        if (end > start && selection.selectionEnd == document.getLineStartOffset(end)) end -= 1
        return Prompts.ActionContext(
            file = EditorContextCollector.relativePath(project, file),
            language = file.fileType.name.lowercase(),
            selection = selection.selectedText ?: "",
            startLine = start + 1,
            endLine = end + 1,
            diagnostics = problemsOnLines(project, editor, start, end),
        )
    }

    /** The problems at the caret (or in the selected lines) with three lines of code around them; null when none. */
    fun forProblem(project: Project, editor: Editor): Prompts.ActionContext? {
        val document = editor.document
        val file = FileDocumentManager.getInstance().getFile(document) ?: return null
        val selection = editor.selectionModel
        val start = document.getLineNumber(if (selection.hasSelection()) selection.selectionStart else editor.caretModel.offset)
        val end = document.getLineNumber(if (selection.hasSelection()) selection.selectionEnd else editor.caretModel.offset)
        val problems = problemsOnLines(project, editor, start, end)
        if (problems.isEmpty()) return null
        val lastLine = maxOf(0, document.lineCount - 1)
        val first = maxOf(0, start - 3)
        val last = minOf(lastLine, end + 3)
        val text = document.getText(TextRange(document.getLineStartOffset(first), document.getLineEndOffset(last)))
        return Prompts.ActionContext(
            file = EditorContextCollector.relativePath(project, file),
            language = file.fileType.name.lowercase(),
            selection = text,
            startLine = first + 1,
            endLine = last + 1,
            diagnostics = problems,
        )
    }
}
