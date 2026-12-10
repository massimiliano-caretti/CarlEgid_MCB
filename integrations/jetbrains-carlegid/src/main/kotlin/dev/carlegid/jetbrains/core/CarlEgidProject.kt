package dev.carlegid.jetbrains.core

import com.google.gson.JsonArray
import com.google.gson.JsonObject
import com.intellij.ide.util.PropertiesComponent
import com.intellij.openapi.Disposable
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.application.ModalityState
import com.intellij.openapi.components.Service
import com.intellij.openapi.components.service
import com.intellij.openapi.diagnostic.logger
import com.intellij.openapi.project.Project
import com.intellij.openapi.wm.ToolWindowManager
import com.intellij.util.concurrency.AppExecutorUtil
import dev.carlegid.jetbrains.CarlEgidBundle
import dev.carlegid.jetbrains.context.EditorContextCollector
import dev.carlegid.jetbrains.engine.ChatStream
import dev.carlegid.jetbrains.engine.EngineClient
import dev.carlegid.jetbrains.engine.EngineError
import dev.carlegid.jetbrains.settings.EngineConfig
import dev.carlegid.jetbrains.settings.CarlEgidSettings
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit

/**
 * State of CarlEgid in one project (port of src/app.js of the VS Code extension): engine client, the chat of the
 * project, the turn in progress (one at a time), the editor context shared with the engine.
 *
 * Permission requests are never answered here: the chat tool window (or a notification while it is hidden) asks the
 * user, and only the user's click sends a decision.
 */
@Service(Service.Level.PROJECT)
class CarlEgidProject(val project: Project) : Disposable {

    /** Options of the next turn (per project, chosen in the chat tab; defaults from the settings). */
    data class TurnOptions(val model: String, val effort: String, val verification: String, val planMode: Boolean)

    private class Turn(val options: TurnOptions) {
        val stream = ChatStream()

        @Volatile
        var stopping = false
    }

    val client = EngineClient({ EngineConfig.engineUrl() }, { EngineConfig.token() })
    private val properties get() = PropertiesComponent.getInstance(project)
    private val log = logger<CarlEgidProject>()

    @Volatile
    private var turn: Turn? = null

    /** Requests queued during a running turn ("Approve and run"): each becomes a new turn when the current one ends. */
    private data class QueuedSend(val text: String, val verification: String?, val planMode: Boolean?, val planApproved: Boolean)
    private val queuedSends = java.util.ArrayDeque<QueuedSend>()       // guarded by itself, with the turn field

    /** Last activity event of the running turn and when it arrived (status bar, chat activity line). */
    @Volatile
    var activity: JsonObject? = null
        private set

    @Volatile
    var activityAt: Long = 0
        private set

    @Volatile
    var reachable: Boolean = true
        private set

    /** Cards of the current / last turn (plan, todos, verification...). */
    val attachments: MutableList<JsonObject> = java.util.concurrent.CopyOnWriteArrayList()
    val pendingPermissions: MutableMap<String, JsonObject> = ConcurrentHashMap()

    val busy: Boolean get() = turn != null

    // ------------------------------------------------------------------ chat of the project
    var conversationId: String?
        get() = properties.getValue(CHAT_KEY)?.ifBlank { null }
        private set(value) = properties.setValue(CHAT_KEY, value)

    fun setConversation(id: String?) {
        conversationId = id
        attachments.clear()
        publish { it.conversationChanged(id) }
    }

    fun workspaceFolder(): String = project.basePath ?: ""

    fun options(): TurnOptions {
        val settings = CarlEgidSettings.getInstance().state
        return TurnOptions(
            model = properties.getValue(MODEL_KEY)?.ifBlank { null } ?: settings.model.ifBlank { "auto" },
            effort = properties.getValue(EFFORT_KEY)?.ifBlank { null } ?: settings.effort.ifBlank { "auto" },
            verification = properties.getValue(VERIFICATION_KEY) ?: settings.verification,
            planMode = properties.getBoolean(PLAN_KEY, false),
        )
    }

    fun setOptions(model: String? = null, effort: String? = null, verification: String? = null, planMode: Boolean? = null) {
        model?.let { properties.setValue(MODEL_KEY, it) }
        effort?.let { properties.setValue(EFFORT_KEY, it) }
        verification?.let { properties.setValue(VERIFICATION_KEY, it) }
        planMode?.let { properties.setValue(PLAN_KEY, it, false) }
    }

    /** The chat of the project, created on the first message with the project folder as its code folder. */
    private fun ensureConversation(options: TurnOptions): String {
        conversationId?.let { return it }
        val body = JsonObject().apply { if (options.model != "auto") addProperty("model", options.model) else add("model", null) }
        val created = client.requestObject("/api/conversations", "POST", body)
        val id = created.get("id")?.asString ?: throw EngineError("The engine did not create the chat")
        val folder = workspaceFolder()
        if (folder.isNotEmpty()) {
            client.request("/api/conversations/$id", "PATCH", JsonObject().apply { addProperty("code_folder", folder) })
        }
        setConversation(id)
        return id
    }

    // ------------------------------------------------------------------ turns
    /**
     * Sends a message as a new turn (or, while a turn runs, as a message read at the next safe point).
     * queue = true ("Approve and run"): while a turn runs it waits and becomes a NEW turn when that one ends, never
     * an interjection. Returns at once: the turn runs on a background thread and its events arrive through
     * [CarlEgidListener].
     */
    fun send(text: String, verification: String? = null, planMode: Boolean? = null, planApproved: Boolean = false,
             queue: Boolean = false) {
        if (text.isBlank()) return
        val base = options()
        val options = base.copy(verification = verification ?: base.verification, planMode = planMode ?: base.planMode)
        val current = Turn(options)
        // While a turn runs: queued as a new turn ("Approve and run", or a message while the first turn of a new chat
        // is still creating it: nothing to interject into yet), otherwise an interjection
        val interjectNow = synchronized(queuedSends) {
            when {
                turn == null -> {
                    turn = current
                    null
                }
                queue || conversationId == null -> {
                    queuedSends.addLast(QueuedSend(text, verification, planMode, planApproved))
                    false
                }
                else -> true
            }
        }
        if (interjectNow != null) {
            if (interjectNow) interject(text)
            return
        }
        activity = JsonObject().apply { addProperty("phase", "queued"); addProperty("elapsed_s", 0) }
        activityAt = System.currentTimeMillis()
        attachments.clear()
        publish { it.userMessage(text, false) }
        publish { it.turnStarted() }
        background {
            var ok = true
            var error: String? = null
            try {
                runTurn(text, options, planApproved, current)
            } catch (failure: EngineError) {
                ok = false
                error = failure.message
                if (failure.status == 404 && CHAT_GONE.containsMatchIn(failure.message ?: "")) setConversation(null)   // deleted elsewhere
            } catch (failure: Exception) {
                ok = false
                error = failure.message ?: failure.javaClass.simpleName
                log.warn("CarlEgid turn failed", failure)
            } finally {
                val next = synchronized(queuedSends) {
                    turn = null
                    queuedSends.pollFirst()
                }
                activity = null
                pendingPermissions.clear()
                val stopped = current.stopping || current.stream.aborted
                publish { it.turnEnded(ok || stopped, if (stopped) null else error, stopped) }
                // A request queued during this turn starts now, as its own turn (queued again if another one began)
                next?.let { queued ->
                    ApplicationManager.getApplication().invokeLater {
                        send(queued.text, queued.verification, queued.planMode, queued.planApproved, queue = true)
                    }
                }
            }
        }
    }

    private fun runTurn(text: String, options: TurnOptions, planApproved: Boolean, current: Turn) {
        shareContext(force = true)
        val id = ensureConversation(options)
        val body = JsonObject().apply {
            addProperty("conversation_id", id)
            addProperty("message", text)
            if (options.model != "auto") addProperty("model", options.model) else add("model", null)
            addProperty("effort", options.effort.ifBlank { "auto" })
            addProperty("language", CarlEgidBundle.languageCode())
            addProperty("computer_access", true)
            addProperty("self_note", false)                   // the person's inner life is off in the editor (2026-11-06)
            addProperty("full_access", false)                 // never: every permission is asked
            addProperty("plan_mode", options.planMode && !planApproved)
            addProperty("plan_approved", planApproved)
            if (options.verification.isNotBlank()) addProperty("verification", options.verification) else add("verification", null)
        }
        client.streamChat(body, current.stream) { event -> handleEvent(event) }
    }

    private fun handleEvent(event: JsonObject) {
        when (event.get("type")?.asString) {
            "activity" -> {
                activity = event
                activityAt = System.currentTimeMillis()
            }
            "conversation" -> {
                val id = event.getAsJsonObject("conversation")?.get("id")?.asString
                if (id != null && id != conversationId) conversationId = id
            }
            "attachment" -> {
                val file = event.getAsJsonObject("file")
                val kind = file?.get("kind")?.asString
                if (file != null && kind != null) {
                    val index = attachments.indexOfFirst {
                        (file.get("id") != null && it.get("id") == file.get("id")) ||
                            (it.get("kind")?.asString == kind && kind in listOf("todos", "requirements"))
                    }
                    if (index >= 0) attachments[index] = file else attachments.add(file)
                }
            }
            "permission_request" -> {
                event.get("request_id")?.asString?.let { pendingPermissions[it] = event }
                ApplicationManager.getApplication().invokeLater({ PermissionNotifier.notifyIfHidden(this, event) }, ModalityState.any())
            }
            "permission_resolved" -> event.get("request_id")?.asString?.let { pendingPermissions.remove(it) }
        }
        publish { it.engineEvent(event) }
    }

    private fun interject(text: String) {
        val id = conversationId ?: return
        background {
            val reply = try {
                client.request("/api/chat/$id/interject", "POST", JsonObject().apply { addProperty("message", text) })
            } catch (error: EngineError) {
                publish { it.userMessage(text, true) }
                publish { it.engineEvent(JsonObject().apply { addProperty("type", "error"); addProperty("text", error.message) }) }
                return@background
            }
            val queued = reply?.takeIf { it.isJsonObject }?.asJsonObject?.get("queued")
            if (queued == null || !queued.isJsonPrimitive || queued.asBoolean) {
                publish { it.userMessage(text, true) }
                return@background
            }
            // The turn is past its last safe point (queued: false): the message becomes a new turn once it ends, as in
            // the VS Code extension, instead of being lost
            val startNow = synchronized(queuedSends) {
                if (turn != null) queuedSends.addLast(QueuedSend(text, null, null, false))
                turn == null
            }
            if (startNow) ApplicationManager.getApplication().invokeLater { send(text, queue = true) }
        }
    }

    /** Stop: the engine ends the turn (the stream closes by itself); the connection is cut only if it does not. */
    fun stop() {
        val current = turn ?: return
        val id = conversationId ?: return
        current.stopping = true
        background {
            try {
                client.request("/api/chat/$id/stop", "POST")
            } catch (_: EngineError) {
                // already over
            }
        }
        AppExecutorUtil.getAppScheduledExecutorService().schedule(Runnable {
            if (turn === current) current.stream.abort()
        }, STOP_GRACE_MS, TimeUnit.MILLISECONDS)
    }

    /** The user's decision on a permission request (only ever called from a click). Background thread. */
    fun decide(requestId: String, decision: String) {
        pendingPermissions.remove(requestId)
        background {
            try {
                // The id comes from the engine's stream: encoded, it can never point the POST at another path
                val encodedId = java.net.URLEncoder.encode(requestId, Charsets.UTF_8).replace("+", "%20")
                client.request("/api/permissions/$encodedId", "POST", JsonObject().apply { addProperty("decision", decision) })
            } catch (error: EngineError) {
                publish { it.engineEvent(JsonObject().apply { addProperty("type", "error"); addProperty("text", error.message) }) }
            }
        }
    }

    /** History of the chat of the project (user and assistant messages). Background thread. */
    fun history(): JsonArray {
        val id = conversationId ?: return JsonArray()
        return try {
            client.requestObject("/api/conversations/$id").getAsJsonArray("messages") ?: JsonArray()
        } catch (error: EngineError) {
            if (error.status == 404) setConversation(null)
            throw error
        }
    }

    // ------------------------------------------------------------------ editor context
    /** Sends the editor context (when the setting allows it); false when not shared. Never throws. Background thread. */
    fun shareContext(force: Boolean = false): Boolean {
        if (!CarlEgidSettings.getInstance().state.shareContext || project.isDisposed) return false
        val shared = try {
            val context = EditorContextCollector.collectOnEdt(project) ?: return false
            val text = context.toString()
            val now = System.currentTimeMillis()
            // The IDE analyses files often: an unchanged context is not sent again (except before a request)
            if (!force && reachable && text == lastContext && now - lastContextAt < CONTEXT_REFRESH_MS) return true
            client.request("/api/editor/context", "POST", context)
            lastContext = text
            lastContextAt = now
            true
        } catch (_: EngineError) {
            false
        }
        setReachable(shared)
        return shared
    }

    /**
     * Pre-warm when the chat opens (PC-2.4): the engine may load the next turn's model in advance. The engine decides
     * (residency.prewarm_on_open, off by default; only while it and the GPU are idle, never evicting or unloading a
     * model) and answers at once. An engine without the route does not list "prewarm". Never throws. Background thread.
     */
    fun prewarm() {
        try {
            if (!client.has("prewarm")) return
            val model = options().model
            val body = JsonObject().apply {
                conversationId?.let { addProperty("conversation_id", it) }
                if (model != "auto") addProperty("model", model)
            }
            client.request("/api/editor/prewarm", "POST", body)
        } catch (_: Exception) {
            // a help: the turn loads its model as before (engine down, an older engine, a chat deleted meanwhile)
        }
    }

    @Volatile
    private var lastContext = ""

    @Volatile
    private var lastContextAt = 0L

    fun setReachable(value: Boolean) {
        if (value == reachable) return
        reachable = value
        publish { it.reachabilityChanged(value) }
    }

    fun interfaceUrl(): String = EngineConfig.interfaceUrl(conversationId?.let { "/#/c/$it" } ?: "")

    fun showToolWindow(tab: String? = null) {
        val window = ToolWindowManager.getInstance(project).getToolWindow(TOOL_WINDOW_ID) ?: return
        window.show {
            if (tab != null) window.contentManager.contents.firstOrNull { it.tabName == tab }?.let { window.contentManager.setSelectedContent(it) }
        }
    }

    /** Delivered on the EDT, in order (invokeLater keeps the order of the calls). */
    fun publish(block: (CarlEgidListener) -> Unit) {
        ApplicationManager.getApplication().invokeLater({
            if (!project.isDisposed) block(project.messageBus.syncPublisher(CarlEgidListener.TOPIC))
        }, ModalityState.any())
    }

    override fun dispose() {
        turn?.stream?.abort()
    }

    companion object {
        const val TOOL_WINDOW_ID = "CarlEgid"
        const val CHAT_TAB = "chat"
        const val CHANGES_TAB = "changes"
        private const val CHAT_KEY = "carlegid.conversationId"
        private const val MODEL_KEY = "carlegid.model"
        private const val EFFORT_KEY = "carlegid.effort"
        private const val VERIFICATION_KEY = "carlegid.verification"
        private const val PLAN_KEY = "carlegid.planMode"
        private const val STOP_GRACE_MS = 8000L
        private const val CONTEXT_REFRESH_MS = 60_000L
        private val CHAT_GONE = Regex("conversation not found|non trovata", RegexOption.IGNORE_CASE)

        fun getInstance(project: Project): CarlEgidProject = project.service()
    }
}
