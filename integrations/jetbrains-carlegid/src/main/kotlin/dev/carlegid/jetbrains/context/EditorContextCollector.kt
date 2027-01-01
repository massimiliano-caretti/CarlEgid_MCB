package dev.carlegid.jetbrains.context

import com.google.gson.JsonArray
import com.google.gson.JsonObject
import com.intellij.codeInsight.daemon.impl.DaemonCodeAnalyzerImpl
import com.intellij.codeInsight.daemon.impl.HighlightInfo
import com.intellij.lang.annotation.HighlightSeverity
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.application.ApplicationNamesInfo
import com.intellij.openapi.application.ModalityState
import com.intellij.openapi.application.ReadAction
import com.intellij.openapi.editor.Document
import com.intellij.openapi.editor.Editor
import com.intellij.openapi.fileEditor.FileDocumentManager
import com.intellij.openapi.fileEditor.FileEditorManager
import com.intellij.openapi.project.Project
import com.intellij.openapi.project.guessProjectDir
import com.intellij.openapi.vfs.VfsUtilCore
import com.intellij.openapi.vfs.VirtualFile
import dev.carlegid.jetbrains.engine.Prompts
import java.awt.Point

/**
 * Editor context sent to the engine (POST /api/editor/context), the same shape as the VS Code extension
 * (src/editor_context.js): workspace, active file, language, selection, visible lines, problems and open files, plus
 * the name of the IDE ("editor": the engine tells the model "what the user is looking at in PyCharm").
 * CarlEgid uses it in coding requests ("this function", "the error I see").
 */
object EditorContextCollector {
    const val MAX_SELECTION_CHARS = 4000
    const val MAX_DIAGNOSTICS = 40

    fun relativePath(project: Project, file: VirtualFile): String {
        val root = project.guessProjectDir() ?: return file.path
        return VfsUtilCore.getRelativePath(file, root) ?: file.path
    }

    fun severity(info: HighlightInfo): String = when {
        info.severity >= HighlightSeverity.ERROR -> "error"
        info.severity >= HighlightSeverity.WEAK_WARNING -> "warning"
        else -> "info"
    }

    /** Problems the IDE shows in a document (inspections, compiler, annotators), from [minSeverity] up. Read action. */
    fun problems(project: Project, document: Document, minSeverity: HighlightSeverity): List<HighlightInfo> =
        DaemonCodeAnalyzerImpl.getHighlights(document, minSeverity, project).filter { !it.description.isNullOrBlank() }

    fun diagnostic(project: Project, file: VirtualFile, document: Document, info: HighlightInfo): Prompts.Diagnostic {
        val offset = info.startOffset.coerceIn(0, document.textLength)
        return Prompts.Diagnostic(
            file = relativePath(project, file),
            line = document.getLineNumber(offset) + 1,
            severity = severity(info),
            message = info.description ?: "",
            source = info.inspectionToolId ?: "",
        )
    }

    private fun Prompts.Diagnostic.toJson() = JsonObject().apply {
        addProperty("file", file)
        addProperty("line", line)
        addProperty("severity", severity)
        addProperty("message", message)
        addProperty("source", source)
    }

    /** The context now. EDT, inside a read action. */
    fun collect(project: Project): JsonObject {
        val context = JsonObject()
        context.addProperty("workspace", project.basePath ?: "")
        context.addProperty("editor", ApplicationNamesInfo.getInstance().fullProductName)      // "PyCharm", "WebStorm"...
        val manager = FileEditorManager.getInstance(project)
        val openFiles = JsonArray()
        manager.openFiles.filter { it.isInLocalFileSystem }.forEach { openFiles.add(relativePath(project, it)) }
        context.add("open_files", openFiles)

        val editor: Editor? = manager.selectedTextEditor
        val activeFile = editor?.let { FileDocumentManager.getInstance().getFile(it.document) }?.takeIf { it.isInLocalFileSystem }
        if (editor != null && activeFile != null) {
            val document = editor.document
            context.addProperty("file", activeFile.path)
            context.addProperty("language", activeFile.fileType.name.lowercase())
            val selection = editor.selectionModel
            if (selection.hasSelection()) {
                context.add("selection", JsonObject().apply {
                    addProperty("start_line", document.getLineNumber(selection.selectionStart) + 1)
                    addProperty("end_line", document.getLineNumber(selection.selectionEnd) + 1)
                    addProperty("text", (selection.selectedText ?: "").take(MAX_SELECTION_CHARS))
                })
            }
            val area = editor.scrollingModel.visibleArea
            if (area.height > 0) {
                val first = editor.xyToLogicalPosition(Point(0, area.y)).line
                val last = editor.xyToLogicalPosition(Point(0, area.y + area.height)).line
                context.add("visible", JsonObject().apply {
                    addProperty("start_line", first + 1)
                    addProperty("end_line", minOf(last + 1, document.lineCount.coerceAtLeast(1)))
                })
            }
        }

        // Problems: errors and warnings of the active file first, then the errors of the other open files
        val diagnostics = JsonArray()
        val documents = FileDocumentManager.getInstance()
        val ordered = listOfNotNull(activeFile) + manager.openFiles.filter { it != activeFile && it.isInLocalFileSystem }
        for (file in ordered) {
            if (diagnostics.size() >= MAX_DIAGNOSTICS) break
            val document = documents.getCachedDocument(file) ?: continue
            val minimum = if (file == activeFile) HighlightSeverity.WEAK_WARNING else HighlightSeverity.ERROR
            for (info in problems(project, document, minimum)) {
                if (diagnostics.size() >= MAX_DIAGNOSTICS) break
                diagnostics.add(diagnostic(project, file, document, info).toJson())
            }
        }
        context.add("diagnostics", diagnostics)
        return context
    }

    /** The context collected on the EDT, from any thread; null when the project is closing. */
    fun collectOnEdt(project: Project): JsonObject? {
        var result: JsonObject? = null
        val task = Runnable {
            if (!project.isDisposed) result = ReadAction.compute<JsonObject, RuntimeException> { collect(project) }
        }
        val application = ApplicationManager.getApplication()
        if (application.isDispatchThread) task.run() else application.invokeAndWait(task, ModalityState.any())
        return result
    }
}
