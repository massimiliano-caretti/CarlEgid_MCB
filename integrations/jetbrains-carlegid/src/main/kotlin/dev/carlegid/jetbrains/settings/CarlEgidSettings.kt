package dev.carlegid.jetbrains.settings

import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.intellij.credentialStore.CredentialAttributes
import com.intellij.credentialStore.generateServiceName
import com.intellij.ide.passwordSafe.PasswordSafe
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.components.PersistentStateComponent
import com.intellij.openapi.components.Service
import com.intellij.openapi.components.State
import com.intellij.openapi.components.Storage
import java.nio.file.Files
import java.nio.file.Path
import java.nio.file.Paths

/**
 * Application settings of the plugin (Settings > Tools > CarlEgid), stored in carlegid.xml.
 * The token is never stored here: it lives in the IDE password safe (see [EngineConfig]).
 */
@Service(Service.Level.APP)
@State(name = "CarlEgidSettings", storages = [Storage("carlegid.xml")])
class CarlEgidSettings : PersistentStateComponent<CarlEgidSettings.SettingsState> {

    data class SettingsState(
        /** Empty: CARLEGID_ENGINE_URL, the CLI configuration, then this computer's engine (https, then http). */
        var engineUrl: String = "",
        var interfaceUrl: String = "",
        var model: String = "auto",
        var effort: String = "auto",
        var verification: String = "",
        var shareContext: Boolean = true,
        var liveDiff: Boolean = true,
        /** Chat tab: the web interface in an embedded browser (JCEF) when it is available and reachable. */
        var useWebInterface: Boolean = true,
        /** "auto" (IDE / system language) or en, it, fr, es, de, pt, ru, zh, ja. */
        var language: String = "auto",
    )

    private var state = SettingsState()

    override fun getState(): SettingsState = state

    override fun loadState(loaded: SettingsState) {
        state = loaded
    }

    companion object {
        fun getInstance(): CarlEgidSettings = ApplicationManager.getApplication().getService(CarlEgidSettings::class.java)
    }
}

/**
 * Where the engine is and how to authenticate, resolved like the other CarlEgid clients:
 *
 *  - engine address: the setting; else CARLEGID_ENGINE_URL; else "engine_url" of ~/.config/carlegid/cli.json (the
 *    CarlEgid CLI); else this computer's engine, found over https then http (the engine serves HTTPS on the network);
 *  - token: accounts are mandatory and every chat belongs to its account: the session of Tools > CarlEgid > Sign In
 *    (IDE password safe), else CARLEGID_TOKEN, else "token" of ~/.config/carlegid/cli.json, exactly as the CLI reads it.
 */
object EngineConfig {
    const val DEFAULT_ENGINE_URL = "https://127.0.0.1:8780"
    const val DEFAULT_INTERFACE_URL = "https://127.0.0.1:8781"
    private val LOCAL_ENGINES = listOf("https://127.0.0.1:8780", "http://127.0.0.1:8780")

    @Volatile
    private var detected: String? = null

    /** This computer's engine: the first of https / http that answers (detected once, again with [forget]). */
    fun localEngine(): String = detected ?: (LocalTls.detect(LOCAL_ENGINES) ?: DEFAULT_ENGINE_URL).also { detected = it }

    fun forget() {
        detected = null
    }

    private val tokenAttributes = CredentialAttributes(generateServiceName("CarlEgid", "engine token"))

    fun cliConfigPath(): Path = Paths.get(System.getProperty("user.home"), ".config", "carlegid", "cli.json")

    fun cliConfig(): JsonObject = try {
        JsonParser.parseString(Files.readString(cliConfigPath())).asJsonObject
    } catch (_: Exception) {
        JsonObject()
    }

    private fun cliString(key: String): String? =
        cliConfig().get(key)?.takeIf { it.isJsonPrimitive }?.asString?.trim()?.ifBlank { null }

    fun engineUrl(): String {
        val configured = CarlEgidSettings.getInstance().state.engineUrl.trim()
        val url = configured.ifBlank { null }
            ?: System.getenv("CARLEGID_ENGINE_URL")?.trim()?.ifBlank { null }
            ?: cliString("engine_url")
            ?: localEngine()
        return url.trimEnd('/')
    }

    /** The web interface: the setting, else the engine's scheme and host on the interface port (8781). */
    fun interfaceUrl(path: String = ""): String {
        val configured = CarlEgidSettings.getInstance().state.interfaceUrl.trim().ifBlank { null }
        val base = configured ?: engineUrl().replace(Regex(":8780$"), ":8781")
        return base.trimEnd('/') + path
    }

    @Volatile
    private var cachedToken: Pair<String?, Long>? = null
    private const val TOKEN_CACHE_MS = 60_000L

    /** The token saved in the settings page (password safe, read at most once a minute). Not on the EDT: the safe can be slow. */
    fun storedToken(): String? {
        val now = System.currentTimeMillis()
        cachedToken?.let { (token, at) -> if (now - at < TOKEN_CACHE_MS) return token }
        val token = PasswordSafe.instance.getPassword(tokenAttributes)?.ifBlank { null }
        cachedToken = token to now
        return token
    }

    fun storeToken(token: String?) {
        val value = token?.trim()?.ifBlank { null }
        PasswordSafe.instance.setPassword(tokenAttributes, value)
        cachedToken = value to System.currentTimeMillis()
    }

    /** Where the token comes from, for the settings page: "settings", "env", "cli" or "" (none: owner on this computer). */
    fun tokenSource(): String = when {
        storedToken() != null -> "settings"
        !System.getenv("CARLEGID_TOKEN").isNullOrBlank() -> "env"
        cliString("token") != null -> "cli"
        else -> ""
    }

    fun token(): String? = storedToken()
        ?: System.getenv("CARLEGID_TOKEN")?.trim()?.ifBlank { null }
        ?: cliString("token")
}
