package dev.carlegid.jetbrains.context

import com.intellij.codeInsight.daemon.DaemonCodeAnalyzer
import com.intellij.openapi.Disposable
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.components.Service
import com.intellij.openapi.components.service
import com.intellij.openapi.editor.EditorFactory
import com.intellij.openapi.editor.event.SelectionEvent
import com.intellij.openapi.editor.event.SelectionListener
import com.intellij.openapi.editor.event.VisibleAreaEvent
import com.intellij.openapi.editor.event.VisibleAreaListener
import com.intellij.openapi.fileEditor.FileEditorManagerEvent
import com.intellij.openapi.fileEditor.FileEditorManagerListener
import com.intellij.openapi.project.Project
import com.intellij.util.Alarm
import dev.carlegid.jetbrains.core.CarlEgidProject
import dev.carlegid.jetbrains.settings.CarlEgidSettings

/**
 * Shares the editor context with the engine when it changes (active editor, selection, scrolling, new problems),
 * debounced as in the VS Code extension; the status bar shows when the engine is not reachable.
 */
@Service(Service.Level.PROJECT)
class ContextWatcher(private val project: Project) : Disposable {
    private val alarm = Alarm(Alarm.ThreadToUse.POOLED_THREAD, this)

    fun install() {
        val connection = project.messageBus.connect(this)
        connection.subscribe(FileEditorManagerListener.FILE_EDITOR_MANAGER, object : FileEditorManagerListener {
            override fun selectionChanged(event: FileEditorManagerEvent) = schedule()
        })
        connection.subscribe(DaemonCodeAnalyzer.DAEMON_EVENT_TOPIC, object : DaemonCodeAnalyzer.DaemonListener {
            override fun daemonFinished() = schedule()
        })
        val multicaster = EditorFactory.getInstance().eventMulticaster
        multicaster.addSelectionListener(object : SelectionListener {
            override fun selectionChanged(e: SelectionEvent) {
                if (e.editor.project == project) schedule()
            }
        }, this)
        multicaster.addVisibleAreaListener(object : VisibleAreaListener {
            override fun visibleAreaChanged(e: VisibleAreaEvent) {
                if (e.editor.project == project) schedule()
            }
        }, this)
        schedule()
    }

    fun schedule() {
        if (!CarlEgidSettings.getInstance().state.shareContext || project.isDisposed) return
        alarm.cancelAllRequests()
        alarm.addRequest({
            if (!project.isDisposed && !ApplicationManager.getApplication().isDisposed) CarlEgidProject.getInstance(project).shareContext()
        }, DEBOUNCE_MS)
    }

    override fun dispose() {}

    companion object {
        const val DEBOUNCE_MS = 1500

        fun getInstance(project: Project): ContextWatcher = project.service()
    }
}
