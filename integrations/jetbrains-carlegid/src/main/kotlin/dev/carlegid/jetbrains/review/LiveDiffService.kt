package dev.carlegid.jetbrains.review

import com.google.gson.JsonObject
import com.intellij.diff.DiffContentFactory
import com.intellij.diff.DiffManager
import com.intellij.diff.requests.SimpleDiffRequest
import com.intellij.openapi.Disposable
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.application.ReadAction
import com.intellij.openapi.components.Service
import com.intellij.openapi.components.service
import com.intellij.openapi.editor.Document
import com.intellij.openapi.fileEditor.FileDocumentManager
import com.intellij.openapi.fileTypes.FileTypeManager
import com.intellij.openapi.project.Project
import com.intellij.openapi.vfs.LocalFileSystem
import dev.carlegid.jetbrains.core.CarlEgidListener
import dev.carlegid.jetbrains.message
import dev.carlegid.jetbrains.settings.CarlEgidSettings
import java.io.File
import java.nio.file.Paths
import java.util.concurrent.ConcurrentHashMap

/**
 * Live diffs while CarlEgid writes (port of src/live_diff.js of the VS Code extension): as soon as the engine
 * streams a file-editing tool call (edit_file, multi_edit, write_file), the IDE diff viewer shows the file as it
 * is now against the text the tool is about to write, so the permission request is decided on the real change.
 * Further edits of the same file during the turn update the proposed side; at the end of the turn the review
 * (ReviewService, per-hunk accept / reject) takes over. Off with the "live diff" setting.
 */
@Service(Service.Level.PROJECT)
class LiveDiffService(private val project: Project) : Disposable {
    private class Proposal(val document: Document, var proposed: String)

    private val proposals = ConcurrentHashMap<String, Proposal>()      // absolute path -> the proposed side shown

    fun install() {
        project.messageBus.connect(this).subscribe(CarlEgidListener.TOPIC, object : CarlEgidListener {
            override fun engineEvent(event: JsonObject) = onEvent(event)
            override fun turnEnded(ok: Boolean, error: String?, stopped: Boolean) = clear()
            override fun conversationChanged(id: String?) = clear()
        })
    }

    private fun onEvent(event: JsonObject) {
        if (event.get("type")?.asString != "tool_call" || !CarlEgidSettings.getInstance().state.liveDiff) return
        val name = event.get("name")?.takeIf { it.isJsonPrimitive }?.asString ?: return
        if (name !in LiveEdits.EDIT_TOOLS) return
        val arguments = event.get("arguments")?.takeIf { it.isJsonObject }?.asJsonObject ?: return
        val target = arguments.get("path")?.takeIf { it.isJsonPrimitive }?.asString?.trim().orEmpty()
        val path = absolute(target) ?: return
        val current = currentText(path)
        val proposed = LiveEdits.proposedText(name, arguments, current) ?: return
        if (proposed == current) return
        ApplicationManager.getApplication().invokeLater({ show(path, proposed) }, project.disposed)
    }

    private fun absolute(target: String): String? {
        if (target.isEmpty()) return null
        val path = Paths.get(target)
        if (path.isAbsolute) return path.normalize().toString()
        val root = project.basePath ?: return null
        return Paths.get(root, target).normalize().toString()
    }

    /** The editor's text when the file is open (unsaved edits included), else the disk; null when missing. */
    private fun currentText(path: String): String? {
        val file = LocalFileSystem.getInstance().findFileByIoFile(File(path))
        if (file != null) {
            val document = ReadAction.compute<Document?, RuntimeException> { FileDocumentManager.getInstance().getDocument(file) }
            if (document != null) return document.text
        }
        return runCatching { File(path).takeIf { it.isFile }?.readText() }.getOrNull()
    }

    private fun show(path: String, proposed: String) {
        if (project.isDisposed) return
        val existing = proposals[path]
        if (existing != null && existing.document.isWritable) {
            ApplicationManager.getApplication().runWriteAction { existing.document.setText(proposed) }
            existing.proposed = proposed
            return
        }
        val contents = DiffContentFactory.getInstance()
        val name = File(path).name
        val type = FileTypeManager.getInstance().getFileTypeByFileName(name)
        val proposedContent = contents.create(project, proposed, type)
        val virtualFile = LocalFileSystem.getInstance().refreshAndFindFileByIoFile(File(path))
        val now = if (virtualFile != null) contents.create(project, virtualFile) else contents.createEmpty()
        proposals[path] = Proposal(proposedContent.document, proposed)
        val request = SimpleDiffRequest(message("live.diff.title", name), now, proposedContent,
            message("live.diff.now"), message("live.diff.proposed"))
        DiffManager.getInstance().showDiff(project, request)
    }

    private fun clear() {
        proposals.clear()
    }

    override fun dispose() = clear()

    companion object {
        fun getInstance(project: Project): LiveDiffService = project.service()
    }
}
