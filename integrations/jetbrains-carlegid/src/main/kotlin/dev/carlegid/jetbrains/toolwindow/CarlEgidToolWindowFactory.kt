package dev.carlegid.jetbrains.toolwindow

import com.intellij.openapi.actionSystem.ActionManager
import com.intellij.openapi.actionSystem.ActionUpdateThread
import com.intellij.openapi.actionSystem.AnActionEvent
import com.intellij.openapi.project.DumbAware
import com.intellij.openapi.project.DumbAwareAction
import com.intellij.openapi.project.Project
import com.intellij.openapi.wm.ToolWindow
import com.intellij.openapi.wm.ToolWindowFactory
import com.intellij.ui.content.ContentFactory
import com.intellij.icons.AllIcons
import dev.carlegid.jetbrains.core.CarlEgidProject
import dev.carlegid.jetbrains.message
import java.awt.BorderLayout
import javax.swing.JPanel

/** The CarlEgid tool window: "Chat" (permission requests above the web or Swing chat) and "Changes" (review). */
class CarlEgidToolWindowFactory : ToolWindowFactory, DumbAware {
    override fun createToolWindowContent(project: Project, toolWindow: ToolWindow) {
        val contents = toolWindow.contentManager
        val factory = ContentFactory.getInstance()

        val chatContent = factory.createContent(null, message("toolwindow.chat"), false)
        val host = ChatHost(project, chatContent)
        val chat = JPanel(BorderLayout()).apply {
            add(PermissionStrip(project, chatContent), BorderLayout.NORTH)
            add(host, BorderLayout.CENTER)
        }
        chatContent.component = chat
        chatContent.tabName = CarlEgidProject.CHAT_TAB
        contents.addContent(chatContent)

        val changesContent = factory.createContent(null, message("toolwindow.changes"), false)
        changesContent.component = ChangesPanel(project, changesContent)
        changesContent.tabName = CarlEgidProject.CHANGES_TAB
        contents.addContent(changesContent)

        val switchView = object : DumbAwareAction(message("toolwindow.switch.view"), null, AllIcons.Actions.ChangeView) {
            override fun actionPerformed(e: AnActionEvent) = host.toggle()
            override fun update(e: AnActionEvent) {
                e.presentation.text = message("toolwindow.switch.view")
            }
            override fun getActionUpdateThread() = ActionUpdateThread.EDT
        }
        val actions = ActionManager.getInstance()
        toolWindow.setTitleActions(listOfNotNull(
            actions.getAction("CarlEgid.Stop"),
            actions.getAction("CarlEgid.NewChat"),
            actions.getAction("CarlEgid.OpenRunPage"),
            actions.getAction("CarlEgid.OpenInBrowser"),
            switchView,
        ))
    }

    override fun shouldBeAvailable(project: Project) = true
}
