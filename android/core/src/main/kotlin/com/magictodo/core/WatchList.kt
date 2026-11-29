package com.magictodo.core

import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * The list on the wrist (design-v3 section 5). The phone turns its cached /api/glance into a small payload
 * (`WatchGlance.compact`) and puts it on the Data Layer as `/glance`; the watch draws `WatchListModel` from it.
 * The watch never polls and never talks to the server.
 */
object WatchGlance {
    const val PATH = "/glance"
    const val MAX_DUE = 15
    /** The This week section (the glance's `week`: the saved view's rows not already due). */
    const val MAX_WEEK = 8
    const val MAX_NEEDS = 5
    const val MAX_FINISHED = 5
    const val TITLE_MAX = 80
    const val QUESTION_MAX = 300
    const val MAX_CHATS = 4
    const val MAX_TURNS = 6
    const val TURN_MAX = 700

    private fun clip(t: Any?, max: Int): String {
        val s = ((t as? String) ?: "").replace(Regex("\\s+"), " ").trim()
        return if (s.length > max) s.take(max - 1).trimEnd() + "…" else s
    }

    /**
     * `{fetched, due_n, running, finished_n, needs:[{id,t,q}], due:[{id,t,d,late,rep}], fin:[{id,t,l}], chats, week:{n,rows:[due rows]}}`.
     * `fetched` is when the phone last heard from the server (ms), so the watch can say how old the list is.
     */
    fun compact(glanceJson: String, fetchedMs: Long): String? {
        val g = runCatching { JsonRead.parse(glanceJson) as Map<*, *> }.getOrNull() ?: return null
        fun list(k: String) = (g[k] as? List<*>).orEmpty().filterIsInstance<Map<*, *>>().filter { it["id"] is String }
        val needs = list("needs_you")
        val due = list("due")
        val fin = list("finished_unread")
        val chats = list("chats").take(MAX_CHATS)
        val sb = StringBuilder("{")
        sb.append("\"fetched\":$fetchedMs,\"due_n\":${due.size},\"running\":${((g["running"] as? Double) ?: 0.0).toInt()},\"finished_n\":${fin.size},")
        sb.append("\"needs\":[").append(needs.take(MAX_NEEDS).joinToString(",") {
            "{\"id\":${Json.str(it["id"] as String)},\"t\":${Json.str(clip(it["title"], TITLE_MAX))},\"q\":${Json.str(clip(it["question"], QUESTION_MAX))}}"
        }).append("],")
        fun dueRow(it: Map<*, *>): String {
            val d = it["due"] as? String
            return "{\"id\":${Json.str(it["id"] as String)},\"t\":${Json.str(clip(it["title"], TITLE_MAX))},\"d\":${if (d != null) Json.str(d) else "null"}," +
                "\"late\":${((it["late_days"] as? Double) ?: 0.0).toInt()},\"rep\":${it["repeat"] != null}}"
        }
        sb.append("\"due\":[").append(due.take(MAX_DUE).joinToString(",") { dueRow(it) }).append("],")
        (g["week"] as? Map<*, *>)?.let { w ->
            val rows = (w["rows"] as? List<*>).orEmpty().filterIsInstance<Map<*, *>>().filter { it["id"] is String }.take(MAX_WEEK)
            sb.append("\"week\":{\"n\":${Json.str(clip(w["name"], TITLE_MAX))},\"rows\":[").append(rows.joinToString(",") { dueRow(it) }).append("]},")
        }
        sb.append("\"fin\":[").append(fin.take(MAX_FINISHED).joinToString(",") {
            "{\"id\":${Json.str(it["id"] as String)},\"t\":${Json.str(clip(it["title"], TITLE_MAX))},\"l\":${Json.str(clip(it["first_line"], QUESTION_MAX))}}"
        }).append("],")
        sb.append("\"chats\":[").append(chats.joinToString(",") { c ->
            val turns = (c["turns"] as? List<*>).orEmpty().filterIsInstance<Map<*, *>>().takeLast(MAX_TURNS)
            "{\"id\":${Json.str(c["id"] as String)},\"t\":${Json.str(clip(c["title"], TITLE_MAX))},\"run\":${c["running"] == true},\"turns\":[" +
                turns.joinToString(",") { t ->
                    val txt = ((t["t"] as? String) ?: "").replace("\r", "").trim().let { if (it.length > TURN_MAX) it.take(TURN_MAX - 1).trimEnd() + "…" else it }
                    "{\"w\":${Json.str(if (t["w"] == "d") "d" else "c")},\"t\":${Json.str(txt)}}"
                } + "]}"
        }).append("]}")
        return sb.toString()
    }
}

enum class WatchRowKind { NEEDS, DUE, FOOTER }

data class WatchRow(
    val kind: WatchRowKind,
    val id: String = "",
    val title: String,
    /** NEEDS: Claude's question. */
    val detail: String = "",
    val lateDays: Int = 0,
    val due: String? = null,
    val repeats: Boolean = false,
    /** DUE: just ticked, the Undo chip is on offer. */
    val undo: Boolean = false,
    /** DUE rows of a later section ("This week"): not due yet, not counted, shown under this header. */
    val section: String? = null,
) {
    val latePill: String? get() = if (kind == WatchRowKind.DUE && lateDays > 0) "${lateDays}d" else null
    /** A later row's day: "Fri". An overdue one (upkeep left out of DUE) shows its late pill instead (todo f4k8). */
    val dayPill: String? get() = if (section == null || lateDays > 0) null else due?.let {
        runCatching { java.time.LocalDate.parse(it.take(10)).dayOfWeek.getDisplayName(java.time.format.TextStyle.SHORT, java.util.Locale.US) }.getOrNull()
    }
}

data class WatchFinished(val id: String, val title: String, val firstLine: String)

data class WatchListModel(
    val rows: List<WatchRow>,
    val dueCount: Int,
    val needsCount: Int,
    val running: Int,
    val finished: List<WatchFinished>,
    val finishedCount: Int,
    /** "updated 14:05" when the list is older than 30 minutes; null when fresh (or nothing yet: `empty`). */
    val age: String?,
    val noData: Boolean,
) {
    /** The last line: "✦ 1 running · 3 finished"; null when both are zero. */
    val footerText: String? get() = when {
        running > 0 && finishedCount > 0 -> "✦ $running running · $finishedCount finished"
        running > 0 -> "✦ $running running"
        finishedCount > 0 -> "✦ $finishedCount finished"
        else -> null
    }
    /** The tile's bottom line: "3 due · ✦ 1" (✦ = jobs waiting on Alex). */
    val tileLine: String get() = when {
        noData -> "To-do"
        needsCount > 0 -> "$dueCount due · ✦ $needsCount"
        else -> "$dueCount due"
    }
    /** The complication's number: what is due. */
    val complicationNumber: Int get() = dueCount

    companion object {
        val STALE_AFTER_MS = 30 * 60_000L

        /** `hiddenIds`: rows already ticked (in their 4 s, or sent and not yet gone from a newer glance). `undoIds`: ticked, Undo on offer. */
        fun build(
            json: String?, nowMs: Long, hiddenIds: Set<String> = emptySet(), undoIds: Set<String> = emptySet(),
            zone: ZoneId = ZoneId.systemDefault(),
        ): WatchListModel {
            val g = json?.let { runCatching { JsonRead.parse(it) as Map<*, *> }.getOrNull() }
                ?: return WatchListModel(emptyList(), 0, 0, 0, emptyList(), 0, null, true)
            fun list(k: String) = (g[k] as? List<*>).orEmpty().filterIsInstance<Map<*, *>>()
            fun int(k: String) = ((g[k] as? Double) ?: 0.0).toInt()
            val rows = ArrayList<WatchRow>()
            val needs = list("needs")
            for (n in needs) rows += WatchRow(WatchRowKind.NEEDS, n["id"] as String, n["t"] as? String ?: "", n["q"] as? String ?: "")
            var due = 0
            for (d in list("due")) {
                val id = d["id"] as String
                val undo = id in undoIds
                if (id in hiddenIds && !undo) continue
                if (!undo) due++
                rows += WatchRow(WatchRowKind.DUE, id, d["t"] as? String ?: "", lateDays = (d["late"] as? Double)?.toInt() ?: 0, due = d["d"] as? String, repeats = d["rep"] == true, undo = undo)
            }
            (g["week"] as? Map<*, *>)?.let { w ->
                val name = w["n"] as? String ?: "This week"
                for (d in (w["rows"] as? List<*>).orEmpty().filterIsInstance<Map<*, *>>()) {
                    val id = d["id"] as? String ?: continue
                    val undo = id in undoIds
                    if (id in hiddenIds && !undo) continue
                    rows += WatchRow(WatchRowKind.DUE, id, d["t"] as? String ?: "", lateDays = (d["late"] as? Double)?.toInt() ?: 0, due = d["d"] as? String, repeats = d["rep"] == true, undo = undo, section = name)
                }
            }
            // The server counted more than it sent (15 shown): the rest are still due.
            val hiddenAmongShown = list("due").count { (it["id"] as String) in hiddenIds }
            val total = (int("due_n") - hiddenAmongShown).coerceAtLeast(due)
            val fetched = (g["fetched"] as? Double)?.toLong() ?: 0L
            val fin = list("fin").map { WatchFinished(it["id"] as String, it["t"] as? String ?: "", it["l"] as? String ?: "") }
            val model = WatchListModel(
                rows, total, needs.size, int("running"), fin, maxOf(int("finished_n"), fin.size),
                if (fetched > 0 && nowMs - fetched > STALE_AFTER_MS) "updated " + DateTimeFormatter.ofPattern("HH:mm").format(Instant.ofEpochMilli(fetched).atZone(zone)) else null,
                false,
            )
            return model.copy(rows = rows + listOfNotNull(model.footerText?.let { WatchRow(WatchRowKind.FOOTER, title = it) }))
        }
    }
}

/** One message of a chat: `alex` or Claude. */
data class WatchTurn(val alex: Boolean, val text: String)

/** A chat from the glance's `chats` (newest first); `running`: Claude is answering now. */
data class WatchChat(val id: String, val title: String, val running: Boolean, val turns: List<WatchTurn>) {
    /** First words of the last message, for the chats list. */
    val preview: String get() = turns.lastOrNull()?.text.orEmpty().replace(Regex("\\s+"), " ").trim().let { if (it.length > 60) it.take(59).trimEnd() + "…" else it }
}

/** A reply sent from the watch and not yet in a glance; `baseline` = Alex turns with those words when it was sent. */
data class PendingReply(val chatId: String, val text: String, val baseline: Int, val sentMs: Long)

object WatchChats {
    const val PENDING_MAX_MS = 2 * 60_000L

    fun parse(glanceJson: String?): List<WatchChat> {
        val g = glanceJson?.let { runCatching { JsonRead.parse(it) as Map<*, *> }.getOrNull() } ?: return emptyList()
        return (g["chats"] as? List<*>).orEmpty().filterIsInstance<Map<*, *>>().filter { it["id"] is String }.map { c ->
            WatchChat(
                c["id"] as String, c["t"] as? String ?: "", c["run"] == true,
                (c["turns"] as? List<*>).orEmpty().filterIsInstance<Map<*, *>>().map { WatchTurn(it["w"] == "d", it["t"] as? String ?: "") },
            )
        }
    }

    fun pendingFor(chat: WatchChat, text: String, nowMs: Long) = PendingReply(chat.id, text.trim(), chat.turns.count { it.alex && it.text.trim() == text.trim() }, nowMs)

    /** Still waiting for the glance to show it (and not older than two minutes). */
    fun isPending(chat: WatchChat?, p: PendingReply?, nowMs: Long): Boolean =
        p != null && nowMs - p.sentMs < PENDING_MAX_MS &&
            (chat == null || chat.turns.count { it.alex && it.text.trim() == p.text } <= p.baseline)

    /** The chat as drawn: the sent reply is Alex's last bubble until the glance has it. */
    fun withPending(chat: WatchChat, p: PendingReply?, nowMs: Long): WatchChat =
        if (p != null && p.chatId == chat.id && isPending(chat, p, nowMs)) chat.copy(turns = chat.turns + WatchTurn(true, p.text), running = true) else chat

    /** Claude's last message when it is the newest and Claude is done; null otherwise. */
    fun lastClaude(chat: WatchChat): String? = chat.turns.lastOrNull()?.takeIf { !it.alex && it.text.isNotBlank() }?.text
}

/** What the watch sends the phone: `/ops/<op>` on the Data Layer, an outbox row (source `watch`) on the phone. */
data class WatchOp(val op: String, val kind: String, val id: String, val text: String = "", val expectDue: String? = null, val time: String = Outbox.nowIso()) {
    val method get() = "POST"
    val path: String get() = when (kind) {
        "done" -> "/api/tasks/$id/done"
        "snooze" -> "/api/tasks/$id/snooze"
        "undo" -> "/api/tasks/$id/undo"
        "reply" -> "/api/tasks/$id/reply"
        "seen" -> "/api/tasks/$id/seen"
        "chat" -> "/api/chats"
        else -> error("unknown watch op $kind")
    }
    val body: String get() = when (kind) {
        "done" -> if (expectDue != null) Json.obj("expect_due" to expectDue) else "{}"
        "snooze" -> Json.obj("until" to "tomorrow")
        "reply", "chat" -> Json.obj("text" to text.trim())
        else -> "{}"
    }

    companion object {
        const val PATH_PREFIX = "/ops/"
        val KINDS = setOf("done", "snooze", "undo", "reply", "seen", "chat")
        fun dataPath(op: String) = PATH_PREFIX + op
        fun opOf(path: String?): String? = path?.takeIf { it.startsWith(PATH_PREFIX) }?.removePrefix(PATH_PREFIX)?.takeIf { it.isNotEmpty() }
        fun make(kind: String, id: String, text: String = "", expectDue: String? = null) = WatchOp(ApiClient.newOpId(), kind, id, text, expectDue)
    }
}

/**
 * The watch's tick-then-undo (design-v3 5): a tick is held for `UNDO_MS`; Undo within it sends nothing; when it runs
 * out (or the screen goes away) the `done` is sent. Persisted as lines `id sentAtMs deadlineMs op expectDue` so a
 * tick is never lost, and the row stays hidden until a glance newer than the tick says whether the server agreed.
 */
class WatchOpQueue(held: Collection<Held> = emptyList(), sent: Map<String, Long> = emptyMap()) {
    data class Held(val id: String, val atMs: Long, val deadlineMs: Long, val op: String, val expectDue: String?)

    private val held = LinkedHashMap<String, Held>().apply { held.forEach { put(it.id, it) } }
    /** id -> when its `done` was sent (the row stays hidden until a glance fetched after this). */
    private val sent = LinkedHashMap(sent)

    fun tick(id: String, nowMs: Long, expectDue: String?, op: String = ApiClient.newOpId()) { held[id] = Held(id, nowMs, nowMs + UNDO_MS, op, expectDue) }

    /** True: the tick was still held, so nothing was sent (and nothing will be). */
    fun undo(id: String, nowMs: Long): Boolean {
        val h = held[id] ?: return false
        if (nowMs >= h.deadlineMs) return false
        held.remove(id)
        return true
    }

    /** The `done` ops whose 4 seconds have run out (all of them with `all`), in tick order; they are then "sent". */
    fun due(nowMs: Long, all: Boolean = false): List<WatchOp> {
        val out = held.values.filter { all || nowMs >= it.deadlineMs }
        for (h in out) { held.remove(h.id); sent[h.id] = nowMs }
        return out.map { WatchOp(it.op, "done", it.id, expectDue = it.expectDue) }
    }

    fun undoOn(nowMs: Long): Set<String> = held.values.filter { nowMs < it.deadlineMs }.map { it.id }.toSet()

    /** Rows to hide: held (any), or sent and not yet contradicted by a glance fetched after the send. */
    fun hidden(fetchedMs: Long): Set<String> = held.keys + sent.filter { it.value >= fetchedMs }.keys

    fun nextDeadline(): Long? = held.values.minOfOrNull { it.deadlineMs }

    fun forget(fetchedMs: Long) { sent.values.removeAll { it < fetchedMs } }

    fun encode(): String = held.values.joinToString("\n") { "H\t${it.id}\t${it.atMs}\t${it.deadlineMs}\t${it.op}\t${it.expectDue.orEmpty()}" } +
        (if (held.isNotEmpty() && sent.isNotEmpty()) "\n" else "") + sent.entries.joinToString("\n") { "S\t${it.key}\t${it.value}" }

    companion object {
        const val UNDO_MS = 4_000L
        fun decode(s: String?): WatchOpQueue {
            val h = ArrayList<Held>(); val sent = LinkedHashMap<String, Long>()
            for (l in s.orEmpty().lines()) {
                val p = l.split('\t')
                runCatching {
                    when (p[0]) {
                        "H" -> h += Held(p[1], p[2].toLong(), p[3].toLong(), p[4], p.getOrNull(5)?.takeIf { it.isNotEmpty() })
                        "S" -> sent[p[1]] = p[2].toLong()
                    }
                }
            }
            return WatchOpQueue(h, sent)
        }
    }
}
