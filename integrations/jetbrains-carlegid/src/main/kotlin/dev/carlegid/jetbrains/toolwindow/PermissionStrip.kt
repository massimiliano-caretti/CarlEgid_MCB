package dev.carlegid.jetbrains.toolwindow

import com.google.gson.JsonObject
import com.intellij.openapi.Disposable
import com.intellij.openapi.project.Project
import com.intellij.openapi.ui.Messages
import com.intellij.ui.JBColor
import com.intellij.ui.components.JBLabel
import com.intellij.util.ui.JBUI
import com.intellij.util.ui.UIUtil
import dev.carlegid.jetbrains.core.CarlEgidListener
import dev.carlegid.jetbrains.core.CarlEgidProject
import dev.carlegid.jetbrains.core.PermissionChoices
import dev.carlegid.jetbrains.message
import java.awt.BorderLayout
import java.awt.FlowLayout
import javax.swing.BoxLayout
import javax.swing.JButton
import javax.swing.JPanel

/**
 * Permission requests of the turns started from the IDE, above the chat (Swing or web): one card per request with
 * the decisions the engine accepts, each an explicit button. Nothing is ever approved automatically; a destructive
 * action is asked once more in a dialog before "Yes, do it" is sent.
 */
class PermissionStrip(private val project: Project, parent: Disposable) : JPanel() {
    private val carlegid = CarlEgidProject.getInstance(project)
    private val cards = LinkedHashMap<String, JPanel>()

    init {
        layout = BoxLayout(this, BoxLayout.Y_AXIS)
        isVisible = false
        project.messageBus.connect(parent).subscribe(CarlEgidListener.TOPIC, object : CarlEgidListener {
            override fun engineEvent(event: JsonObject) {
                when (event.get("type")?.asString) {
                    "permission_request" -> addRequest(event)
                    "permission_resolved" -> event.get("request_id")?.asString?.let { removeRequest(it) }
                }
            }

            override fun turnEnded(ok: Boolean, error: String?, stopped: Boolean) = clear()
        })
        carlegid.pendingPermissions.values.forEach { addRequest(it) }
    }

    private fun addRequest(event: JsonObject) {
        val requestId = event.get("request_id")?.asString ?: return
        if (cards.containsKey(requestId)) return
        val card = JPanel(BorderLayout()).apply {
            border = javax.swing.BorderFactory.createCompoundBorder(JBUI.Borders.customLine(JBColor.ORANGE, 1), JBUI.Borders.empty(6))
            background = UIUtil.getPanelBackground()
        }
        val tool = event.get("tool")?.takeIf { it.isJsonPrimitive }?.asString ?: ""
        val summary = event.get("summary")?.takeIf { it.isJsonPrimitive }?.asString ?: ""
        val warning = event.get("warning")?.takeIf { it.isJsonPrimitive }?.asString ?: ""
        val items = event.getAsJsonObject("destructive")?.getAsJsonArray("items")?.mapNotNull {
            val item = it.takeIf { i -> i.isJsonObject }?.asJsonObject ?: return@mapNotNull null
            listOf(item.get("title"), item.get("command")).mapNotNull { e -> e?.takeIf { p -> p.isJsonPrimitive }?.asString }.joinToString(": ")
        } ?: emptyList()
        val html = buildString {
            append("<html><b>").append(esc(message("permission.title"))).append("</b> <code>").append(esc(tool)).append("</code>")
            if (warning.isNotEmpty()) append("<br><font color='#c0392b'>").append(esc(warning)).append("</font>")
            items.take(10).forEach { append("<br>• ").append(esc(it)) }
            append("<br>").append(esc(summary.take(1200)).replace("\n", "<br>")).append("</html>")
        }
        card.add(JBLabel(html).apply { setCopyable(true) }, BorderLayout.CENTER)
        val buttons = JPanel(FlowLayout(FlowLayout.RIGHT, 4, 0)).apply { isOpaque = false }
        for (choice in PermissionChoices.choices(event)) {
            buttons.add(JButton(choice.label).apply {
                if (choice.primary) putClientProperty("JButton.buttonType", "default")
                if (choice.danger) foreground = JBColor.RED
                addActionListener { decide(requestId, choice.decision) }
            })
        }
        card.add(buttons, BorderLayout.SOUTH)
        cards[requestId] = card
        add(card)
        isVisible = true
        revalidate()
        repaint()
    }

    private fun decide(requestId: String, decision: String) {
        if (decision == "confirm_destructive") {
            val answer = Messages.showYesNoDialog(project, message("permission.confirm.destructive"), "CarlEgid",
                message("permission.yes.do.it"), message("permission.no"), Messages.getWarningIcon())
            if (answer != Messages.YES) return
        }
        carlegid.decide(requestId, decision)
        removeRequest(requestId)
    }

    private fun removeRequest(requestId: String) {
        cards.remove(requestId)?.let { remove(it) }
        isVisible = cards.isNotEmpty()
        revalidate()
        repaint()
    }

    private fun clear() {
        cards.clear()
        removeAll()
        isVisible = false
        revalidate()
        repaint()
    }

    companion object {
        fun esc(text: String): String = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    }
}
