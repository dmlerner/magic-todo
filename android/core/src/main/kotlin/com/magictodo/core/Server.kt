package com.magictodo.core

import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/** Where the server is and how to prove who we are. The token is the one in ~/.config/magic-todo/token. */
data class ServerConfig(
    val tailnetUrl: String = TAILNET_URL,
    val lanUrl: String = LAN_URL,
    val token: String = "",
) {
    /** Tried in this order: the tailnet HTTPS address (works anywhere, a secure context for the service
     *  worker), then the LAN one. */
    val baseUrls: List<String> get() = listOf(tailnetUrl, lanUrl).filter { it.isNotBlank() }.map { it.trimEnd('/') }.distinct()

    companion object {
        const val TAILNET_URL = "https://desktop.example.ts.net:8445"
        const val LAN_URL = "http://192.168.1.40:8377"
        const val COOKIE = "magictodo"

        /** Hosts a configure intent may point the app at: it carries the token, so it must not be able
         *  to send it anywhere else. `localhost` and `10.0.2.2` are for the emulator and tests. */
        val ALLOWED_HOSTS = setOf("desktop.example.ts.net", "192.168.1.40", "100.64.0.10", "localhost", "127.0.0.1", "10.0.2.2")

        fun isAllowed(url: String): Boolean = try {
            val u = URL(url)
            u.host in ALLOWED_HOSTS && (u.protocol == "https" || u.protocol == "http")
        } catch (e: IOException) { false }
    }
}

data class ApiResponse(val status: Int, val body: String, val baseUrl: String, val replayed: Boolean, val etag: String? = null) {
    val ok get() = status in 200..299
}

class Unreachable(message: String) : IOException(message)

/**
 * The JSON API (README "Server"). Every request carries the token as a Bearer header and
 * `X-Todo-Source: android`; a write may carry an `X-Todo-Op` id so a retry is applied once.
 * A base URL that cannot be reached (connect or timeout) hands the request to the next; an HTTP error
 * status is an answer and is returned as it is.
 */
class ApiClient(
    private val config: ServerConfig,
    private val source: String = "android",
    private val connectTimeoutMs: Int = 3000,
    private val readTimeoutMs: Int = 15000,
) {
    fun get(path: String, headers: Map<String, String> = emptyMap()): ApiResponse = request("GET", path, headers = headers)

    fun post(path: String, json: String = "{}", op: String? = null): ApiResponse = request("POST", path, json, op)

    fun request(method: String, path: String, json: String? = null, op: String? = null, source: String = this.source, headers: Map<String, String> = emptyMap()): ApiResponse {
        var last: IOException? = null
        for (base in config.baseUrls) {
            try {
                return once(base, method, path, json, op, source, headers)
            } catch (e: IOException) {
                last = e
            }
        }
        throw Unreachable("no server answered (${config.baseUrls.joinToString()}): ${last?.message}")
    }

    /** A binary body (the watch's voice recording): the same base-URL fallback, a longer read timeout (the server transcribes first). */
    fun postBytes(path: String, bytes: ByteArray, contentType: String, op: String, source: String = this.source): ApiResponse {
        var last: IOException? = null
        for (base in config.baseUrls) {
            try {
                return once(base, "POST", path, null, op, source, emptyMap(), bytes, contentType)
            } catch (e: IOException) { last = e }
        }
        throw Unreachable("no server answered (${config.baseUrls.joinToString()}): ${last?.message}")
    }

    /** A file streamed from disk (a shared photo or file going up as an attachment): never read whole into memory. */
    fun postFile(path: String, file: java.io.File, contentType: String, op: String, source: String = this.source): ApiResponse {
        var last: IOException? = null
        for (base in config.baseUrls) {
            try {
                return once(base, "POST", path, null, op, source, emptyMap(), null, contentType, file)
            } catch (e: IOException) { last = e }
        }
        throw Unreachable("no server answered (${config.baseUrls.joinToString()}): ${last?.message}")
    }

    private fun once(base: String, method: String, path: String, json: String?, op: String?, source: String, headers: Map<String, String>, bytes: ByteArray? = null, contentType: String? = null, file: java.io.File? = null): ApiResponse {
        val c = URL(base + path).openConnection() as HttpURLConnection
        try {
            // The JVM's HttpURLConnection refuses PATCH; the server takes it as a POST with an override header.
            c.requestMethod = if (method == "PATCH") "POST" else method
            if (method == "PATCH") c.setRequestProperty("X-HTTP-Method-Override", "PATCH")
            c.connectTimeout = connectTimeoutMs
            c.readTimeout = if (file != null) maxOf(readTimeoutMs, 120_000) else readTimeoutMs
            c.setRequestProperty("Authorization", "Bearer ${config.token}")
            c.setRequestProperty("X-Todo-Source", source)
            c.setRequestProperty("Accept", "application/json")
            if (op != null) c.setRequestProperty("X-Todo-Op", op)
            headers.forEach { (k, v) -> c.setRequestProperty(k, v) }
            if (file != null) {
                c.doOutput = true
                c.setFixedLengthStreamingMode(file.length())
                c.setRequestProperty("Content-Type", contentType ?: "application/octet-stream")
                c.outputStream.use { out -> file.inputStream().use { it.copyTo(out, 64 * 1024) } }
            } else if (bytes != null) {
                c.doOutput = true
                c.setFixedLengthStreamingMode(bytes.size)
                c.setRequestProperty("Content-Type", contentType ?: "application/octet-stream")
                c.outputStream.use { it.write(bytes) }
            } else if (json != null) {
                c.doOutput = true
                c.setRequestProperty("Content-Type", "application/json")
                c.outputStream.use { it.write(json.toByteArray()) }
            }
            val status = c.responseCode
            val stream = if (status >= 400) c.errorStream else c.inputStream
            val body = stream?.use { it.readBytes().toString(Charsets.UTF_8) } ?: ""
            return ApiResponse(status, body, base, c.getHeaderField("X-Todo-Replayed") == "1", c.getHeaderField("ETag"))
        } finally {
            c.disconnect()
        }
    }

    companion object {
        private const val ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        private val random = java.security.SecureRandom()

        /** One id per write, 8-64 of A-Z a-z 0-9 _ - (the server's OP_RE). */
        fun newOpId(): String = String(CharArray(20) { ALPHABET[random.nextInt(ALPHABET.length)] })
    }
}

/** Which base URL the WebView should open: the first that answers /api/summary with the token. */
object ServerPicker {
    fun pick(config: ServerConfig, lastUsed: String?, timeoutMs: Int = 2500): String {
        val bases = config.baseUrls
        for (base in bases) {
            if (answers(base, config.token, timeoutMs)) return base
        }
        // Nobody answers (offline): the one that worked last, so the service worker's cache for that
        // origin opens the app on the saved list.
        return lastUsed?.trimEnd('/')?.takeIf { it in bases } ?: bases.first()
    }

    private fun answers(base: String, token: String, timeoutMs: Int): Boolean = try {
        val c = URL("$base/api/summary").openConnection() as HttpURLConnection
        c.connectTimeout = timeoutMs
        c.readTimeout = timeoutMs
        c.setRequestProperty("Authorization", "Bearer $token")
        try { c.responseCode in 1..599 } finally { c.disconnect() }
    } catch (e: IOException) { false }
}

/** Routes of the web app (a hash router): what a deep link or an intent extra may ask for. */
object Routes {
    private val SAFE = Regex("[A-Za-z0-9/_?=&.%:+~-]*")
    /** Left readable by the web app's encodeURIComponent (and so maybe in a pasted permalink) but not route
     *  characters here: percent-encoded rather than refused. `'` would close the JS string applyHash writes. */
    private val ENCODE = mapOf('!' to "%21", '\'' to "%27", '(' to "%28", ')' to "%29", '*' to "%2A")

    /** `magictodo://open#/today/t/ab12` -> `#/today/t/ab12`. An extra may be `/today/t/ab12` or `#/...`.
     *  A permalink `#/i/<kind>/<id>` (docs/design-panes.md 5) is a route like any other.
     *  Null for anything else (nothing but route characters may reach the page). */
    fun hash(deepLink: String?, extra: String?): String? {
        val raw = extra?.takeIf { it.isNotBlank() }
            ?: deepLink?.substringAfter('#', "")?.takeIf { it.isNotBlank() }
            ?: return null
        val route = raw.removePrefix("#").map { ENCODE[it] ?: it.toString() }.joinToString("")
        if (!route.startsWith("/") || !SAFE.matches(route)) return null
        return "#$route"
    }

    /** A permalink's route (`/i/task/ab12`, `#/i/...`, maybe `?full=1`) -> the deep link a home-screen shortcut opens,
     *  `magictodo://open#/i/task/ab12`. Null for anything that is not a permalink. */
    fun pinLink(path: String?): String? {
        val h = hash(null, path) ?: return null
        val kindId = h.removePrefix("#/i/").substringBefore('?').split('/', limit = 2)
        if (!h.startsWith("#/i/") || kindId.size < 2 || kindId[0].isEmpty() || kindId[1].isEmpty()) return null
        return "magictodo://open$h"
    }
}
