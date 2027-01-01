package dev.carlegid.jetbrains.core

import com.google.gson.JsonObject
import com.intellij.notification.NotificationAction
import com.intellij.notification.NotificationGroupManager
import com.intellij.notification.NotificationType
import com.intellij.openapi.wm.ToolWindowManager
import dev.carlegid.jetbrains.message

/**
 * The decisions the engine accepts for a permission request, each one an explicit button (same rules as
 * renderPermission in integrations/vscode-carlegid/lib/render.js):
 *  - destructive actions: only "No" (deny) or "Yes, do it" (confirm_destructive);
 *  - otherwise Deny, Always allow in this chat, Always allow in this folder (when the engine offers it), the impact
 *    grants the engine lists, and Allow once (or Allow this command).
 */
object PermissionChoices {
    data class Choice(val decision: String, val label: String, val primary: Boolean = false, val danger: Boolean = false)

    fun isDestructive(event: JsonObject): Boolean = event.get("destructive")?.let { !it.isJsonNull } ?: false

    fun grants(event: JsonObject): List<String> =
        event.getAsJsonObject("impact")?.getAsJsonArray("grants")?.mapNotNull { it.takeIf { g -> g.isJsonPrimitive }?.asString } ?: emptyList()

    fun choices(event: JsonObject): List<Choice> {
        if (isDestructive(event)) {
            return listOf(Choice("deny", message("permission.no")), Choice("confirm_destructive", message("permission.yes.do.it"), danger = true))
        }
        val grants = grants(event)
        val result = mutableListOf(
            Choice("deny", message("permission.deny"), danger = true),
            Choice("allow_always", message("permission.allow.always")),
        )
        if (!event.get("folder")?.takeIf { it.isJsonPrimitive }?.asString.isNullOrEmpty()) {
            result.add(Choice("allow_folder", message("permission.allow.folder")))
        }
        for (grant in grants) {
            when (grant) {
                "allow_turn" -> result.add(Choice(grant, message("permission.allow.turn")))
                "allow_hour" -> result.add(Choice(grant, message("permission.allow.hour")))
                "allow_project" -> result.add(Choice(grant, message("permission.allow.project")))
            }
        }
        result.add(
            if ("allow_command" in grants) Choice("allow_command", message("permission.allow.command"), primary = true)
            else Choice("allow_once", message("permission.allow.once"), primary = true),
        )
        return result
    }
}

/** Permission request while the CarlEgid tool window is hidden: a notification with explicit choices (dismissing decides nothing). */
object PermissionNotifier {
    fun notifyIfHidden(carlegid: CarlEgidProject, event: JsonObject) {
        val project = carlegid.project
        if (project.isDisposed) return
        val window = ToolWindowManager.getInstance(project).getToolWindow(CarlEgidProject.TOOL_WINDOW_ID)
        if (window != null && window.isVisible) return
        val requestId = event.get("request_id")?.asString ?: return
        val summary = (event.get("summary")?.takeIf { it.isJsonPrimitive }?.asString ?: event.get("tool")?.asString ?: "")
            .lineSequence().firstOrNull().orEmpty().take(200)
        val notification = NotificationGroupManager.getInstance().getNotificationGroup(NOTIFICATION_GROUP)
            .createNotification(message("permission.asks", summary), NotificationType.WARNING)
        notification.addAction(NotificationAction.createSimpleExpiring(message("permission.open")) {
            carlegid.showToolWindow(CarlEgidProject.CHAT_TAB)
        })
        // Simple choices only: a destructive action or one with impact grants is decided in the tool window
        if (!PermissionChoices.isDestructive(event) && PermissionChoices.grants(event).isEmpty()) {
            notification.addAction(NotificationAction.createSimpleExpiring(message("permission.allow.once")) {
                if (carlegid.pendingPermissions.containsKey(requestId)) carlegid.decide(requestId, "allow_once")
            })
        }
        notification.addAction(NotificationAction.createSimpleExpiring(message("permission.deny")) {
            if (carlegid.pendingPermissions.containsKey(requestId)) carlegid.decide(requestId, "deny")
        })
        notification.notify(project)
    }

    const val NOTIFICATION_GROUP = "CarlEgid"
}
