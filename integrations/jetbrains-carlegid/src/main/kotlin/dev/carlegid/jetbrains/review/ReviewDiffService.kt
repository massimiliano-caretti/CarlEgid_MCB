package dev.carlegid.jetbrains.review

import com.google.gson.JsonArray
import com.google.gson.JsonObject
import com.intellij.notification.NotificationGroupManager
import com.intellij.notification.NotificationType
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.components.Service
import com.intellij.openapi.components.service
import com.intellij.openapi.fileEditor.OpenFileDescriptor
import com.intellij.openapi.progress.ProgressIndicator
import com.intellij.openapi.progress.Task
import com.intellij.openapi.project.Project
import com.intellij.openapi.ui.popup.JBPopupFactory
import com.intellij.openapi.vfs.LocalFileSystem
import com.intellij.ui.SimpleListCellRenderer
import dev.carlegid.jetbrains.core.CarlEgidProject
import dev.carlegid.jetbrains.core.PermissionNotifier
import dev.carlegid.jetbrains.engine.EngineError
import dev.carlegid.jetbrains.message
import java.io.File
import java.time.Duration

/**
 * "Review my diff" (port of src/review_diff.js of the VS Code extension): the uncommitted changes of the project
 * (working tree against HEAD, new files included) reviewed by CarlEgid's independent reviewer, outside a chat
 * turn. The findings are listed in a popup that navigates to file and line; nothing is changed in the files.
 * Engine: POST /api/editor/review-diff (capability "review_diff").
 */
@Service(Service.Level.PROJECT)
class ReviewDiffService(private val project: Project) {
    data class Finding(val severity: String, val text: String, val file: String, val line: Int) {
        val label: String get() = "$severity: $text" + (if (file.isNotEmpty()) "  (${File(file).name}:$line)" else "")
    }

    private val carlegid get() = CarlEgidProject.getInstance(project)

    @Volatile
    private var running = false

    fun review() {
        if (running) {
            notify(message("review.ondemand.running"))
            return
        }
        val root = carlegid.workspaceFolder()
        if (root.isEmpty()) {
            notify(message("review.ondemand.no.project"), NotificationType.WARNING)
            return
        }
        running = true
        object : Task.Backgroundable(project, message("review.ondemand.progress"), false) {
            override fun run(indicator: ProgressIndicator) {
                indicator.isIndeterminate = true
                val result = try {
                    if (!carlegid.client.has("review_diff")) {
                        notify(message("review.ondemand.needs.engine"), NotificationType.WARNING)
                        return
                    }
                    val body = JsonObject().apply {
                        carlegid.conversationId?.let { addProperty("conversation_id", it) }
                        addProperty("path", root)
                    }
                    carlegid.client.request("/api/editor/review-diff", "POST", body, Duration.ofMinutes(15))
                        ?.takeIf { it.isJsonObject }?.asJsonObject ?: JsonObject()
                } catch (failure: EngineError) {
                    notify(message("error.engine", failure.message ?: ""), NotificationType.ERROR)
                    return
                } finally {
                    running = false
                }
                ApplicationManager.getApplication().invokeLater({ show(result) }, project.disposed)
            }
        }.queue()
    }

    /** A primitive field as text, null when missing, null (JsonNull) or not a primitive (asString would throw). */
    private fun JsonObject.text(name: String): String? = get(name)?.takeIf { it.isJsonPrimitive }?.asString

    private fun show(result: JsonObject) {
        val findings = (result.get("findings")?.takeIf { it.isJsonArray }?.asJsonArray ?: JsonArray())
            .mapNotNull { it.takeIf { f -> f.isJsonObject }?.asJsonObject?.let(::finding) }
        if (result.get("ran")?.takeIf { it.isJsonPrimitive }?.asBoolean != true) {
            notify(result.text("summary")?.takeIf { it.isNotBlank() } ?: message("review.ondemand.none"))
            return
        }
        if (findings.isEmpty()) {
            notify(message("review.ondemand.clean", result.text("model") ?: "?", result.text("seconds") ?: "?"))
            return
        }
        JBPopupFactory.getInstance().createPopupChooserBuilder(findings)
            .setTitle(message("review.ondemand.found", findings.size.toString()))
            .setRenderer(SimpleListCellRenderer.create("") { finding -> finding.label })
            .setItemChosenCallback { open(it) }
            .createPopup()
            .showCenteredInCurrentWindow(project)
    }

    private fun finding(json: JsonObject): Finding = Finding(
        json.text("severity") ?: "",
        json.text("message") ?: "",
        json.text("file") ?: "",
        json.get("line")?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isNumber }?.asInt ?: 1,
    )

    private fun open(finding: Finding) {
        if (finding.file.isEmpty()) return
        val file = LocalFileSystem.getInstance().refreshAndFindFileByIoFile(File(finding.file)) ?: return
        OpenFileDescriptor(project, file, maxOf(0, finding.line - 1), 0).navigate(true)
    }

    private fun notify(text: String, type: NotificationType = NotificationType.INFORMATION) {
        NotificationGroupManager.getInstance().getNotificationGroup(PermissionNotifier.NOTIFICATION_GROUP)
            .createNotification(text, type).notify(project)
    }

    companion object {
        fun getInstance(project: Project): ReviewDiffService = project.service()
    }
}
