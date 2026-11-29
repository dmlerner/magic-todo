package com.magictodo.widget

import android.content.Context
import com.magictodo.Outboxes
import com.magictodo.core.TickBook
import com.magictodo.core.ViewRef
import com.magictodo.core.WidgetModel
import java.io.File
import java.security.MessageDigest

/**
 * The last /api/glance on disk (so a widget draws at once after a reboot, before any network), its ETag, when it
 * was fetched, whether the last refresh failed, and the ticks made on the widget (TickBook). `view`: the cache of
 * /api/glance?view=NAME for a Today widget set to a saved view (null: the plain glance, which the watch gets too).
 */
object GlanceStore {
    private val lock = Any()
    private fun file(c: Context, n: String) = File(c.applicationContext.filesDir, n)
    private fun stem(view: String?) = if (view == null) "glance" else "glance-v-" +
        MessageDigest.getInstance("SHA-1").digest(view.lowercase().toByteArray()).joinToString("") { "%02x".format(it) }.take(12)

    class Cached(val json: String?, val etag: String?, val fetchedMs: Long, val lastFailed: Boolean)

    fun load(c: Context, view: String? = null): Cached = synchronized(lock) {
        val meta = runCatching { file(c, "${stem(view)}.meta").readLines() }.getOrDefault(emptyList())
        Cached(
            runCatching { file(c, "${stem(view)}.json").readText() }.getOrNull(),
            meta.getOrNull(0)?.takeIf { it.isNotBlank() },
            meta.getOrNull(1)?.toLongOrNull() ?: 0L,
            meta.getOrNull(2) == "1",
        )
    }

    private fun writeMeta(c: Context, view: String?, etag: String?, fetchedMs: Long, failed: Boolean) =
        file(c, "${stem(view)}.meta").writeText("${etag.orEmpty()}\n$fetchedMs\n${if (failed) 1 else 0}\n")

    fun saveFresh(c: Context, json: String, etag: String?, nowMs: Long, view: String? = null) = synchronized(lock) {
        file(c, "${stem(view)}.json").writeText(json)
        writeMeta(c, view, etag, nowMs, false)
    }

    /** A 304: the data is still right, as of now. */
    fun touch(c: Context, nowMs: Long, view: String? = null) = synchronized(lock) {
        val o = load(c, view); writeMeta(c, view, o.etag, nowMs, false)
    }

    fun markFailed(c: Context, view: String? = null) = synchronized(lock) {
        val o = load(c, view); writeMeta(c, view, o.etag, o.fetchedMs, true)
    }

    /** A `due` row by task id, from the plain glance or any view's (the tick needs its title, due and repeat). */
    fun dueRows(c: Context, view: String?): List<Map<*, *>> = load(c, view).json?.let { j ->
        runCatching { (com.magictodo.core.JsonRead.parse(j) as Map<*, *>)["due"] as List<*> }.getOrNull()?.filterIsInstance<Map<*, *>>()
    }.orEmpty()

    fun ticks(c: Context): TickBook = synchronized(lock) { TickBook.decode(runCatching { file(c, "ticks.txt").readText() }.getOrNull()) }

    fun <T> editTicks(c: Context, f: (TickBook) -> T): T = synchronized(lock) {
        val b = ticks(c); val r = f(b); file(c, "ticks.txt").writeText(b.encode()); r
    }

    /** Task ids whose `done` is still waiting in the outbox. */
    fun pendingDone(c: Context): Set<String> =
        Outboxes.get(c).pending().mapNotNull { Regex("^/api/tasks/([^/]+)/done$").find(it.path)?.groupValues?.get(1) }.toSet()

    fun model(c: Context, nowMs: Long = System.currentTimeMillis(), view: ViewRef? = null): WidgetModel {
        val key = view?.takeIf { !it.isToday }?.name
        val g = load(c, key)
        val pending = pendingDone(c)
        editTicks(c) { it.settle(nowMs, g.fetchedMs, pending) }
        return WidgetModel.build(g.json, g.fetchedMs, g.lastFailed, nowMs, ticks(c), pending, view = view)
    }
}

/** Which saved view each Today widget shows (none: the plain Today list), chosen in WidgetViewActivity. */
object WidgetViews {
    private fun p(c: Context) = c.applicationContext.getSharedPreferences("widgets", Context.MODE_PRIVATE)

    fun get(c: Context, appWidgetId: Int): ViewRef? = p(c).getString("view_$appWidgetId", null)?.split('\t')?.let {
        if (it.size == 5) ViewRef(it[0], it[1].ifEmpty { null }, it[2], it[3] == "1", it[4]) else null
    }

    fun set(c: Context, appWidgetId: Int, v: ViewRef?) {
        val e = p(c).edit()
        if (v == null || v.isToday) e.remove("view_$appWidgetId")
        else e.putString("view_$appWidgetId", listOf(v.name, v.slug.orEmpty(), v.layout, if (v.builtin) "1" else "0",
            v.query.replace(Regex("[\t\n]"), " ")).joinToString("\t"))
        e.apply()
    }

    fun forget(c: Context, appWidgetIds: IntArray) = p(c).edit().apply { appWidgetIds.forEach { remove("view_$it") } }.apply()

    /** The views the Today widgets show, each once (what WidgetRefresh fetches beside the plain glance). */
    fun inUse(c: Context): List<ViewRef> = p(c).all.keys.filter { it.startsWith("view_") }
        .mapNotNull { k -> k.removePrefix("view_").toIntOrNull()?.let { get(c, it) } }.distinctBy { it.name.lowercase() }
}
