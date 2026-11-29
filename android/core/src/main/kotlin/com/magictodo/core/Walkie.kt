package com.magictodo.core

/**
 * The watch's walkie-talkie (docs/watch-chat.md): a recording goes watch -> phone over a Data Layer channel at
 * `/voice/<chatId>/<opId>`, the phone uploads it to `POST /api/chats/<chatId>/voice`. Pure helpers, tested on the desktop.
 */
data class VoicePath(val chatId: String, val op: String)

object Walkie {
    const val PREFIX = "/voice/"
    const val RESULT_PATH = "/voice-result"
    const val ID_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
    const val MIN_MS = 600L
    const val MAX_MS = 120_000L
    private val random = java.security.SecureRandom()
    private val ID_RE = Regex("[0-9abcdefghjkmnpqrstvwxyz]{4}")
    private val OP_RE = Regex("[A-Za-z0-9_-]{8,64}")

    /** A fresh chat id the watch picks itself, so it can open the thread before the server has it. */
    fun newChatId(): String = String(CharArray(4) { ID_ALPHABET[random.nextInt(ID_ALPHABET.length)] })

    fun newOpId(): String = ApiClient.newOpId()

    fun path(chatId: String, op: String) = "$PREFIX$chatId/$op"

    /** `/voice/<chatId>/<opId>` -> its parts; null for anything else. `chatId` is a 4-char id or `new`. */
    fun parse(path: String?): VoicePath? {
        val rest = path?.takeIf { it.startsWith(PREFIX) }?.removePrefix(PREFIX) ?: return null
        val parts = rest.split('/')
        if (parts.size != 2) return null
        val (id, op) = parts
        if (id != "new" && !ID_RE.matches(id)) return null
        if (!OP_RE.matches(op)) return null
        return VoicePath(id, op)
    }

    fun uploadPath(chatId: String) = "/api/chats/$chatId/voice?filename=voice.ogg"

    /** A recording shorter than this is a slip of the finger: cancelled, not sent. */
    fun tooShort(heldMs: Long) = heldMs < MIN_MS

    /** The `/voice-result` message body: chat id, a tab, the error text. */
    fun resultBody(chatId: String, error: String) = "$chatId\t$error"
    fun parseResult(body: String): Pair<String, String> = body.substringBefore('\t') to body.substringAfter('\t', "")

    /** The server's `{error}` text out of a 400 body (the raw body when it is not JSON). */
    fun errorText(body: String): String =
        runCatching { (JsonRead.parse(body) as Map<*, *>)["error"] as? String }.getOrNull()?.takeIf { it.isNotBlank() } ?: body.take(120)
}
