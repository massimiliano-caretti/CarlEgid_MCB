package dev.carlegid.jetbrains.engine

import com.google.gson.JsonObject
import dev.carlegid.jetbrains.message
import java.util.Locale

/**
 * Texts of the live activity events (engine/agents/runs/activity/): phase, elapsed time, tokens and the context gauge,
 * as the status bar of the VS Code extension shows them ("Thinking… 34s · ↓1.2k · 9.8k/16k").
 */
object Activity {
    data class Parts(val phase: String, val elapsed: String, val tokens: String, val context: String, val level: String)

    private fun JsonObject.str(name: String): String =
        get(name)?.takeIf { it.isJsonPrimitive }?.asString ?: ""

    private fun JsonObject.num(name: String): Double =
        get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isNumber }?.asDouble ?: 0.0

    fun phaseText(activity: JsonObject): String {
        val phase = activity.str("phase").ifEmpty { "working" }
        if (phase.startsWith("tool:")) return message("activity.tool", activity.str("tool").ifEmpty { phase.substring(5) })
        val detail = activity.str("detail")
        if (phase == "verifying" && detail.isNotEmpty()) return message("activity.verifying.detail", detail)
        if (phase == "reviewing" && detail.isNotEmpty()) return message("activity.reviewing.detail", detail)
        return when (phase) {
            "queued" -> message("activity.queued")
            "loading_model" -> message("activity.loading_model")
            "reading_prompt" -> message("activity.reading_prompt")
            "thinking" -> message("activity.thinking")
            "writing" -> message("activity.writing")
            "waiting_permission" -> message("activity.waiting_permission")
            "waiting_gpu" -> message("activity.waiting_gpu")
            "compacting" -> message("activity.compacting")
            "verifying" -> message("activity.verifying")
            "reviewing" -> message("activity.reviewing")
            "done" -> message("activity.done")
            else -> message("activity.working")
        }
    }

    fun formatTokens(count: Double): String = when {
        count >= 1_000_000 -> String.format(Locale.ROOT, "%.1fM", count / 1_000_000)
        count >= 10_000 -> "${(count / 1000).toInt()}k"
        count >= 1_000 -> String.format(Locale.ROOT, "%.1fk", count / 1000)
        else -> count.toInt().toString()
    }

    fun formatDuration(seconds: Double): String {
        val total = seconds.toInt().coerceAtLeast(0)
        return if (total < 60) "${total}s" else "${total / 60}m ${total % 60}s"
    }

    fun parts(activity: JsonObject, extraSeconds: Double): Parts {
        val used = activity.num("context_used").takeIf { it > 0 } ?: activity.num("prompt_tokens")
        val numCtx = activity.num("num_ctx")
        val ratio = if (numCtx > 0) used / numCtx else 0.0
        val running = activity.str("phase") != "done"
        return Parts(
            phase = phaseText(activity),
            elapsed = formatDuration(activity.num("elapsed_s") + if (running) extraSeconds else 0.0),
            tokens = activity.num("output_tokens").takeIf { it > 0 }?.let { "↓${formatTokens(it)}" } ?: "",
            context = if (used > 0 && numCtx > 0) "${formatTokens(used)}/${formatTokens(numCtx)}" else "",
            level = when {
                ratio > 0.95 -> "danger"
                ratio > 0.8 -> "warning"
                else -> ""
            },
        )
    }

    /** "Thinking… 34s · ↓1.2k · 9.8k/16k" */
    fun statusText(activity: JsonObject, extraSeconds: Double): String {
        val p = parts(activity, extraSeconds)
        return p.phase + " " + listOf(p.elapsed, p.tokens, p.context).filter { it.isNotEmpty() }.joinToString(" · ")
    }
}
