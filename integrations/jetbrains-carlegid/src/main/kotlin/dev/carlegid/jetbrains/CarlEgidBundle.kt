package dev.carlegid.jetbrains

import com.intellij.DynamicBundle
import com.intellij.openapi.diagnostic.logger
import dev.carlegid.jetbrains.settings.CarlEgidSettings
import org.jetbrains.annotations.Nls
import org.jetbrains.annotations.NonNls
import org.jetbrains.annotations.PropertyKey
import java.util.Locale
import java.util.MissingResourceException
import java.util.ResourceBundle
import java.util.concurrent.ConcurrentHashMap

/**
 * Texts of the plugin: English source in messages/CarlEgidBundle.properties, translations in
 * CarlEgidBundle_<language>.properties for the 8 languages of CarlEgid (it, fr, es, de, pt, ru, zh, ja).
 *
 * The language is the one chosen in the CarlEgid settings page, or (auto) the IDE language pack, or the language of
 * the operating system. The same code goes to the engine ("language" of POST /api/chat), so CarlEgid answers in it.
 *
 * Placeholders are {0}, {1}... replaced literally (no MessageFormat: apostrophes in translations stay as they are).
 * The texts of plugin.xml (actions, tool window, settings page) are resolved by the platform from the same bundle.
 */
object CarlEgidBundle {
    @NonNls
    const val BUNDLE = "messages.CarlEgidBundle"

    /** Languages with a translation table; English is the base bundle. */
    val LANGUAGES = listOf("it", "fr", "es", "de", "pt", "ru", "zh", "ja")

    private val bundles = ConcurrentHashMap<String, ResourceBundle>()
    private val log = logger<CarlEgidBundle>()

    /** "it", "fr", ... or "en": the language of the texts and of CarlEgid's answers. */
    fun languageCode(): String {
        val chosen = runCatching { CarlEgidSettings.getInstance().state.language }.getOrDefault("auto").lowercase()
        if (chosen.isNotBlank() && chosen != "auto") return if (chosen in LANGUAGES) chosen else "en"
        val ide = runCatching { DynamicBundle.getLocale().language }.getOrDefault("en")
        val code = if (ide.isNotBlank() && ide != "en") ide else Locale.getDefault().language
        return if (code in LANGUAGES) code else "en"
    }

    private fun bundle(): ResourceBundle {
        val code = languageCode()
        return bundles.getOrPut(code) {
            ResourceBundle.getBundle(
                BUNDLE, if (code == "en") Locale.ROOT else Locale.forLanguageTag(code),
                CarlEgidBundle::class.java.classLoader,
                ResourceBundle.Control.getNoFallbackControl(ResourceBundle.Control.FORMAT_PROPERTIES),
            )
        }
    }

    @Nls
    fun message(@PropertyKey(resourceBundle = BUNDLE) key: String, vararg params: Any?): String {
        val template = try {
            bundle().getString(key)
        } catch (_: MissingResourceException) {
            log.warn("CarlEgid: missing text $key")
            key
        }
        return fill(template, params)
    }

    /** {0}, {1}... replaced by the parameters (missing ones stay as they are). */
    fun fill(template: String, params: Array<out Any?>): String {
        if (params.isEmpty()) return template
        var text = template
        params.forEachIndexed { index, value -> text = text.replace("{$index}", value?.toString() ?: "") }
        return text
    }
}

/** Shorthand used across the plugin. */
@Nls
fun message(@PropertyKey(resourceBundle = CarlEgidBundle.BUNDLE) key: String, vararg params: Any?): String =
    CarlEgidBundle.message(key, *params)
