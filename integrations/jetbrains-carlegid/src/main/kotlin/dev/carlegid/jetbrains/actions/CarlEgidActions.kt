package dev.carlegid.jetbrains.actions

import com.intellij.ide.BrowserUtil
import com.intellij.notification.NotificationGroupManager
import com.intellij.notification.NotificationType
import com.intellij.openapi.actionSystem.ActionUpdateThread
import com.intellij.openapi.actionSystem.AnActionEvent
import com.intellij.openapi.actionSystem.CommonDataKeys
import com.intellij.openapi.application.ReadAction
import com.intellij.openapi.project.DumbAwareAction
import com.intellij.openapi.project.Project
import com.intellij.openapi.ui.Messages
import dev.carlegid.jetbrains.CarlEgidIcons
import dev.carlegid.jetbrains.context.ActionContexts
import dev.carlegid.jetbrains.core.CarlEgidProject
import dev.carlegid.jetbrains.core.PermissionNotifier
import dev.carlegid.jetbrains.engine.Prompts
import dev.carlegid.jetbrains.message
import dev.carlegid.jetbrains.review.ReviewDiffService
import dev.carlegid.jetbrains.review.ReviewService
import org.jetbrains.annotations.PropertyKey

/**
 * Base of the actions: the text comes from the CarlEgid bundle in the language chosen in the settings (plugin.xml
 * gives the same keys to the platform for menus and search), and every action needs a project.
 */
abstract class CarlEgidAction(
    @PropertyKey(resourceBundle = dev.carlegid.jetbrains.CarlEgidBundle.BUNDLE) private val textKey: String,
) : DumbAwareAction() {
    override fun getActionUpdateThread() = ActionUpdateThread.BGT

    override fun update(e: AnActionEvent) {
        e.presentation.text = message(textKey)
        e.presentation.isEnabledAndVisible = e.project != null && isAvailable(e)
    }

    protected open fun isAvailable(e: AnActionEvent): Boolean = true

    override fun actionPerformed(e: AnActionEvent) {
        val project = e.project ?: return
        perform(project, CarlEgidProject.getInstance(project), e)
    }

    protected abstract fun perform(project: Project, carlegid: CarlEgidProject, e: AnActionEvent)

    protected fun notify(project: Project, text: String, type: NotificationType = NotificationType.INFORMATION) {
        NotificationGroupManager.getInstance().getNotificationGroup(PermissionNotifier.NOTIFICATION_GROUP)
            .createNotification(text, type).notify(project)
    }

    /** A request from an action: shown in the chat of the tool window. */
    protected fun request(carlegid: CarlEgidProject, text: String, verification: String? = null, planMode: Boolean? = null) {
        carlegid.showToolWindow(CarlEgidProject.CHAT_TAB)
        carlegid.send(text, verification = verification, planMode = planMode)
    }
}

class OpenChatAction : CarlEgidAction("action.CarlEgid.OpenChat.text") {
    override fun perform(project: Project, carlegid: CarlEgidProject, e: AnActionEvent) = carlegid.showToolWindow(CarlEgidProject.CHAT_TAB)
}

class AskAction : CarlEgidAction("action.CarlEgid.Ask.text") {
    override fun perform(project: Project, carlegid: CarlEgidProject, e: AnActionEvent) {
        val question = Messages.showMultilineInputDialog(project, message("ask.prompt"), "CarlEgid", "", CarlEgidIcons.CarlEgid, null)
        if (!question.isNullOrBlank()) request(carlegid, question.trim())
    }
}

class NewChatAction : CarlEgidAction("action.CarlEgid.NewChat.text") {
    override fun perform(project: Project, carlegid: CarlEgidProject, e: AnActionEvent) {
        if (carlegid.busy) {
            notify(project, message("chat.wait"), NotificationType.WARNING)
            return
        }
        carlegid.setConversation(null)
        notify(project, message("chat.new.done"))
    }
}

class StopAction : CarlEgidAction("action.CarlEgid.Stop.text") {
    override fun isAvailable(e: AnActionEvent) = true

    override fun update(e: AnActionEvent) {
        super.update(e)
        val project = e.project
        e.presentation.isEnabled = project != null && CarlEgidProject.getInstance(project).busy
    }

    override fun perform(project: Project, carlegid: CarlEgidProject, e: AnActionEvent) = carlegid.stop()
}

class OpenInBrowserAction : CarlEgidAction("action.CarlEgid.OpenInBrowser.text") {
    override fun perform(project: Project, carlegid: CarlEgidProject, e: AnActionEvent) = BrowserUtil.browse(carlegid.interfaceUrl())
}

class VerifyProjectAction : CarlEgidAction("action.CarlEgid.VerifyProject.text") {
    override fun perform(project: Project, carlegid: CarlEgidProject, e: AnActionEvent) =
        request(carlegid, Prompts.workspaceVerificationPrompt(carlegid.workspaceFolder()), verification = "thorough", planMode = false)
}

/** "Review my diff": the uncommitted changes of the project reviewed by CarlEgid's reviewer, outside a turn. */
class ReviewDiffAction : CarlEgidAction("action.CarlEgid.ReviewDiff.text") {
    override fun perform(project: Project, carlegid: CarlEgidProject, e: AnActionEvent) = ReviewDiffService.getInstance(project).review()
}

class ReviewChangesAction : CarlEgidAction("action.CarlEgid.ReviewChanges.text") {
    override fun perform(project: Project, carlegid: CarlEgidProject, e: AnActionEvent) {
        ReviewService.getInstance(project).refresh()
        carlegid.showToolWindow(CarlEgidProject.CHANGES_TAB)
    }
}

class UndoTurnAction : CarlEgidAction("action.CarlEgid.UndoTurn.text") {
    override fun perform(project: Project, carlegid: CarlEgidProject, e: AnActionEvent) = ReviewService.getInstance(project).undoTurn()
}

class OpenRunPageAction : CarlEgidAction("action.CarlEgid.OpenRunPage.text") {
    override fun perform(project: Project, carlegid: CarlEgidProject, e: AnActionEvent) = RunPage.open(project, carlegid)
}

/** Explain / Refactor / Write tests / Find bugs on the selection (the selection, the file and its problems go along). */
abstract class AskAboutSelectionAction(
    private val kind: String,
    @PropertyKey(resourceBundle = dev.carlegid.jetbrains.CarlEgidBundle.BUNDLE) textKey: String,
) : CarlEgidAction(textKey) {
    override fun isAvailable(e: AnActionEvent): Boolean = e.getData(CommonDataKeys.EDITOR)?.selectionModel?.hasSelection() == true

    override fun perform(project: Project, carlegid: CarlEgidProject, e: AnActionEvent) {
        val editor = e.getData(CommonDataKeys.EDITOR) ?: return
        val context = ReadAction.compute<Prompts.ActionContext?, RuntimeException> { ActionContexts.forSelection(project, editor) }
        if (context == null) {
            notify(project, message("action.select.first"))
            return
        }
        request(carlegid, Prompts.buildActionPrompt(kind, context))
    }
}

class ExplainSelectionAction : AskAboutSelectionAction("explain", "action.CarlEgid.Explain.text")
class RefactorSelectionAction : AskAboutSelectionAction("refactor", "action.CarlEgid.Refactor.text")
class TestsForSelectionAction : AskAboutSelectionAction("tests", "action.CarlEgid.Tests.text")
class FindBugsInSelectionAction : AskAboutSelectionAction("bugs", "action.CarlEgid.Bugs.text")

/** "Ask CarlEgid to fix this": the problems at the caret (or in the selected lines) with the code around them. */
class FixProblemAction : CarlEgidAction("action.CarlEgid.FixProblem.text") {
    override fun isAvailable(e: AnActionEvent): Boolean = e.getData(CommonDataKeys.EDITOR) != null

    override fun perform(project: Project, carlegid: CarlEgidProject, e: AnActionEvent) {
        val editor = e.getData(CommonDataKeys.EDITOR) ?: return
        val context = ReadAction.compute<Prompts.ActionContext?, RuntimeException> { ActionContexts.forProblem(project, editor) }
        if (context == null) {
            notify(project, message("action.no.problem"))
            return
        }
        request(carlegid, Prompts.buildActionPrompt("fix", context))
    }
}
