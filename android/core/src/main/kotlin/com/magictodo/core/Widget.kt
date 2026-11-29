package com.magictodo.core

import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/** A small JSON reader (no org.json on the JVM): objects become Map, arrays List, numbers Double, null null. */
object JsonRead {
    fun parse(s: String): Any? = Reader(s).run { val v = value(); ws(); if (i != s.length) error("trailing text"); v }

    private class Reader(val s: String) {
        var i = 0
        fun ws() { while (i < s.length && s[i].isWhitespace()) i++ }
        fun value(): Any? {
            ws()
            return when (val c = s[i]) {
                '{' -> { i++; val m = LinkedHashMap<String, Any?>(); ws()
                    if (s[i] == '}') { i++; return m }
                    while (true) { ws(); val k = string(); ws(); expect(':'); m[k] = value(); ws()
                        if (s[i] == ',') i++ else { expect('}'); return m } }
                    @Suppress("UNREACHABLE_CODE") m }
                '[' -> { i++; val l = ArrayList<Any?>(); ws()
                    if (s[i] == ']') { i++; return l }
                    while (true) { l += value(); ws(); if (s[i] == ',') i++ else { expect(']'); return l } }
                    @Suppress("UNREACHABLE_CODE") l }
                '"' -> string()
                't' -> { i += 4; true }
                'f' -> { i += 5; false }
                'n' -> { i += 4; null }
                else -> { val st = i; while (i < s.length && (s[i].isDigit() || s[i] in "+-.eE")) i++
                    if (st == i) error("unexpected '$c' at $i"); s.substring(st, i).toDouble() }
            }
        }
        fun expect(c: Char) { if (s[i] != c) error("expected '$c' at $i"); i++ }
        fun string(): String {
            expect('"'); val sb = StringBuilder()
            while (s[i] != '"') {
                val c = s[i++]
                if (c != '\\') { sb.append(c); continue }
                when (val e = s[i++]) {
                    'n' -> sb.append('\n'); 't' -> sb.append('\t'); 'r' -> sb.append('\r'); 'b' -> sb.append('\b'); 'f' -> sb.append('\u000c')
                    'u' -> { sb.append(s.substring(i, i + 4).toInt(16).toChar()); i += 4 }
                    else -> sb.append(e)
                }
            }
            i++; return sb.toString()
        }
    }
}

/** One row of the Today widget. */
data class WidgetRow(
    val id: String,
    val title: String,
    /** `needs` (a Claude job handed back: amber star, opens the job) or `due` (overdue or due today). */
    val kind: String,
    val lateDays: Int = 0,
    /** The due date the phone saw, sent as `expect_due` for a repeating task (a stale tick is refused, not applied twice). */
    val due: String? = null,
    val repeats: Boolean = false,
    /** The row says Undo (it was just ticked). */
    val undo: Boolean = false,
    /** Already completed (a view such as "is:done done:<7d"): drawn ticked, not tickable. */
    val done: Boolean = false,
    /** A saved view's row due after today: "Sat" within the week, else "Dec 3" (drawn where the late pill goes). */
    val later: String? = null,
) {
    val isNeeds get() = kind == "needs"
    /** "2d" for the late pill; null when not late. */
    val latePill: String? get() = if (!isNeeds && lateDays > 0) "${lateDays}d" else null
}

data class WidgetModel(
    val rows: List<WidgetRow>,
    /** Tasks due for Alex (overdue and today), not counting the ones ticked here. */
    val dueCount: Int,
    val needsCount: Int,
    /** "updated 14:05" or "Can't reach the list": null when the data is fresh enough. */
    val footer: String?,
    val empty: Boolean,
    /** The saved view this widget shows; null (or Today) for the plain Today list. */
    val view: ViewRef? = null,
) {
    val isView get() = view != null && !view.isToday
    /** The capture widget's count: "3 · ✦2", "3" or "✦2"; "0" when nothing is due. */
    val countText: String get() = when {
        dueCount > 0 && needsCount > 0 -> "$dueCount · ✦$needsCount"
        needsCount > 0 -> "✦$needsCount"
        else -> "$dueCount"
    }
    val headerText: String get() = when {
        isView -> "${view!!.name} $dueCount"
        needsCount > 0 -> "Today $dueCount · ✦ $needsCount"
        else -> "Today $dueCount"
    }

    companion object {
        const val MAX_ROWS = 40
        const val TITLE_MAX = 120
        val STALE_AFTER_MS = 30 * 60_000L
        val UNREACHABLE_AFTER_MS = 2 * 3_600_000L

        /**
         * The widget as it is drawn. `needs_you` first, then `due` as the server ordered it (overdue first). A row
         * ticked on the phone is hidden once its 5 seconds are over, until a glance newer than the tick says whether
         * the server agreed (or while its `done` is still in the outbox); during the 5 seconds it is shown with Undo.
         */
        /** "Sat" for a date 1-6 days after `today`, "Dec 3" further out; null for today, the past, or no date. */
        fun laterLabel(due: String?, today: String?): String? {
            val d = due?.let { runCatching { java.time.LocalDate.parse(it.take(10)) }.getOrNull() } ?: return null
            val t = today?.let { runCatching { java.time.LocalDate.parse(it.take(10)) }.getOrNull() } ?: return null
            val days = java.time.temporal.ChronoUnit.DAYS.between(t, d)
            return when {
                days <= 0 -> null
                days <= 6 -> d.dayOfWeek.getDisplayName(java.time.format.TextStyle.SHORT, java.util.Locale.US)
                else -> d.format(java.time.format.DateTimeFormatter.ofPattern("MMM d", java.util.Locale.US))
            }
        }

        fun build(
            glanceJson: String?, fetchedMs: Long, lastFailed: Boolean, nowMs: Long, ticks: TickBook,
            pendingDone: Set<String> = emptySet(), zone: ZoneId = ZoneId.systemDefault(), view: ViewRef? = null,
        ): WidgetModel {
            val g = glanceJson?.let { runCatching { JsonRead.parse(it) as Map<*, *> }.getOrNull() }
            val rows = ArrayList<WidgetRow>()
            var due = 0; var needs = 0
            val isView = view != null && !view.isToday
            // A saved view shows its own rows only; the jobs waiting on Alex stay on the Today list.
            for (n in (if (isView) null else g?.get("needs_you") as? List<*>).orEmpty().filterIsInstance<Map<*, *>>()) {
                needs++
                rows += WidgetRow(n["id"] as String, clip(n["title"] as? String), "needs")
            }
            for (d in (g?.get("due") as? List<*>).orEmpty().filterIsInstance<Map<*, *>>()) {
                val id = d["id"] as String
                val t = ticks.entry(id)
                val hidden = t != null && !t.activeAt(nowMs) && (t.atMs > fetchedMs || id in pendingDone)
                if (hidden) continue
                val showUndo = t != null && t.activeAt(nowMs)
                val done = d["done"] == true
                if (!showUndo && !done) due++
                rows += WidgetRow(
                    id, clip(d["title"] as? String), "due", (d["late_days"] as? Double)?.toInt() ?: 0, d["due"] as? String,
                    d["repeat"] != null, undo = showUndo, done = done, later = if (isView) laterLabel(d["due"] as? String, g?.get("today") as? String) else null,
                )
            }
            // A ticked row the server has already completed is no longer in the glance: keep it for its 5 s, with Undo.
            val seen = rows.map { it.id }.toSet()
            for (t in ticks.all().filter { it.activeAt(nowMs) && it.id !in seen }.sortedBy { it.pos }) {
                rows.add((needs + t.pos).coerceAtMost(rows.size), WidgetRow(t.id, t.title, "due", undo = true))
            }
            val age = nowMs - fetchedMs
            val footer = when {
                g == null || fetchedMs <= 0 -> if (lastFailed) "Can't reach the list" else null
                lastFailed && age > UNREACHABLE_AFTER_MS -> "Can't reach the list"
                age > STALE_AFTER_MS -> "updated " + DateTimeFormatter.ofPattern("HH:mm").format(Instant.ofEpochMilli(fetchedMs).atZone(zone))
                else -> null
            }
            return WidgetModel(rows.take(MAX_ROWS), due, needs, footer, rows.isEmpty(), view)
        }

        private fun clip(t: String?): String {
            val s = (t ?: "").replace(Regex("\\s+"), " ").trim()
            return if (s.length > TITLE_MAX) s.take(TITLE_MAX - 1).trimEnd() + "…" else s
        }
    }
}

/** A task ticked on the phone: Undo is on offer until `untilMs`. */
data class Tick(val id: String, val atMs: Long, val untilMs: Long, val opSeq: Long, val title: String = "", val pos: Int = 0) {
    fun activeAt(nowMs: Long) = nowMs < untilMs
}

/** What Undo does: take back the queued `done` (nothing was sent), send an undo, or nothing (too late). */
enum class UndoPlan { CANCEL_QUEUED, SEND_UNDO, TOO_LATE }

/**
 * The tick-then-undo state machine: a tick makes an entry for 5 s; Undo within them either removes the still
 * queued `done` or sends `undo`; after them the entry only remembers that the row is hidden until a newer glance.
 * Persisted as tab-separated lines `id atMs untilMs opSeq pos title` (`encode` / `decode`).
 */
class TickBook(entries: Collection<Tick> = emptyList()) {
    private val map = LinkedHashMap<String, Tick>().apply { entries.forEach { put(it.id, it) } }

    fun entry(id: String): Tick? = map[id]
    fun all(): List<Tick> = map.values.toList()

    fun tick(id: String, nowMs: Long, opSeq: Long, title: String = "", pos: Int = 0): Tick = Tick(id, nowMs, nowMs + UNDO_MS, opSeq, title.replace(Regex("[\\t\\r\\n]+"), " "), pos).also { map[id] = it }

    /** `queuedStillThere`: the `done` row is still in the outbox (the caller asks the outbox). */
    fun undo(id: String, nowMs: Long, queuedStillThere: Boolean): UndoPlan {
        val t = map[id] ?: return UndoPlan.TOO_LATE
        if (!t.activeAt(nowMs)) return UndoPlan.TOO_LATE
        map.remove(id)
        return if (queuedStillThere) UndoPlan.CANCEL_QUEUED else UndoPlan.SEND_UNDO
    }

    /** Forget entries a glance fetched after the tick has settled (and that are no longer on offer). */
    fun settle(nowMs: Long, fetchedMs: Long, pendingDone: Set<String>) {
        map.values.removeAll { !it.activeAt(nowMs) && it.atMs <= fetchedMs && it.id !in pendingDone }
    }

    fun encode(): String = map.values.joinToString("\n") { "${it.id}\t${it.atMs}\t${it.untilMs}\t${it.opSeq}\t${it.pos}\t${it.title}" }

    companion object {
        const val UNDO_MS = 5_000L
        fun decode(s: String?): TickBook = TickBook(
            s.orEmpty().lines().mapNotNull { l ->
                val p = l.split('\t', limit = 6)
                if (p.size == 6) runCatching { Tick(p[0], p[1].toLong(), p[2].toLong(), p[3].toLong(), p[5], p[4].toInt()) }.getOrNull() else null
            },
        )
    }
}
