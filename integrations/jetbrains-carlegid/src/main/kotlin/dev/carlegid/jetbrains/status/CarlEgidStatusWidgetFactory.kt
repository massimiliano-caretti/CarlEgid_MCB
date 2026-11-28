package dev.carlegid.jetbrains.status

import com.google.gson.JsonObject
import com.intellij.openapi.Disposable
import com.intellij.openapi.project.Project
import com.intellij.openapi.util.Disposer
import com.intellij.openapi.wm.StatusBar
import com.intellij.openapi.wm.StatusBarWidget
import com.intellij.openapi.wm.StatusBarWidgetFactory
import com.intellij.util.Consumer
import dev.carlegid.jetbrains.core.CarlEgidListener
import dev.carlegid.jetbrains.core.CarlEgidProject
import dev.carlegid.jetbrains.engine.Activity
import dev.carlegid.jetbrains.message
import dev.carlegid.jetbrains.review.ReviewService
import java.awt.Component
import java.awt.event.MouseEvent
import javax.swing.Timer

/**
 * Status bar item, as in the VS Code extension: the phase of the running turn with elapsed time, tokens and context
 * gauge ("CarlEgid: Thinking… 34s · ↓1.2k · 9.8k/16k"), the changes waiting for review when idle, or "not reachable".
 * Click: opens the CarlEgid tool window.
 */
class CarlEgidStatusWidgetFactory : StatusBarWidgetFactory {
    override fun getId() = ID

    override fun getDisplayName() = message("status.name")

    override fun isAvailable(project: Project) = true

    override fun createWidget(project: Project): StatusBarWidget = CarlEgidStatusWidget(project)

    override fun canBeEnabledOn(statusBar: StatusBar) = true

    companion object {
        const val ID = "CarlEgidStatus"
    }
}

private class CarlEgidStatusWidget(private val project: Project) : StatusBarWidget, StatusBarWidget.TextPresentation {
    private var statusBar: StatusBar? = null
    private val carlegid = CarlEgidProject.getInstance(project)
    private val ticker = Timer(1000) { update() }
    private val connection: Disposable = Disposer.newDisposable("CarlEgid status")

    override fun ID() = CarlEgidStatusWidgetFactory.ID

    override fun install(statusBar: StatusBar) {
        this.statusBar = statusBar
        project.messageBus.connect(connection).subscribe(CarlEgidListener.TOPIC, object : CarlEgidListener {
            override fun turnStarted() {
                ticker.start()
                update()
            }

            override fun turnEnded(ok: Boolean, error: String?, stopped: Boolean) {
                ticker.stop()
                update()
            }

            override fun engineEvent(event: JsonObject) {
                if (event.get("type")?.asString == "activity") update()
            }

            override fun reachabilityChanged(reachable: Boolean) = update()
            override fun reviewRefreshed() = update()
        })
        update()
    }

    private fun update() {
        statusBar?.updateWidget(ID())
    }

    override fun getPresentation(): StatusBarWidget.WidgetPresentation = this

    override fun getText(): String {
        val activity = carlegid.activity
        if (carlegid.busy && activity != null) {
            return "CarlEgid: " + Activity.statusText(activity, (System.currentTimeMillis() - carlegid.activityAt) / 1000.0)
        }
        if (!carlegid.reachable) return message("status.unreachable")
        val pending = ReviewService.getInstance(project).pending
        return if (pending > 0) message("status.pending", pending) else "CarlEgid"
    }

    override fun getTooltipText(): String {
        val activity = carlegid.activity
        return when {
            carlegid.busy && activity != null -> {
                val parts = Activity.parts(activity, 0.0)
                val model = activity.get("model")?.takeIf { it.isJsonPrimitive }?.asString
                listOfNotNull(parts.phase, model?.let { message("status.model", it) },
                    parts.context.takeIf { it.isNotEmpty() }?.let { message("status.context", it) }, message("status.click"))
                    .joinToString(" · ")
            }
            !carlegid.reachable -> message("status.unreachable.tooltip")
            ReviewService.getInstance(project).pending > 0 -> message("status.pending.tooltip", ReviewService.getInstance(project).pending)
            else -> message("status.click")
        }
    }

    override fun getAlignment(): Float = Component.CENTER_ALIGNMENT

    override fun getClickConsumer(): Consumer<MouseEvent> = Consumer<MouseEvent> { carlegid.showToolWindow(CarlEgidProject.CHAT_TAB) }

    override fun dispose() {
        ticker.stop()
        Disposer.dispose(connection)
        statusBar = null
    }
}
