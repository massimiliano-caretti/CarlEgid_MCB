package dev.carlegid.jetbrains.toolwindow

import com.google.gson.JsonObject
import com.intellij.openapi.Disposable
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.project.Project
import com.intellij.openapi.ui.ComboBox
import com.intellij.ui.components.JBCheckBox
import com.intellij.ui.components.JBLabel
import com.intellij.ui.components.JBScrollPane
import com.intellij.ui.components.JBTextArea
import com.intellij.util.Alarm
import com.intellij.util.ui.HTMLEditorKitBuilder
import com.intellij.util.ui.JBUI
import dev.carlegid.jetbrains.core.CarlEgidListener
import dev.carlegid.jetbrains.core.CarlEgidProject
import dev.carlegid.jetbrains.engine.Activity
import dev.carlegid.jetbrains.engine.EngineError
import dev.carlegid.jetbrains.message
import java.awt.BorderLayout
import java.awt.FlowLayout
import java.awt.event.KeyAdapter
import java.awt.event.KeyEvent
import javax.swing.BoxLayout
import javax.swing.DefaultComboBoxModel
import javax.swing.JButton
import javax.swing.JEditorPane
import javax.swing.JPanel
import javax.swing.Timer
import dev.carlegid.jetbrains.core.background

/**
 * The chat in plain Swing, used when the embedded browser (JCEF) is not available or the web interface is not
 * reachable: streaming answer, tool steps, activity line, plan approval, model / effort / verification / "Plan first"
 * for the next task, Send (Enter; Shift+Enter = new line) and Stop. Permission requests are in [PermissionStrip].
 */
class SwingChatPanel(private val project: Project, parent: Disposable) : JPanel(BorderLayout()) {
    private data class Entry(val role: String, val text: StringBuilder)

    private val carlegid = CarlEgidProject.getInstance(project)
    private val entries = mutableListOf<Entry>()
    private var answer: Entry? = null
    private var plan: JsonObject? = null
    private var streamed = false

    private val log = JEditorPane().apply {
        editorKit = HTMLEditorKitBuilder.simple()
        isEditable = false
        border = JBUI.Borders.empty(6)
    }
    private val scroll = JBScrollPane(log)
    private val activityLabel = JBLabel().apply { border = JBUI.Borders.empty(2, 8); isVisible = false }
    private val input = JBTextArea(3, 40).apply {
        lineWrap = true
        wrapStyleWord = true
        emptyText.text = message("chat.placeholder")
    }
    private val sendButton = JButton(message("chat.send"))
    private val stopButton = JButton(message("chat.stop")).apply { isEnabled = false }
    private val models = ComboBox(DefaultComboBoxModel(arrayOf("auto")))
    private val efforts = ComboBox(arrayOf("auto", "fast", "normal", "deep", "heavy"))
    private val verifications = ComboBox(arrayOf("", "off", "light", "standard", "thorough"))
    private val planFirst = JBCheckBox(message("chat.plan.first"))
    private val planBar = JPanel(FlowLayout(FlowLayout.LEFT, 4, 2)).apply { isVisible = false }
    private val renderAlarm = Alarm(Alarm.ThreadToUse.SWING_THREAD, parent)
    private var renderPlanned = false                    // a render is waiting in renderAlarm (EDT only)
    private val ticker = Timer(1000) { updateActivity() }

    init {
        verifications.renderer = com.intellij.ui.SimpleListCellRenderer.create("") { value: String ->
            value.ifEmpty { message("chat.verification.default") }
        }
        val options = carlegid.options()
        efforts.selectedItem = options.effort
        verifications.selectedItem = options.verification
        planFirst.isSelected = options.planMode
        models.addActionListener { (models.selectedItem as? String)?.let { carlegid.setOptions(model = it) } }
        efforts.addActionListener { (efforts.selectedItem as? String)?.let { carlegid.setOptions(effort = it) } }
        verifications.addActionListener { (verifications.selectedItem as? String)?.let { carlegid.setOptions(verification = it) } }
        planFirst.addActionListener { carlegid.setOptions(planMode = planFirst.isSelected) }

        sendButton.addActionListener { send() }
        stopButton.addActionListener { carlegid.stop() }
        input.addKeyListener(object : KeyAdapter() {
            override fun keyPressed(e: KeyEvent) {
                if (e.keyCode == KeyEvent.VK_ENTER && !e.isShiftDown) {
                    e.consume()
                    send()
                }
            }
        })

        val optionsRow = JPanel(FlowLayout(FlowLayout.LEFT, 4, 0)).apply {
            add(JBLabel(message("chat.model")))
            add(models)
            add(JBLabel(message("chat.effort")))
            add(efforts)
            add(JBLabel(message("chat.verification")))
            add(verifications)
            add(planFirst)
        }
        val buttons = JPanel(FlowLayout(FlowLayout.RIGHT, 4, 0)).apply {
            add(stopButton)
            add(sendButton)
        }
        val composer = JPanel(BorderLayout()).apply {
            border = JBUI.Borders.empty(4)
            add(JBScrollPane(input), BorderLayout.CENTER)
            add(buttons, BorderLayout.SOUTH)
        }
        val south = JPanel().apply {
            layout = BoxLayout(this, BoxLayout.Y_AXIS)
            add(activityLabel)
            add(planBar)
            add(optionsRow)
            add(composer)
        }
        add(scroll, BorderLayout.CENTER)
        add(south, BorderLayout.SOUTH)

        project.messageBus.connect(parent).subscribe(CarlEgidListener.TOPIC, object : CarlEgidListener {
            override fun userMessage(text: String, interjection: Boolean) {
                entries.add(Entry("user", StringBuilder(text)))
                if (!interjection) {
                    answer = null
                    streamed = false
                }
                scheduleRender()
            }

            override fun engineEvent(event: JsonObject) = onEvent(event)

            override fun turnStarted() = setBusy(true)

            override fun turnEnded(ok: Boolean, error: String?, stopped: Boolean) {
                setBusy(false)
                if (!error.isNullOrEmpty()) entries.add(Entry("error", StringBuilder(error)))
                if (stopped) entries.add(Entry("status", StringBuilder(message("chat.stopped"))))
                answer = null
                scheduleRender()
            }

            override fun conversationChanged(id: String?) = loadHistory()
        })
        ticker.isRepeats = true
        com.intellij.openapi.util.Disposer.register(parent) { ticker.stop() }
        setBusy(carlegid.busy)
        loadModels()
        loadHistory()
    }

    private fun send() {
        val text = input.text.trim()
        if (text.isEmpty()) return
        input.text = ""
        carlegid.send(text)
    }

    private fun setBusy(busy: Boolean) {
        stopButton.isEnabled = busy
        sendButton.text = if (busy) message("chat.send.interject") else message("chat.send")
        activityLabel.isVisible = busy
        if (busy) ticker.start() else ticker.stop()
        updateActivity()
    }

    private fun updateActivity() {
        val activity = carlegid.activity ?: return
        activityLabel.text = "✻ " + Activity.statusText(activity, (System.currentTimeMillis() - carlegid.activityAt) / 1000.0)
    }

    private fun str(event: JsonObject, name: String) = event.get(name)?.takeIf { it.isJsonPrimitive }?.asString ?: ""

    private fun onEvent(event: JsonObject) {
        when (str(event, "type")) {
            "token" -> {
                val opening = answer == null
                val current = answer ?: Entry("assistant", StringBuilder()).also { answer = it; entries.add(it) }
                current.text.append(str(event, "text"))
                streamed = true
                if (opening) return renderNow()                 // the first words of an answer at once (PC-2.4)
            }
            "tool_call" -> entries.add(Entry("tool", StringBuilder("⚙ " + str(event, "name")))).also { answer = null }
            "tool_result" -> if (event.get("ok")?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isBoolean }?.asBoolean == false) {
                entries.add(Entry("error", StringBuilder(message("chat.tool.failed", str(event, "name")))))
            }
            "status" -> str(event, "text").takeIf { it.isNotBlank() }?.let { entries.add(Entry("status", StringBuilder(it))) }
            "error" -> entries.add(Entry("error", StringBuilder(str(event, "text"))))
            "activity" -> updateActivity()
            "attachment" -> {
                val file = event.getAsJsonObject("file")
                if (file != null && str(file, "kind") == "plan") showPlan(file)
            }
            "message_end" -> {
                // Normally the answer arrived as tokens; an answer without tokens (e.g. a card only) is shown whole
                val content = event.getAsJsonObject("message")?.let { str(it, "content") } ?: ""
                if (content.isNotEmpty() && !streamed) entries.add(Entry("assistant", StringBuilder(content)))
            }
            else -> return
        }
        scheduleRender()
    }

    // ------------------------------------------------------------------ plan first: approve / discard
    private fun showPlan(file: JsonObject) {
        plan = file
        planBar.removeAll()
        planBar.add(JBLabel(message("chat.plan.ready")))
        planBar.add(JButton(message("chat.plan.approve")).apply { addActionListener { decidePlan("approved") } })
        planBar.add(JButton(message("chat.plan.discard")).apply { addActionListener { decidePlan("discarded") } })
        planBar.isVisible = true
        planBar.revalidate()
    }

    private fun decidePlan(status: String) {
        val current = plan ?: return
        plan = null
        planBar.isVisible = false
        val messageId = str(current, "message_id")
        val attachmentId = str(current, "id")
        background {
            try {
                val updated = carlegid.client.requestObject("/api/plans/$messageId/$attachmentId", "PATCH",
                    JsonObject().apply { addProperty("status", status) })
                if (status == "approved") {
                    val text = str(updated, "text").ifEmpty { str(current, "text") }
                    ApplicationManager.getApplication().invokeLater { carlegid.send(text, planApproved = true, queue = true) }
                }
            } catch (failure: EngineError) {
                carlegid.publish { it.engineEvent(JsonObject().apply { addProperty("type", "error"); addProperty("text", failure.message) }) }
            }
        }
    }

    // ------------------------------------------------------------------ history and models
    private fun loadHistory() {
        val id = carlegid.conversationId
        background {
            val loaded = try {
                carlegid.history().mapNotNull { element ->
                    val item = element.takeIf { it.isJsonObject }?.asJsonObject ?: return@mapNotNull null
                    val role = str(item, "role")
                    if (role == "user" || role == "assistant") Entry(role, StringBuilder(str(item, "content"))) else null
                }
            } catch (failure: EngineError) {
                listOf(Entry("error", StringBuilder(message("error.engine", failure.message ?: ""))))
            }
            ApplicationManager.getApplication().invokeLater {
                if (carlegid.busy) return@invokeLater                 // the running turn is shown from its events
                if (carlegid.conversationId != id) return@invokeLater  // another chat meanwhile: its own load shows it
                entries.clear()
                entries.addAll(loaded)
                if (loaded.isEmpty()) entries.add(Entry("status", StringBuilder(message("chat.empty"))))
                answer = null
                scheduleRender()
            }
        }
    }

    private fun loadModels() {
        background {
            val names = try {
                carlegid.client.request("/api/models")?.takeIf { it.isJsonArray }?.asJsonArray
                    ?.mapNotNull { it.takeIf { m -> m.isJsonObject }?.asJsonObject?.let { m -> str(m, "name") }?.ifEmpty { null } } ?: emptyList()
            } catch (_: EngineError) {
                emptyList()
            }
            ApplicationManager.getApplication().invokeLater {
                val chosen = carlegid.options().model
                val all = (listOf("auto") + names + listOf(chosen)).distinct()
                models.model = DefaultComboBoxModel(all.toTypedArray())
                models.selectedItem = chosen
            }
        }
    }

    // ------------------------------------------------------------------ rendering
    /**
     * At most one render every RENDER_DELAY_MS while events arrive. A render already planned is kept (it draws this
     * event too): cancelling it at every event, as before PC-2.4, put off the drawing until the stream paused for
     * RENDER_DELAY_MS, so an answer whose tokens came closer than that appeared only when it ended.
     */
    private fun scheduleRender() {
        if (renderPlanned) return
        renderPlanned = true
        renderAlarm.addRequest({
            renderPlanned = false
            render()
        }, RENDER_DELAY_MS)
    }

    private fun renderNow() {
        renderAlarm.cancelAllRequests()
        renderPlanned = false
        render()
    }

    private fun render() {
        val html = StringBuilder("<html><body>")
        for (entry in entries.takeLast(MAX_ENTRIES)) {
            val text = entry.text.toString()
            when (entry.role) {
                "user" -> html.append("<p><b>").append(PermissionStrip.esc(message("chat.you"))).append("</b><br>")
                    .append(markdown(text)).append("</p>")
                "assistant" -> html.append("<p><b>CarlEgid</b><br>").append(markdown(text)).append("</p>")
                "tool" -> html.append("<p><font color='gray'>").append(PermissionStrip.esc(text)).append("</font></p>")
                "error" -> html.append("<p><font color='#c0392b'>").append(PermissionStrip.esc(text)).append("</font></p>")
                else -> html.append("<p><i><font color='gray'>").append(PermissionStrip.esc(text)).append("</font></i></p>")
            }
        }
        html.append("</body></html>")
        log.text = html.toString()
        javax.swing.SwingUtilities.invokeLater { scroll.verticalScrollBar.value = scroll.verticalScrollBar.maximum }
    }

    companion object {
        private const val RENDER_DELAY_MS = 80
        private const val MAX_ENTRIES = 300

        // Compiled once: the whole history is re-rendered every RENDER_DELAY_MS while an answer streams
        private val INLINE_CODE = Regex("`([^`]+)`")
        private val BOLD = Regex("\\*\\*([^*]+)\\*\\*")

        /** Small and safe Markdown: everything escaped first; code fences, inline code, bold, line breaks. */
        fun markdown(source: String): String {
            val out = StringBuilder()
            var inCode = false
            val code = StringBuilder()
            for (line in source.split('\n')) {
                if (line.trimStart().startsWith("```")) {
                    if (inCode) {
                        out.append("<pre>").append(PermissionStrip.esc(code.toString().trimEnd('\n'))).append("</pre>")
                        code.setLength(0)
                    }
                    inCode = !inCode
                    continue
                }
                if (inCode) {
                    code.append(line).append('\n')
                    continue
                }
                val escaped = PermissionStrip.esc(line)
                    .replace(INLINE_CODE, "<code>$1</code>")
                    .replace(BOLD, "<b>$1</b>")
                out.append(escaped).append("<br>")
            }
            if (inCode) out.append("<pre>").append(PermissionStrip.esc(code.toString())).append("</pre>")
            return out.toString()
        }
    }
}
