package dev.carlegid.jetbrains.toolwindow

import com.intellij.openapi.Disposable
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.project.Project
import com.intellij.openapi.util.Disposer
import com.intellij.ui.components.JBLabel
import com.intellij.ui.jcef.JBCefApp
import com.intellij.ui.jcef.JBCefBrowser
import dev.carlegid.jetbrains.core.CarlEgidListener
import dev.carlegid.jetbrains.core.CarlEgidProject
import dev.carlegid.jetbrains.message
import dev.carlegid.jetbrains.settings.EngineConfig
import dev.carlegid.jetbrains.settings.CarlEgidSettings
import java.awt.BorderLayout
import java.awt.CardLayout
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.time.Duration
import javax.swing.JPanel
import javax.swing.SwingConstants
import dev.carlegid.jetbrains.core.background

/**
 * The chat of the tool window: CarlEgid's web interface in the embedded browser (JCEF) when the IDE supports it,
 * the setting allows it and the interface answers; otherwise the Swing chat ([SwingChatPanel]) that uses the
 * streaming API directly. "Switch chat view" in the tool window title moves between the two.
 */
class ChatHost(private val project: Project, private val parent: Disposable) : JPanel(CardLayout()) {
    private val carlegid = CarlEgidProject.getInstance(project)
    private var swing: SwingChatPanel? = null
    private var browser: JBCefBrowser? = null

    var showingWeb = false
        private set

    init {
        add(JBLabel(message("chat.connecting"), SwingConstants.CENTER), LOADING)
        showCard(LOADING)
        project.messageBus.connect(parent).subscribe(CarlEgidListener.TOPIC, object : CarlEgidListener {
            override fun conversationChanged(id: String?) {
                browser?.loadURL(carlegid.interfaceUrl())
            }
        })
        chooseView()
        background { carlegid.prewarm() }        // the engine may load the next turn's model now (PC-2.4)
    }

    private fun showCard(card: String) = (layout as CardLayout).show(this, card)

    /** Web interface when possible, else Swing. */
    fun chooseView() {
        if (!CarlEgidSettings.getInstance().state.useWebInterface || !JBCefApp.isSupported()) {
            showSwing()
            return
        }
        background {
            val reachable = interfaceReachable()
            ApplicationManager.getApplication().invokeLater {
                if (project.isDisposed) return@invokeLater
                if (reachable) showWeb() else showSwing()
            }
        }
    }

    fun toggle() {
        if (showingWeb) showSwing() else if (JBCefApp.isSupported()) showWeb()
    }

    private fun showSwing() {
        if (swing == null) swing = SwingChatPanel(project, parent).also { add(it, SWING) }
        showCard(SWING)
        showingWeb = false
    }

    private fun showWeb() {
        val current = browser ?: JBCefBrowser.createBuilder().setUrl(carlegid.interfaceUrl()).build().also {
            browser = it
            Disposer.register(parent, it)
            add(JPanel(BorderLayout()).apply { add(it.component, BorderLayout.CENTER) }, WEB)
        }
        current.loadURL(carlegid.interfaceUrl())
        showCard(WEB)
        showingWeb = true
    }

    private fun interfaceReachable(): Boolean = try {
        val address = EngineConfig.interfaceUrl("/")
        val client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3))
            .sslContext(dev.carlegid.jetbrains.engine.LocalTls.sslContext(address)).build()
        val request = HttpRequest.newBuilder(URI.create(address)).timeout(Duration.ofSeconds(4)).GET().build()
        client.send(request, HttpResponse.BodyHandlers.discarding()).statusCode() < 500
    } catch (_: Exception) {
        false
    }

    companion object {
        private const val LOADING = "loading"
        private const val SWING = "swing"
        private const val WEB = "web"
    }
}
