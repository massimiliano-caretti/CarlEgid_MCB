package dev.carlegid.jetbrains.review

import com.google.gson.JsonArray
import com.google.gson.JsonObject
import com.intellij.diff.DiffContentFactory
import com.intellij.diff.DiffManager
import com.intellij.diff.requests.SimpleDiffRequest
import com.intellij.diff.util.DiffUserDataKeys
import com.intellij.diff.util.Side
import com.intellij.notification.NotificationGroupManager
import com.intellij.notification.NotificationType
import com.intellij.openapi.Disposable
import com.intellij.openapi.actionSystem.AnAction
import com.intellij.openapi.actionSystem.AnActionEvent
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.components.Service
import com.intellij.openapi.components.service
import com.intellij.openapi.fileEditor.FileDocumentManager
import com.intellij.openapi.fileTypes.FileTypeManager
import com.intellij.openapi.project.DumbAwareAction
import com.intellij.openapi.project.Project
import com.intellij.openapi.ui.Messages
import com.intellij.openapi.util.Pair
import com.intellij.openapi.vfs.LocalFileSystem
import com.intellij.openapi.vfs.VirtualFile
import com.intellij.ui.EditorNotifications
import dev.carlegid.jetbrains.core.CarlEgidListener
import dev.carlegid.jetbrains.core.CarlEgidProject
import dev.carlegid.jetbrains.core.PermissionNotifier
import dev.carlegid.jetbrains.engine.EngineError
import dev.carlegid.jetbrains.message
import java.io.File
import java.nio.file.Paths
import java.util.concurrent.atomic.AtomicInteger
import dev.carlegid.jetbrains.core.background

/**
 * Review of the files CarlEgid changed in the project (port of src/review.js of the VS Code extension):
 *  - the Changes tab lists the files of the latest turn that changed files, each with its hunks;
 *  - a file opens in the IDE diff viewer: original (from the turn's restore point) and the file now, scrolled to the
 *    chosen hunk, with Accept file / Reject file in the diff toolbar;
 *  - every hunk can be accepted or rejected: rejecting restores that part of the original from the restore point and
 *    the engine tells the agent at its next turn; Accept all / Reject all / Undo the whole turn act on every file.
 *
 * Engine endpoints: /api/editor/changes/... (engine/api/routes/files/editor.py). An older engine without them still gets
 * the restore points with "Undo" (POST /api/conversations/{chat}/checkpoints/{id}/restore).
 */
@Service(Service.Level.PROJECT)
class ReviewService(private val project: Project) : Disposable {
    private val carlegid get() = CarlEgidProject.getInstance(project)

    @Volatile
    var changes: Changes? = null
        private set

    @Volatile
    var legacyPoints: List<LegacyPoint>? = null
        private set

    @Volatile
    var error: String = ""
        private set

    init {
        project.messageBus.connect(this).subscribe(CarlEgidListener.TOPIC, object : CarlEgidListener {
            override fun turnEnded(ok: Boolean, error: String?, stopped: Boolean) = refresh()
            override fun conversationChanged(id: String?) = refresh()
        })
    }

    val pending: Int get() = changes?.pending ?: 0

    fun checkpointId(): Int? = changes?.checkpoint?.id

    fun fileFor(path: String): ChangedFile? {
        val wanted = runCatching { Paths.get(path).toAbsolutePath().normalize() }.getOrNull()
        return changes?.files?.firstOrNull { file ->
            file.relative == path || runCatching { Paths.get(file.path).toAbsolutePath().normalize() == wanted }.getOrDefault(false)
        }
    }

    /** Number of the latest refresh: an older one answering later (turn end and chat change overlap) is dropped. */
    private val refreshSeq = AtomicInteger()

    /** Reloads the changes (background thread), then refreshes the files on disk the engine changed. */
    fun refresh() {
        val seq = refreshSeq.incrementAndGet()
        background {
            val id = carlegid.conversationId
            var newChanges: Changes? = null
            var newLegacy: List<LegacyPoint>? = null
            var newError = ""
            if (id != null) {
                try {
                    if (carlegid.client.has("changes")) {
                        newChanges = Changes.from(carlegid.client.requestObject("/api/editor/changes/$id"))
                    } else {
                        val points = carlegid.client.request("/api/conversations/$id/checkpoints")
                        newLegacy = (points as? JsonArray ?: JsonArray()).mapNotNull { it.takeIf { p -> p.isJsonObject }?.asJsonObject?.let(LegacyPoint::from) }
                    }
                } catch (failure: EngineError) {
                    newError = failure.message ?: ""
                    if (failure.status != 404) newChanges = changes          // engine not reachable: keep what is shown
                } catch (failure: RuntimeException) {
                    // An answer that is not the JSON expected (JsonParseException, IllegalStateException): keep what is shown
                    newError = failure.message ?: failure.javaClass.simpleName
                    newChanges = changes
                }
            }
            if (carlegid.conversationId != id) return@background         // another chat meanwhile: its own refresh shows it
            if (seq != refreshSeq.get()) return@background                 // a newer refresh meanwhile: its answer is shown
            changes = newChanges
            legacyPoints = newLegacy
            error = newError
            reloadFromDisk(newChanges?.files?.map { it.path } ?: emptyList())
            ApplicationManager.getApplication().invokeLater {
                if (project.isDisposed) return@invokeLater
                EditorNotifications.getInstance(project).updateAllNotifications()
            }
            carlegid.publish { it.reviewRefreshed() }
        }
    }

    /** The engine wrote the files: the IDE reloads them (also files it created). */
    private fun reloadFromDisk(paths: List<String>) {
        if (paths.isEmpty()) return
        val fileSystem = LocalFileSystem.getInstance()
        val files = paths.mapNotNull { fileSystem.refreshAndFindFileByIoFile(File(it)) }
        if (files.isNotEmpty()) fileSystem.refreshFiles(files, true, false, null)
        paths.mapNotNull { File(it).parentFile }.distinct().forEach { fileSystem.refreshAndFindFileByIoFile(it)?.refresh(true, false) }
    }

    // ------------------------------------------------------------------ diff viewer
    fun openDiff(file: ChangedFile, hunk: Hunk? = null) {
        val contents = DiffContentFactory.getInstance()
        val virtualFile: VirtualFile? = LocalFileSystem.getInstance().refreshAndFindFileByIoFile(File(file.path))
        val name = File(file.path).name
        val type = virtualFile?.fileType ?: FileTypeManager.getInstance().getFileTypeByFileName(name)
        val before = if (file.original != null) contents.create(project, file.original, type) else contents.createEmpty()
        val now = if (virtualFile != null && file.status != "deleted") contents.create(project, virtualFile) else contents.createEmpty()
        val request = SimpleDiffRequest(message("review.diff.title", name), before, now,
            message("review.diff.before"), message("review.diff.now"))
        if (hunk != null) request.putUserData(DiffUserDataKeys.SCROLL_TO_LINE, Pair.create(Side.RIGHT, hunk.currentLine))
        request.putUserData(DiffUserDataKeys.CONTEXT_ACTIONS, listOf<AnAction>(
            object : DumbAwareAction(message("review.accept.file"), null, com.intellij.icons.AllIcons.Actions.Checked) {
                override fun actionPerformed(e: AnActionEvent) = acceptFile(file)
            },
            object : DumbAwareAction(message("review.reject.file"), null, com.intellij.icons.AllIcons.Actions.Rollback) {
                override fun actionPerformed(e: AnActionEvent) = rejectFile(file)
            },
        ))
        DiffManager.getInstance().showDiff(project, request)
    }

    fun openDiff(path: String, hunkId: String? = null) {
        val file = fileFor(path)
        if (file == null) {
            notify(message("review.not.changed"), NotificationType.INFORMATION)
            return
        }
        openDiff(file, file.hunks.firstOrNull { it.id == hunkId })
    }

    // ------------------------------------------------------------------ actions (EDT: they may ask the user)
    /** No turn running, and the file saved (the engine reads it from disk). */
    private fun ready(file: ChangedFile?): Boolean {
        if (carlegid.busy) {
            Messages.showWarningDialog(project, message("chat.wait"), "CarlEgid")
            return false
        }
        if (file == null) return true
        val virtualFile = LocalFileSystem.getInstance().findFileByIoFile(File(file.path)) ?: return true
        val documents = FileDocumentManager.getInstance()
        val document = documents.getCachedDocument(virtualFile) ?: return true
        if (!documents.isDocumentUnsaved(document)) return true
        val answer = Messages.showYesNoDialog(project, message("review.unsaved", virtualFile.name), "CarlEgid",
            message("review.save.continue"), Messages.getCancelButton(), Messages.getWarningIcon())
        if (answer != Messages.YES) return false
        documents.saveDocument(document)
        return true
    }

    private fun post(action: String, body: JsonObject) {
        val id = carlegid.conversationId ?: return
        background {
            try {
                carlegid.client.request("/api/editor/changes/$id/$action", "POST", body)
            } catch (failure: EngineError) {
                notify(message("error.engine", failure.message ?: ""), NotificationType.ERROR)
            } finally {
                refresh()
            }
        }
    }

    private fun body(path: String? = null) = JsonObject().apply {
        path?.let { addProperty("path", it) }
        checkpointId()?.let { addProperty("checkpoint", it) }
    }

    fun acceptHunk(file: ChangedFile, hunk: Hunk) {
        post("accept", body(file.path).apply { add("hunk_ids", JsonArray().apply { add(hunk.id) }) })
    }

    fun rejectHunk(file: ChangedFile, hunk: Hunk) {
        if (!ready(file)) return
        post("reject", body(file.path).apply {
            addProperty("hunk_id", hunk.id)
            add("hunk", hunk.json)
        })
    }

    fun acceptFile(file: ChangedFile) = post("accept", body(file.path))

    fun rejectFile(file: ChangedFile) {
        if (!ready(file)) return
        val name = File(file.path).name
        val question = if (file.status == "added") message("review.reject.file.added", name) else message("review.reject.file.question", name)
        val answer = Messages.showYesNoDialog(project, question, "CarlEgid", message("review.reject.file"),
            Messages.getCancelButton(), Messages.getWarningIcon())
        if (answer == Messages.YES) post("reject", body(file.path))
    }

    fun acceptAll() {
        if (changes?.checkpoint != null) post("accept", body())
    }

    fun rejectAll() {
        val current = changes ?: return
        if (current.checkpoint == null) return
        for (file in current.files) if (!ready(file)) return
        val answer = Messages.showYesNoDialog(project, message("review.reject.all.question"), "CarlEgid",
            message("review.reject.all"), Messages.getCancelButton(), Messages.getWarningIcon())
        if (answer == Messages.YES) post("reject", body())
    }

    /** The whole turn (restore point) undone, also the changes of later turns, as the Undo button of the web interface. */
    fun undoTurn(checkpoint: Int? = null) {
        val id = carlegid.conversationId
        val point = checkpoint ?: checkpointId() ?: legacyPoints?.firstOrNull()?.id
        if (id == null || point == null) {
            notify(message("review.none"), NotificationType.INFORMATION)
            return
        }
        if (!ready(null)) return
        val answer = Messages.showYesNoDialog(project, message("review.undo.question", point), "CarlEgid",
            message("review.undo"), Messages.getCancelButton(), Messages.getWarningIcon())
        if (answer != Messages.YES) return
        background {
            try {
                val result = if (carlegid.client.has("undo_turn")) {
                    carlegid.client.requestObject("/api/editor/changes/$id/undo", "POST", JsonObject().apply { addProperty("checkpoint", point) })
                } else {
                    carlegid.client.requestObject("/api/conversations/$id/checkpoints/$point/restore", "POST")
                }
                val restored = result.getAsJsonArray("restored")?.size() ?: 0
                notify(message("review.restored", restored), NotificationType.INFORMATION)
            } catch (failure: EngineError) {
                notify(message("error.engine", failure.message ?: ""), NotificationType.ERROR)
            } finally {
                refresh()
            }
        }
    }

    private fun notify(text: String, type: NotificationType) {
        NotificationGroupManager.getInstance().getNotificationGroup(PermissionNotifier.NOTIFICATION_GROUP)
            .createNotification(text, type).notify(project)
    }

    override fun dispose() {}

    companion object {
        fun getInstance(project: Project): ReviewService = project.service()
    }
}
