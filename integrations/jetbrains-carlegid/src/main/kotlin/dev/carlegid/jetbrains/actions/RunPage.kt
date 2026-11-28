package dev.carlegid.jetbrains.actions

import com.google.gson.JsonElement
import com.google.gson.JsonObject
import com.intellij.ide.BrowserUtil
import com.intellij.notification.NotificationGroupManager
import com.intellij.notification.NotificationType
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.project.Project
import com.intellij.openapi.ui.DialogWrapper
import com.intellij.ui.components.JBScrollPane
import com.intellij.util.ui.HTMLEditorKitBuilder
import com.intellij.util.ui.JBUI
import dev.carlegid.jetbrains.core.CarlEgidProject
import dev.carlegid.jetbrains.core.PermissionNotifier
import dev.carlegid.jetbrains.engine.Activity
import dev.carlegid.jetbrains.engine.EngineError
import dev.carlegid.jetbrains.message
import dev.carlegid.jetbrains.toolwindow.PermissionStrip
import java.awt.event.ActionEvent
import javax.swing.Action
import javax.swing.JComponent
import javax.swing.JEditorPane
import dev.carlegid.jetbrains.core.background

/**
 * "Open the Run page": what happened in the latest turn of the chat, step by step (GET /api/runs/{chat} and
 * /api/runs/{chat}/run/{id}, as src/run_page.js of the VS Code extension): status, summary, the timeline of model
 * calls, tools, patches and tests. The full Run page is in the web interface (button).
 */
object RunPage {
    private const val MAX_TIMELINE = 400

    fun open(project: Project, carlegid: CarlEgidProject) {
        val id = carlegid.conversationId
        if (id == null) {
            notify(project, message("review.no.chat"), NotificationType.INFORMATION)
            return
        }
        background {
            try {
                val runs = carlegid.client.request("/api/runs/$id")?.takeIf { it.isJsonArray }?.asJsonArray
                val last = runs?.lastOrNull()?.takeIf { it.isJsonObject }?.asJsonObject
                val lastId = last?.s("id").orEmpty()                  // a run without an id cannot be opened
                if (lastId.isEmpty()) {
                    notify(project, message("run.none"), NotificationType.INFORMATION)
                    return@background
                }
                val runId = java.net.URLEncoder.encode(lastId, Charsets.UTF_8)
                val view = carlegid.client.requestObject("/api/runs/$id/run/$runId")
                val html = render(view)
                ApplicationManager.getApplication().invokeLater {
                    if (!project.isDisposed) RunDialog(project, html, carlegid.interfaceUrl()).show()
                }
            } catch (failure: EngineError) {
                notify(project, message("error.engine", failure.message ?: ""), NotificationType.ERROR)
            }
        }
    }

    private fun notify(project: Project, text: String, type: NotificationType) {
        NotificationGroupManager.getInstance().getNotificationGroup(PermissionNotifier.NOTIFICATION_GROUP)
            .createNotification(text, type).notify(project)
    }

    private fun JsonObject.s(name: String): String = get(name)?.let { if (it.isJsonPrimitive) it.asString else if (it.isJsonNull) "" else it.toString() } ?: ""
    private fun JsonObject.n(name: String): Double? = get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isNumber }?.asDouble
    private fun JsonObject.b(name: String): Boolean? = get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isBoolean }?.asBoolean
    private fun e(text: String) = PermissionStrip.esc(text)

    private fun row(event: JsonObject): String {
        fun cells(icon: String, what: String, detail: String, bad: Boolean = false) =
            "<tr><td>$icon</td><td>${e(what)}</td><td>${if (bad) "<font color='#c0392b'>" else ""}${e(detail)}${if (bad) "</font>" else ""}</td></tr>"
        return when (event.s("kind")) {
            "model_call" -> cells("🧠", event.s("model"), listOf(
                event.n("prompt_tokens")?.let { "${Activity.formatTokens(it)} in" },
                event.n("eval_tokens")?.let { "${Activity.formatTokens(it)} out" },
                event.s("duration_s").takeIf { it.isNotEmpty() }?.let { "${it}s" },
            ).filterNotNull().joinToString(" · "))
            "tool" -> cells("⚙", event.s("name"), event.s("arguments").take(160) + if (event.b("denied") == true) " " + message("run.denied") else "",
                bad = event.b("ok") == false)
            "patch" -> cells("✎", event.s("path").ifEmpty { event.s("files") }, "+${event.s("added")} −${event.s("removed")}")
            "test" -> {
                val ok = event.b("ok") == true
                cells("🧪", event.s("source"), (if (ok) message("run.tests.passed") else message("run.tests.failed")) + " · ${event.s("passed")}", bad = !ok)
            }
            "decision" -> cells("◆", event.s("type"), event.s("text"))
            "error" -> cells("✖", message("run.error"), event.s("text"), bad = true)
            "stop" -> cells("■", event.s("status"), event.s("detail"))
            else -> ""
        }
    }

    fun render(view: JsonObject): String {
        val run = view.getAsJsonObject("run") ?: JsonObject()
        val summary = view.getAsJsonObject("summary") ?: JsonObject()
        val timeline = view.getAsJsonArray("timeline")?.take(MAX_TIMELINE)?.mapNotNull { it.takeIf(JsonElement::isJsonObject)?.asJsonObject } ?: emptyList()
        return buildString {
            append("<html><body>")
            append("<h2>").append(e(message("run.title"))).append(": ").append(e(run.s("request").take(160))).append("</h2>")
            append("<p><font color='gray'>").append(e(listOf(run.s("status"), run.s("model"), run.s("started_at")).filter { it.isNotEmpty() }.joinToString(" · ")))
            append("</font></p><p>")
            append(e(message("run.summary", summary.s("model_calls").ifEmpty { "0" }, summary.s("tool_calls").ifEmpty { "0" },
                summary.s("patches").ifEmpty { "0" }, summary.s("tests").ifEmpty { "0" }, summary.s("errors").ifEmpty { "0" })))
            append("</p><h3>").append(e(message("run.timeline"))).append("</h3><table>")
            timeline.forEach { append(row(it)) }
            append("</table>")
            view.getAsJsonArray("notes")?.forEach { append("<p><font color='gray'>").append(e(if (it.isJsonPrimitive) it.asString else it.toString())).append("</font></p>") }
            append("</body></html>")
        }
    }

    private class RunDialog(project: Project, private val html: String, private val browserUrl: String) : DialogWrapper(project, false) {
        init {
            title = message("run.dialog.title")
            isModal = false
            init()
        }

        override fun createCenterPanel(): JComponent {
            val pane = JEditorPane().apply {
                editorKit = HTMLEditorKitBuilder.simple()
                isEditable = false
                text = html
                caretPosition = 0
            }
            return JBScrollPane(pane).apply { preferredSize = JBUI.size(760, 560) }
        }

        override fun createActions(): Array<Action> = arrayOf(object : DialogWrapperAction(message("run.open.browser")) {
            override fun doAction(e: ActionEvent?) = BrowserUtil.browse(browserUrl)
        }, okAction)
    }
}
