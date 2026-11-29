package com.magictodo.core

import java.time.OffsetDateTime
import java.time.temporal.ChronoUnit

/** The few SQL calls the outbox needs: SQLiteDatabase on the phone, sqlite-jdbc in the JVM tests. */
interface SqlDb {
    fun exec(sql: String, vararg args: Any?)
    /** Every row as a list of column values (Long, String or null). */
    fun query(sql: String, vararg args: Any?): List<List<Any?>>
}

/** One write waiting to be sent. */
data class OutboxRow(
    val seq: Long,
    /** X-Todo-Op: made with the row, so every retry carries the same one. */
    val op: String,
    val kind: String,
    val method: String,
    val path: String,
    val body: String,
    /** When it was made on the device (ISO, with the phone's offset). */
    val created: String,
    val createdMs: Long,
    /** X-Todo-Source for this row: `android`, or `watch` for a capture that came over the Data Layer. */
    val source: String = "android",
)

/** A file going up with a capture (a shared photo or file), already copied into the app's own storage at `path`. */
data class OutboxFile(val path: String, val name: String, val type: String)

/** A write the server refused (4xx): dropped, and reported once. */
data class Dropped(val row: OutboxRow, val status: Int, val message: String)

data class DrainResult(val sent: Int, val dropped: List<Dropped>, val waiting: Int, val sentRows: List<OutboxRow> = emptyList()) {
    /** Rows are still queued: the server could not be reached or answered 5xx. */
    val retry get() = waiting > 0
}

/**
 * The outbox (design-v3 section 4; the web one is web2/src/data/outbox.ts): every native write is a
 * row here first, and is sent in order with its own X-Todo-Op, so a retry after a lost answer is
 * applied once. A 4xx answer is final (the row is dropped and reported); a network error or a 5xx
 * stops the run and the row stays, as do the ones behind it (order matters: a task before its
 * subtask).
 *
 * A capture with files (Share of a photo or file, MTD-nf2d90) is several rows: the capture, one
 * `attach` row per file (POST /api/tasks/ID/attachments, the bytes streamed from the copy on the
 * phone, which is deleted once the server has it or refused it), then for Claude an `assign` row,
 * so a job never starts without its files. The rows behind a capture name the id the phone gave
 * the task; if the server had to give it another one (the id was taken), they are pointed at that
 * one before they go, and if the capture is refused they are dropped with it.
 */
class Outbox(private val db: SqlDb) {
    init {
        db.exec(
            "CREATE TABLE IF NOT EXISTS outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, op TEXT NOT NULL UNIQUE, " +
                "kind TEXT NOT NULL, method TEXT NOT NULL, path TEXT NOT NULL, body TEXT NOT NULL, " +
                "created TEXT NOT NULL, created_ms INTEGER NOT NULL)",
        )
        // Rows made before sources existed are the phone's own.
        if (db.query("PRAGMA table_info(outbox)").none { it[1] == "source" }) {
            db.exec("ALTER TABLE outbox ADD COLUMN source TEXT NOT NULL DEFAULT 'android'")
        }
    }

    /** `op` is given for a row that already has an id (a watch capture): offering it again changes nothing. */
    fun enqueue(
        kind: String, method: String, path: String, body: String, nowMs: Long = System.currentTimeMillis(),
        created: String = nowIso(), op: String = ApiClient.newOpId(), source: String = "android",
    ): OutboxRow {
        db.exec("INSERT OR IGNORE INTO outbox (op, kind, method, path, body, created, created_ms, source) VALUES (?,?,?,?,?,?,?,?)", op, kind, method, path, body, created, nowMs, source)
        return pending().last { it.op == op }
    }

    /** A capture the watch made (design-v3 section 5): kept once however often the Data Layer offers it. */
    fun watchCapture(c: WatchCapture, nowMs: Long = System.currentTimeMillis()): OutboxRow =
        enqueue("capture", "POST", "/api/capture", c.serverBody(), nowMs, c.time, c.op, "watch")

    /** A capture (README "Capture"): the text exactly as typed, the id and time made here. */
    fun capture(text: String, list: String? = null, due: String? = null, assignee: String? = null, priority: String? = null, nowMs: Long = System.currentTimeMillis()): OutboxRow {
        val created = nowIso()
        val body = Json.obj(
            "text" to text.trim(), "id" to newTaskId(), "time" to created,
            "list" to list, "due" to due, "assignee" to assignee, "priority" to priority,
        )
        return enqueue("capture", "POST", "/api/capture", body, nowMs, created)
    }

    /**
     * A capture and its files (see the class comment). For Claude (`assignee`) with files the task is made
     * unassigned and handed over after the last file. Without files this is [capture]. Returns the capture row.
     */
    fun captureWithFiles(
        text: String, files: List<OutboxFile>, list: String? = null, due: String? = null, assignee: String? = null,
        priority: String? = null, nowMs: Long = System.currentTimeMillis(),
    ): OutboxRow {
        if (files.isEmpty()) return capture(text, list, due, assignee, priority, nowMs)
        val row = capture(text, list, due, null, priority, nowMs)
        val id = Json.field(row.body, "id")!!
        for (f in files) {
            enqueue("attach", "POST", "/api/tasks/$id/attachments?filename=" + java.net.URLEncoder.encode(f.name, "UTF-8").replace("+", "%20"),
                Json.obj("file" to f.path, "name" to f.name, "type" to f.type), nowMs)
        }
        if (assignee != null) enqueue("assign", "PATCH", "/api/tasks/$id", Json.obj("assignee" to assignee), nowMs)
        return row
    }

    fun pending(): List<OutboxRow> = db.query("SELECT seq, op, kind, method, path, body, created, created_ms, source FROM outbox ORDER BY seq").map {
        OutboxRow((it[0] as Number).toLong(), it[1] as String, it[2] as String, it[3] as String, it[4] as String, it[5] as String, it[6] as String, (it[7] as Number).toLong(), it[8] as String)
    }

    fun count(): Int = (db.query("SELECT COUNT(*) FROM outbox")[0][0] as Number).toInt()

    fun delete(seq: Long) = db.exec("DELETE FROM outbox WHERE seq = ?", seq)

    /** Rows waiting longer than `olderThanMs`. */
    fun stale(nowMs: Long, olderThanMs: Long): Int =
        (db.query("SELECT COUNT(*) FROM outbox WHERE created_ms <= ?", nowMs - olderThanMs)[0][0] as Number).toInt()

    /** Send what is waiting, oldest first, until one cannot be delivered. */
    fun drain(api: ApiClient): DrainResult {
        var sent = 0
        val sentRows = ArrayList<OutboxRow>()
        val dropped = ArrayList<Dropped>()
        while (true) {
            val row = pending().firstOrNull() ?: break
            val r = try {
                if (row.kind == "attach") sendFile(api, row) else api.request(row.method, row.path, row.body, row.op, row.source)
            } catch (e: Unreachable) {
                break
            }
            when {
                r.ok -> {
                    delete(row.seq); sent++; sentRows += row
                    if (row.kind == "attach") removeCopy(row)
                    if (row.kind == "capture") {
                        val asked = Json.field(row.body, "id")
                        val got = Regex("^\\s*\\{\\s*\"id\"\\s*:\\s*\"([^\"]+)\"").find(r.body)?.groupValues?.get(1)
                        if (asked != null && got != null && got != asked) retarget(row.seq, asked, got)
                    }
                }
                r.status in 400..499 -> {
                    delete(row.seq); dropped += Dropped(row, r.status, Json.errorMessage(r.body))
                    if (row.kind == "attach") removeCopy(row)
                    if (row.kind == "capture") Json.field(row.body, "id")?.let { id ->
                        for (d in following(row.seq, id)) {
                            delete(d.seq); removeCopy(d)
                            dropped += Dropped(d, r.status, "its task was not made")
                        }
                    }
                }
                else -> break   // 5xx: the server is having a bad moment; keep it and the rest
            }
        }
        return DrainResult(sent, dropped, count(), sentRows)
    }

    /** An attach row: its file streamed up. A copy that is gone (cleared storage) is refused here, like a 4xx. */
    private fun sendFile(api: ApiClient, row: OutboxRow): ApiResponse {
        val f = java.io.File(Json.field(row.body, "file").orEmpty())
        if (!f.isFile) return ApiResponse(410, Json.obj("error" to "the copy of the file is gone from the phone"), "", false)
        return api.postFile(row.path, f, Json.field(row.body, "type") ?: "application/octet-stream", row.op, row.source)
    }

    /** The phone's copy of an attach row's file, and its folder if that is now empty. */
    private fun removeCopy(row: OutboxRow) {
        if (row.kind != "attach") return
        val f = java.io.File(Json.field(row.body, "file") ?: return)
        f.delete()
        f.parentFile?.let { d -> if (d.list()?.isEmpty() == true) d.delete() }
    }

    /** The attach and assign rows queued behind capture `seq` for its task `id`. */
    private fun following(seq: Long, id: String): List<OutboxRow> = pending().filter {
        it.seq > seq && it.kind in setOf("attach", "assign") && (it.path == "/api/tasks/$id" || it.path.startsWith("/api/tasks/$id/"))
    }

    /** The server gave the capture another id: its files and handoff go to that task. */
    private fun retarget(seq: Long, old: String, new: String) {
        for (r in following(seq, old)) db.exec("UPDATE outbox SET path = ? WHERE seq = ?", "/api/tasks/$new" + r.path.removePrefix("/api/tasks/$old"), r.seq)
    }

    companion object {
        private const val ID_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
        private val random = java.security.SecureRandom()

        /** A task id in the server's shape (model.new_id: 4 of this alphabet). The server keeps it unless taken. */
        fun newTaskId(): String = String(CharArray(4) { ID_ALPHABET[random.nextInt(32)] })

        fun nowIso(): String = OffsetDateTime.now().truncatedTo(ChronoUnit.SECONDS).toString()
    }
}

/** Just enough JSON for the bodies we send and the error we read back (no org.json on the JVM). */
object Json {
    fun str(s: String): String {
        val sb = StringBuilder("\"")
        for (c in s) when {
            c == '"' -> sb.append("\\\"")
            c == '\\' -> sb.append("\\\\")
            c == '\n' -> sb.append("\\n")
            c == '\r' -> sb.append("\\r")
            c == '\t' -> sb.append("\\t")
            c < ' ' -> sb.append("\\u%04x".format(c.code))
            else -> sb.append(c)
        }
        return sb.append('"').toString()
    }

    /** An object of the non-null string values, in order. */
    fun obj(vararg kv: Pair<String, String?>): String =
        kv.filter { it.second != null }.joinToString(",", "{", "}") { "${str(it.first)}:${str(it.second!!)}" }

    /** A string field of a flat body we made (or a server answer), unescaped; null when absent. */
    fun field(body: String, key: String): String? {
        val m = Regex("\"" + Regex.escape(key) + "\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"").find(body) ?: return null
        val raw = m.groupValues[1]
        val sb = StringBuilder()
        var i = 0
        while (i < raw.length) {
            val c = raw[i]
            if (c != '\\' || i + 1 >= raw.length) { sb.append(c); i++; continue }
            when (val e = raw[i + 1]) {
                'n' -> sb.append('\n'); 'r' -> sb.append('\r'); 't' -> sb.append('\t')
                'u' -> if (i + 5 < raw.length) { sb.append(raw.substring(i + 2, i + 6).toInt(16).toChar()); i += 4 }
                else -> sb.append(e)
            }
            i += 2
        }
        return sb.toString()
    }

    fun errorMessage(body: String): String =
        Regex("\"error\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"").find(body)?.groupValues?.get(1)?.replace("\\\"", "\"") ?: body.take(120)
}
