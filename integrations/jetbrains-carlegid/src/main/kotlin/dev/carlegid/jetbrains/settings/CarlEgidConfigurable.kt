package dev.carlegid.jetbrains.settings

import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.application.ModalityState
import com.intellij.openapi.options.BoundConfigurable
import com.intellij.openapi.project.ProjectManager
import com.intellij.openapi.ui.DialogPanel
import com.intellij.ui.components.JBLabel
import com.intellij.ui.components.JBTextField
import com.intellij.ui.dsl.builder.AlignX
import com.intellij.ui.dsl.builder.bindItem
import com.intellij.ui.dsl.builder.bindSelected
import com.intellij.ui.dsl.builder.bindText
import com.intellij.ui.dsl.builder.panel
import dev.carlegid.jetbrains.CarlEgidBundle
import dev.carlegid.jetbrains.engine.EngineClient
import dev.carlegid.jetbrains.engine.EngineError
import dev.carlegid.jetbrains.message
import dev.carlegid.jetbrains.context.ContextWatcher
import dev.carlegid.jetbrains.core.CarlEgidProject
import dev.carlegid.jetbrains.core.background
import javax.swing.JPasswordField

/**
 * Settings > Tools > CarlEgid: engine and interface addresses, optional token (IDE password safe), model and effort
 * of new tasks, verification level, context sharing, chat view, language. "Test connection" asks the engine for its
 * editor capabilities (GET /api/editor/capabilities).
 */
class CarlEgidConfigurable : BoundConfigurable(message("settings.title")) {
    private val settings get() = CarlEgidSettings.getInstance().state
    private var token = ""
    private var tokenLoaded = false
    private val testResult = JBLabel()
    private var urlField: JBTextField? = null              // "Test connection" reads what is typed, before Apply
    private var tokenField: JPasswordField? = null

    override fun createPanel(): DialogPanel {
        if (!tokenLoaded) {
            token = EngineConfig.storedToken() ?: ""
            tokenLoaded = true
        }
        return panel {
            group(message("settings.group.engine")) {
                row(message("settings.engine.url")) {
                    urlField = textField().bindText(settings::engineUrl).align(AlignX.FILL)
                        .comment(message("settings.engine.url.comment", EngineConfig.DEFAULT_ENGINE_URL)).component
                }
                row(message("settings.interface.url")) {
                    textField().bindText(settings::interfaceUrl).align(AlignX.FILL)
                }
                row(message("settings.token")) {
                    tokenField = passwordField().bindText(::token).align(AlignX.FILL).comment(message("settings.token.comment")).component
                }
                row {
                    button(message("settings.test")) { testConnection() }
                    cell(testResult)
                }
            }
            group(message("settings.group.tasks")) {
                row(message("chat.model")) { textField().bindText(settings::model).comment(message("settings.model.comment")) }
                row(message("chat.effort")) {
                    comboBox(listOf("auto", "fast", "normal", "deep", "heavy")).bindItem({ settings.effort }, { settings.effort = it ?: "auto" })
                }
                row(message("chat.verification")) {
                    comboBox(listOf("", "off", "light", "standard", "thorough")).bindItem({ settings.verification }, { settings.verification = it ?: "" })
                        .comment(message("settings.verification.comment"))
                }
            }
            group(message("settings.group.ide")) {
                row { checkBox(message("settings.share.context")).bindSelected(settings::shareContext) }
                row { checkBox(message("settings.use.web")).bindSelected(settings::useWebInterface) }
                row { checkBox(message("settings.live.diff")).bindSelected(settings::liveDiff) }
                row(message("settings.language")) {
                    comboBox(listOf("auto", "en") + CarlEgidBundle.LANGUAGES).bindItem({ settings.language }, { settings.language = it ?: "auto" })
                        .comment(message("settings.language.comment"))
                }
            }
        }
    }

    override fun apply() {
        super.apply()
        val value = token
        background { EngineConfig.storeToken(value) }
        for (project in ProjectManager.getInstance().openProjects) {
            CarlEgidProject.getInstance(project).client.resetCapabilities()
            ContextWatcher.getInstance(project).schedule()
        }
    }

    /**
     * Tests what is typed in the dialog (before Apply), not the saved settings: an empty field falls back on the
     * saved / environment / CLI value, as the engine client does.
     */
    private fun testConnection() {
        testResult.text = message("settings.test.running")
        val url = urlField?.text?.trim()?.ifBlank { null }?.trimEnd('/') ?: EngineConfig.engineUrl()
        val typedToken = tokenField?.password?.let { String(it).trim() }?.ifBlank { null }
        background {
            val client = EngineClient({ url }, { typedToken ?: EngineConfig.token() })
            val text = try {
                val capabilities = client.capabilities()
                message("settings.test.ok", url, capabilities.api, capabilities.features.sorted().joinToString(", "))
            } catch (failure: EngineError) {
                message("settings.test.failed", failure.message ?: "")
            }
            ApplicationManager.getApplication().invokeLater({ testResult.text = text }, ModalityState.any())
        }
    }
}
