package dev.carlegid.jetbrains.actions

import com.intellij.codeInsight.intention.IntentionAction
import com.intellij.codeInsight.intention.LowPriorityAction
import com.intellij.codeInsight.intention.preview.IntentionPreviewInfo
import com.intellij.openapi.editor.Editor
import com.intellij.openapi.project.DumbAware
import com.intellij.openapi.project.Project
import com.intellij.psi.PsiFile
import dev.carlegid.jetbrains.context.ActionContexts
import dev.carlegid.jetbrains.core.CarlEgidProject
import dev.carlegid.jetbrains.engine.Prompts
import dev.carlegid.jetbrains.message

/**
 * Alt+Enter on a problem reported by an inspection, the compiler or a linter: "Ask CarlEgid to fix this".
 * The request carries the problems of the line and the code around them (as the VS Code quick fix).
 */
class CarlEgidFixIntention : IntentionAction, LowPriorityAction, DumbAware {
    override fun getText() = message("intention.fix")

    override fun getFamilyName() = message("intention.fix")

    override fun isAvailable(project: Project, editor: Editor?, file: PsiFile?): Boolean {
        if (editor == null || file == null || !file.isPhysical) return false
        return ActionContexts.forProblem(project, editor) != null
    }

    override fun invoke(project: Project, editor: Editor?, file: PsiFile?) {
        val context = editor?.let { ActionContexts.forProblem(project, it) } ?: return
        val carlegid = CarlEgidProject.getInstance(project)
        carlegid.showToolWindow(CarlEgidProject.CHAT_TAB)
        carlegid.send(Prompts.buildActionPrompt("fix", context))
    }

    /** The fix is CarlEgid's turn, not an edit the IDE can preview. */
    override fun generatePreview(project: Project, editor: Editor, file: PsiFile): IntentionPreviewInfo = IntentionPreviewInfo.EMPTY

    override fun startInWriteAction() = false
}
