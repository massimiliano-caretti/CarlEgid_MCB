package dev.carlegid.jetbrains.review

import com.intellij.openapi.fileEditor.FileEditor
import com.intellij.openapi.project.DumbAware
import com.intellij.openapi.project.Project
import com.intellij.openapi.vfs.VirtualFile
import com.intellij.ui.EditorNotificationPanel
import com.intellij.ui.EditorNotificationProvider
import dev.carlegid.jetbrains.message
import java.util.function.Function
import javax.swing.JComponent

/** Banner above an editor whose file CarlEgid's latest turn changed: Open diff, Accept file, Reject file. */
class ReviewEditorNotification : EditorNotificationProvider, DumbAware {
    override fun collectNotificationData(project: Project, file: VirtualFile): Function<in FileEditor, out JComponent?>? {
        if (!file.isInLocalFileSystem) return null
        val review = ReviewService.getInstance(project)
        val changed = review.fileFor(file.path) ?: return null
        if (changed.pending == 0) return null
        return Function { editor ->
            EditorNotificationPanel(editor, EditorNotificationPanel.Status.Info).apply {
                text = message("review.banner", changed.pending)
                createActionLabel(message("review.open.diff")) { review.openDiff(changed) }
                createActionLabel(message("review.accept.file")) { review.acceptFile(changed) }
                createActionLabel(message("review.reject.file")) { review.rejectFile(changed) }
            }
        }
    }
}
