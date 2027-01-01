package dev.carlegid.jetbrains.engine

import com.google.gson.Gson
import com.google.gson.JsonElement
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import java.io.IOException
import java.io.InputStream
import java.io.InputStreamReader
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.nio.charset.StandardCharsets
import java.time.Duration

/** Error answered by the engine (status + detail) or engine not reachable (status 0). */
class EngineError(message: String, val status: Int = 0) : IOException(message)

/** GET /api/editor/capabilities: {api, features}; an engine without the endpoint is {api: 1, features: []}. */
data class Capabilities(val api: Int, val features: Set<String>)

/** Handle of a running answer stream: [abort] cuts the connection (the reading thread ends with an IOException). */
class ChatStream {
    @Volatile
    var aborted = false
        private set

    @Volatile
    internal var input: InputStream? = null

    fun abort() {
        aborted = true
        runCatching { input?.close() }
    }
}

/**
 * HTTP client of the CarlEgid engine: the same API as the VS Code extension (lib/engine_client.js), only the
 * configured engine address, no other network access. Blocking calls: use them from a background thread.
 *
 * Authentication: accounts are mandatory and every chat belongs to its account, so the session token of the signed-in
 * account (Tools > CarlEgid > Sign In, kept in the IDE password safe) is sent as "Authorization: Bearer ...", as the
 * CLI does. HTTPS is verified against CarlEgid's local certificate authority ([LocalTls]).
 */
class EngineClient(private val baseUrl: () -> String, private val token: () -> String?) {
    @Volatile
    private var built: Pair<String, HttpClient>? = null

    /** One HTTP client per engine address: its TLS trusts the local authority of that address ([LocalTls]). */
    private val http: HttpClient
        get() {
            val address = baseUrl().trimEnd('/')
            built?.let { (url, client) -> if (url == address) return client }
            val client = HttpClient.newBuilder()
                .version(HttpClient.Version.HTTP_1_1)
                .connectTimeout(Duration.ofSeconds(5))
                .followRedirects(HttpClient.Redirect.NEVER)
                .sslContext(LocalTls.sslContext(address))
                .build()
            built = address to client
            return client
        }

    /** After the local authority was made anew: pinned again and the next request builds a new client. */
    fun retrust(): Boolean = (LocalTls.repin(baseUrl()) != null).also { if (it) built = null }
    private val gson = Gson()

    @Volatile
    private var capabilities: Capabilities? = null

    fun url(path: String): String = baseUrl().trimEnd('/') + path

    private fun build(path: String, method: String, body: Any?, timeout: Duration?): HttpRequest {
        val builder = HttpRequest.newBuilder(URI.create(url(path)))
            .header("Content-Type", "application/json")
            .header("Accept", "application/json, text/event-stream")
        timeout?.let(builder::timeout)
        token()?.let { builder.header("Authorization", "Bearer $it") }
        val publisher = if (body == null) HttpRequest.BodyPublishers.noBody()
        else HttpRequest.BodyPublishers.ofString(if (body is JsonElement) body.toString() else gson.toJson(body))
        return builder.method(method, publisher).build()
    }

    private fun detail(status: Int, text: String): String {
        val parsed = runCatching { JsonParser.parseString(text) }.getOrNull()
        val detail = parsed?.takeIf { it.isJsonObject }?.asJsonObject?.get("detail")
        return when {
            detail == null || detail.isJsonNull -> "HTTP $status"
            detail.isJsonPrimitive -> detail.asString
            else -> detail.toString()
        }
    }

    /** An engine address the HTTP client cannot use (no http:// or https://, spaces...): an EngineError like the others. */
    private fun invalidAddress(error: IllegalArgumentException) =
        EngineError("Invalid CarlEgid engine address '${baseUrl()}' (${error.message ?: "not a URL"})", 0)

    /** A JSON request; null for an empty answer. */
    fun request(path: String, method: String = "GET", body: Any? = null, timeout: Duration = Duration.ofSeconds(30)): JsonElement? {
        val response = try {
            http.send(build(path, method, body, timeout), HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8))
        } catch (error: InterruptedException) {
            Thread.currentThread().interrupt()
            throw EngineError("Interrupted", 0)
        } catch (error: IOException) {
            throw EngineError("CarlEgid engine not reachable (${error.message ?: error.javaClass.simpleName})", 0)
        } catch (error: IllegalArgumentException) {
            throw invalidAddress(error)
        }
        if (response.statusCode() !in 200..299) throw EngineError(detail(response.statusCode(), response.body()), response.statusCode())
        val text = response.body()
        return if (text.isNullOrBlank()) null else JsonParser.parseString(text)
    }

    fun requestObject(path: String, method: String = "GET", body: Any? = null): JsonObject =
        request(path, method, body)?.takeIf { it.isJsonObject }?.asJsonObject ?: JsonObject()

    /** True when the engine answers GET /api/health. */
    fun ping(): Boolean = try {
        request("/api/health", timeout = Duration.ofSeconds(4))
        true
    } catch (_: EngineError) {
        false
    }

    fun capabilities(): Capabilities {
        capabilities?.let { return it }
        val result = try {
            val data = requestObject("/api/editor/capabilities")
            Capabilities(
                api = data.get("api")?.takeIf { it.isJsonPrimitive }?.asInt ?: 1,
                features = data.getAsJsonArray("features")?.mapNotNull { it.takeIf { e -> e.isJsonPrimitive }?.asString }?.toSet() ?: emptySet(),
            )
        } catch (error: EngineError) {
            if (error.status != 404 && error.status != 405) throw error      // engine down: ask again next time
            Capabilities(1, emptySet())
        }
        capabilities = result
        return result
    }

    fun resetCapabilities() {
        capabilities = null
    }

    fun has(feature: String): Boolean = try {
        feature in capabilities().features
    } catch (_: EngineError) {
        false
    }

    /**
     * POST /api/chat and the events of the answer, one by one, in order, on the calling thread. Returns when the
     * stream ends (or [stream] is aborted: then it returns normally too).
     */
    fun streamChat(body: JsonObject, stream: ChatStream, onEvent: (JsonObject) -> Unit) {
        val response = try {
            http.send(build("/api/chat", "POST", body, null), HttpResponse.BodyHandlers.ofInputStream())
        } catch (error: InterruptedException) {
            Thread.currentThread().interrupt()
            return
        } catch (error: IOException) {
            if (stream.aborted) return
            throw EngineError("CarlEgid engine not reachable (${error.message ?: error.javaClass.simpleName})", 0)
        } catch (error: IllegalArgumentException) {
            throw invalidAddress(error)
        }
        val input = response.body()
        if (response.statusCode() !in 200..299) {
            val text = input.use { String(it.readAllBytes(), StandardCharsets.UTF_8) }
            throw EngineError(detail(response.statusCode(), text), response.statusCode())
        }
        stream.input = input
        if (stream.aborted) runCatching { input.close() }
        val parser = SseParser()
        try {
            InputStreamReader(input, StandardCharsets.UTF_8).use { reader ->
                val chunk = CharArray(8192)
                while (true) {
                    val read = reader.read(chunk)
                    if (read < 0) break
                    parser.feed(String(chunk, 0, read)).forEach(onEvent)
                }
            }
        } catch (error: IOException) {
            if (stream.aborted) return
            throw EngineError("CarlEgid: the answer stream was interrupted (${error.message})", 0)
        }
        parser.flush().forEach(onEvent)
    }
}
