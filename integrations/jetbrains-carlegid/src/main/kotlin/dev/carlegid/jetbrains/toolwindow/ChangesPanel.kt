package dev.carlegid.jetbrains.toolwindow

import com.intellij.icons.AllIcons
import com.intellij.openapi.Disposable
import com.intellij.openapi.actionSystem.ActionManager
import com.intellij.openapi.actionSystem.ActionUpdateThread
import com.intellij.openapi.actionSystem.AnActionEvent
import com.intellij.openapi.actionSystem.DefaultActionGroup
import com.intellij.openapi.project.DumbAwareAction
import com.intellij.openapi.project.Project
import com.intellij.ui.ColoredTreeCellRenderer
import com.intellij.ui.ScrollPaneFactory
import com.intellij.ui.SimpleTextAttributes
import com.intellij.ui.components.JBLabel
import com.intellij.ui.treeStructure.Tree
import com.intellij.util.ui.JBUI
import com.intellij.util.ui.tree.TreeUtil
import dev.carlegid.jetbrains.core.CarlEgidListener
import dev.carlegid.jetbrains.core.CarlEgidProject
import dev.carlegid.jetbrains.message
import dev.carlegid.jetbrains.review.ChangedFile
import dev.carlegid.jetbrains.review.Hunk
import dev.carlegid.jetbrains.review.LegacyPoint
import dev.carlegid.jetbrains.review.ReviewService
import java.awt.BorderLayout
import java.awt.event.MouseAdapter
import java.awt.event.MouseEvent
import java.io.File
import javax.swing.JPanel
import javax.swing.JTree
import javax.swing.tree.DefaultMutableTreeNode
import javax.swing.tree.DefaultTreeModel

/**
 * "Changes" tab: the files of CarlEgid's latest turn with their hunks. Double click opens the diff viewer at the
 * hunk; the toolbar accepts / rejects the selected hunk or file, everything, or undoes the whole turn.
 */
class ChangesPanel(private val project: Project, parent: Disposable) : JPanel(BorderLayout()) {
    private sealed interface Node
    private data class FileNode(val file: ChangedFile) : Node
    private data class HunkNode(val file: ChangedFile, val hunk: Hunk) : Node
    private data class PointNode(val point: LegacyPoint) : Node
    private data class MessageNode(val text: String) : Node

    private val review = ReviewService.getInstance(project)
    private val root = DefaultMutableTreeNode()
    private val model = DefaultTreeModel(root)
    private val tree = Tree(model)
    private val header = JBLabel().apply { border = JBUI.Borders.empty(4, 8) }

    init {
        tree.isRootVisible = false
        tree.showsRootHandles = true
        tree.cellRenderer = Renderer()
        tree.addMouseListener(object : MouseAdapter() {
            override fun mouseClicked(e: MouseEvent) {
                if (e.clickCount == 2) openSelected()
            }
        })
        val group = DefaultActionGroup(
            action("review.open.diff", AllIcons.Actions.Diff, { selectedFile() != null }) { openSelected() },
            action("review.accept", AllIcons.Actions.Checked, { selectedFile() != null }) { acceptSelected() },
            action("review.reject", AllIcons.Actions.Rollback, { selectedFile() != null }) { rejectSelected() },
            com.intellij.openapi.actionSystem.Separator.getInstance(),
            action("review.accept.all", AllIcons.Actions.Selectall, { review.changes?.checkpoint != null }) { review.acceptAll() },
            action("review.reject.all", AllIcons.Actions.Cancel, { review.changes?.checkpoint != null }) { review.rejectAll() },
            action("review.undo", AllIcons.Actions.Undo, { true }) {
                val point = (selectedNode() as? PointNode)?.point?.id
                review.undoTurn(point)
            },
            action("review.refresh", AllIcons.Actions.Refresh, { true }) { review.refresh() },
        )
        val toolbar = ActionManager.getInstance().createActionToolbar("CarlEgidChanges", group, true)
        toolbar.targetComponent = this
        val top = JPanel(BorderLayout())
        top.add(toolbar.component, BorderLayout.NORTH)
        top.add(header, BorderLayout.SOUTH)
        add(top, BorderLayout.NORTH)
        add(ScrollPaneFactory.createScrollPane(tree), BorderLayout.CENTER)
        project.messageBus.connect(parent).subscribe(CarlEgidListener.TOPIC, object : CarlEgidListener {
            override fun reviewRefreshed() = rebuild()
        })
        rebuild()
    }

    private fun action(key: String, icon: javax.swing.Icon, enabled: () -> Boolean, run: () -> Unit) =
        object : DumbAwareAction(message(key), null, icon) {
            override fun actionPerformed(e: AnActionEvent) = run()
            override fun update(e: AnActionEvent) {
                e.presentation.text = message(key)
                e.presentation.isEnabled = enabled()
            }
            override fun getActionUpdateThread() = ActionUpdateThread.EDT
        }

    private fun selectedNode(): Node? = (tree.lastSelectedPathComponent as? DefaultMutableTreeNode)?.userObject as? Node

    private fun selectedFile(): ChangedFile? = when (val node = selectedNode()) {
        is FileNode -> node.file
        is HunkNode -> node.file
        else -> null
    }

    private fun openSelected() {
        when (val node = selectedNode()) {
            is FileNode -> review.openDiff(node.file)
            is HunkNode -> review.openDiff(node.file, node.hunk)
            else -> {}
        }
    }

    private fun acceptSelected() {
        when (val node = selectedNode()) {
            is FileNode -> review.acceptFile(node.file)
            is HunkNode -> review.acceptHunk(node.file, node.hunk)
            else -> {}
        }
    }

    private fun rejectSelected() {
        when (val node = selectedNode()) {
            is FileNode -> review.rejectFile(node.file)
            is HunkNode -> review.rejectHunk(node.file, node.hunk)
            else -> {}
        }
    }

    private fun rebuild() {
        root.removeAllChildren()
        val changes = review.changes
        val legacy = review.legacyPoints
        val checkpoint = changes?.checkpoint
        header.text = when {
            review.error.isNotEmpty() -> review.error
            checkpoint != null -> message("review.turn", checkpoint.id, checkpoint.label.take(60))
            else -> ""
        }
        header.isVisible = header.text.isNotEmpty()
        when {
            CarlEgidProject.getInstance(project).conversationId == null -> root.add(DefaultMutableTreeNode(MessageNode(message("review.no.chat"))))
            legacy != null -> {
                if (legacy.isEmpty()) root.add(DefaultMutableTreeNode(MessageNode(message("review.none"))))
                legacy.forEach { root.add(DefaultMutableTreeNode(PointNode(it))) }
            }
            else -> {
                val files = changes?.files?.filter { it.status != "unchanged" } ?: emptyList()
                if (files.isEmpty()) root.add(DefaultMutableTreeNode(MessageNode(review.error.ifEmpty { message("review.none") })))
                for (file in files) {
                    val fileNode = DefaultMutableTreeNode(FileNode(file))
                    file.hunks.forEach { fileNode.add(DefaultMutableTreeNode(HunkNode(file, it))) }
                    root.add(fileNode)
                }
            }
        }
        model.reload()
        TreeUtil.expandAll(tree)
    }

    private class Renderer : ColoredTreeCellRenderer() {
        override fun customizeCellRenderer(tree: JTree, value: Any?, selected: Boolean, expanded: Boolean, leaf: Boolean, row: Int, hasFocus: Boolean) {
            when (val node = (value as? DefaultMutableTreeNode)?.userObject) {
                is FileNode -> {
                    val file = node.file
                    icon = when (file.status) {
                        "added" -> AllIcons.General.Add
                        "deleted" -> AllIcons.General.Remove
                        else -> AllIcons.Actions.Edit
                    }
                    append(File(file.path).name)
                    val folder = File(file.relative.ifEmpty { file.path }).parent ?: ""
                    if (folder.isNotEmpty()) append("  $folder", SimpleTextAttributes.GRAYED_ATTRIBUTES)
                    append("  +${file.added} −${file.removed}", SimpleTextAttributes.GRAYED_ATTRIBUTES)
                    when (file.status) {
                        "added" -> append("  " + message("review.status.new"), SimpleTextAttributes.GRAYED_ATTRIBUTES)
                        "deleted" -> append("  " + message("review.status.deleted"), SimpleTextAttributes.GRAYED_ATTRIBUTES)
                    }
                    append("  " + if (file.tooLarge) message("review.too.large") else if (file.pending > 0)
                        message("review.to.review", file.pending) else message("review.reviewed"), SimpleTextAttributes.GRAYED_ITALIC_ATTRIBUTES)
                }
                is HunkNode -> {
                    val hunk = node.hunk
                    icon = if (hunk.accepted) AllIcons.Actions.Checked else AllIcons.Actions.Diff
                    append(hunk.header, if (hunk.accepted) SimpleTextAttributes.GRAYED_ATTRIBUTES else SimpleTextAttributes.REGULAR_ATTRIBUTES)
                    append("  " + hunk.preview(), SimpleTextAttributes.GRAYED_ATTRIBUTES)
                }
                is PointNode -> {
                    icon = AllIcons.Vcs.History
                    append("#${node.point.id} ${node.point.label}")
                    append("  " + message("review.files", node.point.files.size), SimpleTextAttributes.GRAYED_ATTRIBUTES)
                }
                is MessageNode -> append(node.text, SimpleTextAttributes.GRAYED_ATTRIBUTES)
                else -> {}
            }
        }
    }
}
