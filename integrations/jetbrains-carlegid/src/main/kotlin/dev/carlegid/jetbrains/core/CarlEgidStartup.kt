package dev.carlegid.jetbrains.core

import com.intellij.openapi.project.Project
import com.intellij.openapi.startup.ProjectActivity
import dev.carlegid.jetbrains.context.ContextWatcher
import dev.carlegid.jetbrains.review.LiveDiffService
import dev.carlegid.jetbrains.review.ReviewService

/** When a project opens: share the editor context, show live diffs while CarlEgid writes, load the changes to review. */
class CarlEgidStartup : ProjectActivity {
    override suspend fun execute(project: Project) {
        ContextWatcher.getInstance(project).install()
        LiveDiffService.getInstance(project).install()
        ReviewService.getInstance(project).refresh()
    }
}
