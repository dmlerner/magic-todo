package com.magictodo

import android.content.Context
import android.net.Uri
import com.google.android.gms.tasks.Tasks
import com.google.android.gms.wearable.DataEvent
import com.google.android.gms.wearable.DataEventBuffer
import com.google.android.gms.wearable.DataMapItem
import com.google.android.gms.wearable.Wearable
import com.google.android.gms.wearable.WearableListenerService
import com.magictodo.core.OutboxRow
import com.magictodo.core.WatchCapture
import com.magictodo.core.WatchOp
import java.util.concurrent.TimeUnit

/**
 * Captures from the watch (design-v3 section 5): the watch puts `/captures/<op>` {text, assignee, time} on the
 * Data Layer; each becomes an outbox row with source `watch` (the op is the X-Todo-Op, so offering one twice
 * changes nothing), and the item is deleted once the server has the task (or refused it).
 */
object WatchInbox {
    private fun capture(item: com.google.android.gms.wearable.DataItem): WatchCapture? {
        val op = WatchCapture.opOf(item.uri.path) ?: return null
        val m = DataMapItem.fromDataItem(item).dataMap
        val text = m.getString("text")?.trim().orEmpty()
        if (text.isEmpty()) return null
        return WatchCapture(op, text, m.getString("assignee")?.takeIf { it.isNotEmpty() }, m.getString("time") ?: com.magictodo.core.Outbox.nowIso())
    }

    /** `/ops/<op>` {kind, id, text, expect_due, time}: done, snooze, undo, reply, seen, chat from the wrist list. */
    private fun op(item: com.google.android.gms.wearable.DataItem): WatchOp? {
        val op = WatchOp.opOf(item.uri.path) ?: return null
        val m = DataMapItem.fromDataItem(item).dataMap
        val kind = m.getString("kind") ?: return null
        if (kind !in WatchOp.KINDS) return null
        val id = m.getString("id").orEmpty()
        if (id.isEmpty() && kind != "chat") return null   // a new chat has no id yet
        return WatchOp(op, kind, id, m.getString("text").orEmpty(), m.getString("expect_due")?.takeIf { it.isNotEmpty() }, m.getString("time") ?: com.magictodo.core.Outbox.nowIso())
    }

    private fun ingest(context: Context, items: List<com.google.android.gms.wearable.DataItem>): Int {
        var n = 0
        val box = Outboxes.get(context)
        for (it in items) {
            capture(it)?.let { c -> box.watchCapture(c); n++ }
            op(it)?.let { o -> box.enqueue(o.kind, o.method, o.path, o.body, created = o.time, op = o.op, source = "watch"); n++ }
        }
        if (n > 0) Prefs(context).watchPaired = true
        return n
    }

    /** Called by the listener for each change. */
    fun onChanged(context: Context, events: DataEventBuffer) {
        val items = events.filter { it.type == DataEvent.TYPE_CHANGED }.map { it.dataItem.freeze() }
        if (ingest(context, items) > 0) Sender.kick(context)
    }

    /** Everything on the Data Layer that the outbox may not have yet (the listener missed it, or the app was off). */
    fun sweep(context: Context) {
        try {
            val buf = Tasks.await(Wearable.getDataClient(context).getDataItems(Uri.parse("wear://*/"), com.google.android.gms.wearable.DataClient.FILTER_PREFIX), 5, TimeUnit.SECONDS)
            try { ingest(context, buf.filter { it.uri.path?.startsWith(WatchCapture.PATH_PREFIX) == true || it.uri.path?.startsWith(WatchOp.PATH_PREFIX) == true }.map { it.freeze() }) } finally { buf.release() }
        } catch (e: Exception) { /* no Play services or no watch: nothing to sweep */ }
    }

    /** The server has these (or refused them): delete the items, so the watch forgets its copy. */
    fun release(context: Context, rows: List<OutboxRow>) {
        for (r in rows.filter { it.source == "watch" }) {
            try {
                Tasks.await(Wearable.getDataClient(context).deleteDataItems(Uri.Builder().scheme("wear").path(if (r.kind == "capture") WatchCapture.path(r.op) else WatchOp.dataPath(r.op)).build()), 5, TimeUnit.SECONDS)
            } catch (e: Exception) { /* swept and deleted next time; the server answers the repeat with the same task */ }
        }
    }
}

/** Data items from the watch (captures, ops), and its "refresh" message when the list is opened. */
class WatchCaptureListener : WearableListenerService() {
    override fun onDataChanged(events: DataEventBuffer) = WatchInbox.onChanged(this, events)

    override fun onMessageReceived(m: com.google.android.gms.wearable.MessageEvent) {
        if (m.path != WatchSync.REFRESH) return
        Prefs(this).watchPaired = true
        com.magictodo.widget.WidgetRefresh.schedulePeriodic(this)
        com.magictodo.widget.WidgetRefresh.enqueue(this)   // fetch, then WatchSync.push
        WatchSync.push(this)                                // and at once what is cached
    }
}

/** The cached glance, small, on the Data Layer as `/glance` (design-v3 section 5). The watch draws it and never polls. */
object WatchSync {
    const val REFRESH = "/refresh"

    fun push(context: Context) {
        val c = com.magictodo.widget.GlanceStore.load(context)
        val json = c.json ?: return
        val small = com.magictodo.core.WatchGlance.compact(json, c.fetchedMs) ?: return
        try {
            val req = com.google.android.gms.wearable.PutDataMapRequest.create(com.magictodo.core.WatchGlance.PATH).apply {
                dataMap.putString("json", small)
            }.asPutDataRequest().setUrgent()
            Tasks.await(Wearable.getDataClient(context).putDataItem(req), 5, TimeUnit.SECONDS)
        } catch (e: Exception) { /* no Play services or no watch */ }
    }
}
