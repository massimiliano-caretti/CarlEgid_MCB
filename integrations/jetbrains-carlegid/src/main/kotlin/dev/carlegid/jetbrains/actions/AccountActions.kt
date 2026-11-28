package dev.carlegid.jetbrains.actions

import com.intellij.notification.NotificationType
import com.intellij.openapi.actionSystem.AnActionEvent
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.project.Project
import com.intellij.openapi.ui.Messages
import dev.carlegid.jetbrains.core.CarlEgidProject
import dev.carlegid.jetbrains.core.background
import dev.carlegid.jetbrains.engine.EngineClient
import dev.carlegid.jetbrains.engine.EngineError
import dev.carlegid.jetbrains.message
import dev.carlegid.jetbrains.settings.EngineConfig

/**
 * Tools > CarlEgid > Sign In / Sign Out: accounts are mandatory and every chat belongs to its account. The password
 * is asked in a masked dialog, the authenticator code when the account uses two-step sign-in; the session token goes
 * into the IDE password safe ([EngineConfig.storeToken]) and is never shown or logged.
 */
class SignInAction : CarlEgidAction("action.CarlEgid.SignIn.text") {
    override fun perform(project: Project, carlegid: CarlEgidProject, e: AnActionEvent) {
        val username = Messages.showInputDialog(project, message("signin.username"), message("signin.title"), null)
            ?.trim()?.ifBlank { null } ?: return
        val password = Messages.showPasswordDialog(project, message("signin.password"), message("signin.title"), null)
            ?.ifBlank { null } ?: return
        signIn(project, carlegid, username, password, null)
    }

    private fun signIn(project: Project, carlegid: CarlEgidProject, username: String, password: String, code: String?) {
        background {
            val client = EngineClient({ EngineConfig.engineUrl() }, { null })
            val body = mutableMapOf("username" to username, "password" to password)
            code?.let { body["code"] = it }
            val outcome: () -> Unit = try {
                val answer = client.requestObject("/api/auth/login", "POST", body)
                when {
                    answer.get("totp_required")?.asBoolean == true -> {
                        {
                            Messages.showPasswordDialog(project, message("signin.code"), message("signin.title"), null)
                                ?.trim()?.ifBlank { null }?.let { signIn(project, carlegid, username, password, it) }
                        }
                    }
                    answer.get("token")?.asString.isNullOrBlank() -> { { notify(project, message("signin.failed", "no session"), NotificationType.ERROR) } }
                    else -> {
                        EngineConfig.storeToken(answer.get("token").asString)
                        carlegid.client.resetCapabilities()
                        val user = answer.getAsJsonObject("user")
                        val name = user?.get("display_name")?.takeIf { !it.isJsonNull }?.asString ?: username
                        ({ notify(project, message("signin.done", name)) })
                    }
                }
            } catch (failure: EngineError) {
                { notify(project, message("signin.failed", failure.message ?: ""), NotificationType.ERROR) }
            }
            ApplicationManager.getApplication().invokeLater { if (!project.isDisposed) outcome() }
        }
    }
}

class SignOutAction : CarlEgidAction("action.CarlEgid.SignOut.text") {
    override fun perform(project: Project, carlegid: CarlEgidProject, e: AnActionEvent) {
        background {
            val token = EngineConfig.storedToken()
            if (token != null) {
                try {
                    EngineClient({ EngineConfig.engineUrl() }, { token }).request("/api/auth/logout", "POST", emptyMap<String, String>())
                } catch (_: EngineError) { /* an engine off: the session is forgotten here all the same */ }
            }
            EngineConfig.storeToken(null)
            ApplicationManager.getApplication().invokeLater { if (!project.isDisposed) notify(project, message("signin.signedOut")) }
        }
    }
}
