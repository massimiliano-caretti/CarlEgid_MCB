package dev.carlegid.jetbrains.core

import com.google.gson.JsonObject
import com.intellij.util.messages.Topic

/**
 * Events of the CarlEgid service of a project (project message bus, always delivered on the EDT and in order),
 * the same as the event bus of the VS Code extension (src/app.js).
 */
interface CarlEgidListener {
    /** A message was sent (shown at once in the chat); interjection = sent while a turn runs. */
    fun userMessage(text: String, interjection: Boolean) {}

    /** Every event of the answer stream, in order (token, activity, tool_call, permission_request, ...). */
    fun engineEvent(event: JsonObject) {}

    fun turnStarted() {}

    /** The stream is over (the engine saved the answer). */
    fun turnEnded(ok: Boolean, error: String?, stopped: Boolean) {}

    /** The chat of the project changed (new chat, created by the first message). */
    fun conversationChanged(id: String?) {}

    /** The engine became reachable or not (context sharing, health check). */
    fun reachabilityChanged(reachable: Boolean) {}

    /** The review data (files changed by the latest turn) was reloaded. */
    fun reviewRefreshed() {}

    companion object {
        @JvmField
        @Topic.ProjectLevel
        val TOPIC: Topic<CarlEgidListener> = Topic.create("CarlEgid events", CarlEgidListener::class.java)
    }
}
