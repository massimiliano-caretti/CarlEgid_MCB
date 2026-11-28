package dev.carlegid.jetbrains.engine

import java.io.ByteArrayInputStream
import java.net.InetAddress
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.nio.file.Files
import java.nio.file.Path
import java.nio.file.Paths
import java.nio.file.attribute.PosixFilePermissions
import java.security.KeyStore
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.time.Duration
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

/**
 * HTTPS to CarlEgid's engine, trusting its own local certificate authority (engine/core/platform/tls.py), as the CLI
 * and the Python client do (their local_tls.py): the authority of the engine folder (CARLEGID_HOME/data/tls/authority/
 * authority.pem), else the one pinned in ~/.config/carlegid/authority.pem (shared with the CLI), else - on this
 * computer only - downloaded once from GET /api/tls/authority.crt over the loopback and pinned there (0600). An engine
 * of before (self-signed, no authority) is accepted on the loopback only; another host is always verified against
 * the system's authorities plus the local one.
 */
object LocalTls {
    const val AUTHORITY_ROUTE = "/api/tls/authority.crt"

    fun pinnedPath(): Path = Paths.get(System.getProperty("user.home"), ".config", "carlegid", "authority.pem")

    fun isLoopback(host: String?): Boolean = when {
        host.isNullOrBlank() || host == "localhost" -> true
        else -> try { InetAddress.getByName(host).isLoopbackAddress } catch (_: Exception) { false }
    }

    private fun authorityFile(): Path? {
        val home = System.getenv("CARLEGID_HOME")?.trim()?.ifBlank { null }
        val engine = home?.let { Paths.get(it, "data", "tls", "authority", "authority.pem") }
        return listOfNotNull(engine, pinnedPath()).firstOrNull { Files.isRegularFile(it) }
    }

    private val trustAll = object : X509TrustManager {
        override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) {}
        override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {}
        override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
    }

    private fun contextOf(managers: Array<TrustManager>): SSLContext =
        SSLContext.getInstance("TLS").apply { init(null, managers, null) }

    /** The PUBLIC certificate of the authority, downloaded over the loopback and pinned 0600 (null when impossible). */
    fun repin(baseUrl: String): Path? {
        val uri = URI.create(baseUrl.trimEnd('/') + AUTHORITY_ROUTE)
        if (uri.scheme != "https" || !isLoopback(uri.host)) return null
        return try {
            val client = HttpClient.newBuilder().sslContext(contextOf(arrayOf(trustAll)))
                .connectTimeout(Duration.ofSeconds(2)).build()
            val pem = client.send(HttpRequest.newBuilder(uri).timeout(Duration.ofSeconds(3)).GET().build(),
                HttpResponse.BodyHandlers.ofString()).body()
            if (!pem.contains("-----BEGIN CERTIFICATE-----") || pem.contains("PRIVATE")) return null
            val target = pinnedPath()
            Files.createDirectories(target.parent)
            Files.writeString(target, pem)
            try {
                Files.setPosixFilePermissions(target, PosixFilePermissions.fromString("rw-------"))
            } catch (_: UnsupportedOperationException) { /* Windows: the user's profile protects it */ }
            target
        } catch (_: Exception) {
            null
        }
    }

    /** A trust manager that accepts what the system trusts OR what the local authority signed. */
    private fun withAuthority(authority: Path): X509TrustManager {
        val certificate = CertificateFactory.getInstance("X.509")
            .generateCertificate(ByteArrayInputStream(Files.readAllBytes(authority))) as X509Certificate
        val local = KeyStore.getInstance(KeyStore.getDefaultType()).apply { load(null); setCertificateEntry("carlegid", certificate) }
        fun managerOf(store: KeyStore?): X509TrustManager = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
            .apply { init(store) }.trustManagers.filterIsInstance<X509TrustManager>().first()
        val system = managerOf(null)
        val carlegid = managerOf(local)
        return object : X509TrustManager {
            override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) = system.checkClientTrusted(chain, authType)
            override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
                try {
                    carlegid.checkServerTrusted(chain, authType)
                } catch (_: Exception) {
                    system.checkServerTrusted(chain, authType)
                }
            }
            override fun getAcceptedIssuers(): Array<X509Certificate> = system.acceptedIssuers + carlegid.acceptedIssuers
        }
    }

    /** The SSL context for this engine address (see the object's description). */
    fun sslContext(baseUrl: String): SSLContext {
        val uri = try { URI.create(baseUrl) } catch (_: Exception) { return SSLContext.getDefault() }
        val loopback = isLoopback(uri.host)
        val authority = authorityFile() ?: if (loopback && uri.scheme == "https") repin(baseUrl) else null
        return when {
            authority != null -> contextOf(arrayOf(withAuthority(authority)))
            loopback -> contextOf(arrayOf(trustAll))          // an engine of before: its self-signed certificate, here only
            else -> SSLContext.getDefault()
        }
    }

    /** The first address whose /api/health answers (https before http on this computer); null when none does. */
    fun detect(candidates: List<String>): String? = candidates.firstOrNull { url ->
        try {
            val client = HttpClient.newBuilder().sslContext(sslContext(url)).connectTimeout(Duration.ofMillis(1500)).build()
            client.send(HttpRequest.newBuilder(URI.create(url.trimEnd('/') + "/api/health"))
                .timeout(Duration.ofSeconds(2)).GET().build(), HttpResponse.BodyHandlers.discarding())
            true
        } catch (_: Exception) {
            false
        }
    }
}
