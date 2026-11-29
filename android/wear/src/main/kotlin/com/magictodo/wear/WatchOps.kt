package com.magictodo.wear

import android.content.ComponentName
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.util.Log
import androidx.wear.tiles.TileService
import androidx.wear.watchface.complications.datasource.ComplicationDataSourceUpdateRequester
import com.google.android.gms.tasks.Tasks
import com.google.android.gms.wearable.PutDataMapRequest
import com.google.android.gms.wearable.Wearable
import com.magictodo.core.WatchOp
import com.magictodo.core.WatchOpQueue
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * What the watch does to the phone's list: each action is an item `/ops/<op>` on the Data Layer (it waits there
 * for the phone, like a capture), which the phone turns into an outbox row with source `watch`. Done is held 4 s
 * for Undo first (WatchOpQueue, in core, tested there); the queue is kept in the watch's storage so a tick is
 * never lost when the screen goes away.
 */
object WatchOps {
    private val io = Executors.newSingleThreadExecutor()
    private val lock = Any()
    const val TAG = "MTDOP"

    /** Tick a row: held for Undo. Returns when the hold ends (ms, uptime-free: wall clock). */
    fun tick(context: Context, id: String, expectDue: String?, now: Long = System.currentTimeMillis()) = edit(context) { it.tick(id, now, expectDue) }

    fun undo(context: Context, id: String, now: Long = System.currentTimeMillis()): Boolean = edit(context) { it.undo(id, now) }

    /** Send the ticks whose 4 seconds are over (all of them with `all`: the screen is going away). */
    fun flush(context: Context, all: Boolean = false, now: Long = System.currentTimeMillis()) {
        val ops = edit(context) { it.due(now, all) }
        ops.forEach { put(context, it) }
        if (ops.isNotEmpty()) surfaces(context)
    }

    /** A one-off op (snooze, reply, seen); a snooze also hides the row like a tick, with no Undo. */
    fun send(context: Context, kind: String, id: String, text: String = "") {
        val op = WatchOp.make(kind, id, text)
        if (kind == "snooze") { val now = System.currentTimeMillis(); edit(context) { it.tick(id, now, null, op = op.op); it.due(now, true) } }
        put(context, op)
        surfaces(context)
    }

    fun nextDeadline(context: Context): Long? = edit(context) { it.nextDeadline() }

    /** Forget sent ticks a newer glance has settled. */
    fun settle(context: Context, fetchedMs: Long) = edit(context) { it.forget(fetchedMs) }

    private fun <T> edit(context: Context, f: (WatchOpQueue) -> T): T = synchronized(lock) {
        val s = WatchSettings(context)
        val q = WatchOpQueue.decode(s.queue)
        val r = f(q)
        s.queue = q.encode()
        r
    }

    private fun put(context: Context, op: WatchOp) {
        val app = context.applicationContext
        // Also in the log, so the emulator (no phone) can be bridged to a temp server in tests.
        Log.i(TAG, org.json.JSONObject().put("op", op.op).put("kind", op.kind).put("id", op.id).put("path", op.path).put("body", op.body).toString())
        io.execute {
            try {
                val req = PutDataMapRequest.create(WatchOp.dataPath(op.op)).apply {
                    dataMap.putString("kind", op.kind)
                    dataMap.putString("id", op.id)
                    dataMap.putString("text", op.text)
                    dataMap.putString("expect_due", op.expectDue ?: "")
                    dataMap.putString("time", op.time)
                }.asPutDataRequest().setUrgent()
                Tasks.await(Wearable.getDataClient(app).putDataItem(req), 5, TimeUnit.SECONDS)
            } catch (e: Exception) { Log.w(TAG, "put failed: $e") }
        }
    }

    /** The list was opened: ask the phone for a fresh glance. Never polled. */
    fun requestRefresh(context: Context) {
        val app = context.applicationContext
        io.execute {
            try {
                for (n in Tasks.await(Wearable.getNodeClient(app).connectedNodes, 2, TimeUnit.SECONDS)) {
                    Wearable.getMessageClient(app).sendMessage(n.id, "/refresh", ByteArray(0))
                }
            } catch (e: Exception) { /* phone not reachable: the cached list stays, with its age */ }
        }
    }

    /** The list changed (a glance arrived, a tick was sent): tile and complication redraw from the same cache. */
    fun surfaces(context: Context) {
        val app = context.applicationContext
        runCatching { TileService.getUpdater(app).requestUpdate(AddTileService::class.java) }
        runCatching { TileService.getUpdater(app).requestUpdate(ChatTileService::class.java) }
        runCatching {
            ComplicationDataSourceUpdateRequester.create(app, ComponentName(app, AddComplicationService::class.java)).requestUpdateAll()
        }
    }

    private val main = Handler(Looper.getMainLooper())
    private var pendingSurfaces: Runnable? = null

    /**
     * An activity opened from a tile is closing: redraw the tiles once the watch is back on them (todo yszp).
     * Sometimes the Add tile came back without its "+ Speak" button after a capture: the rest of the tile drawn,
     * the button gone and dead to taps, until the tile was drawn from scratch. The watch animates the app open from
     * the tapped button and back into it, and a tile update landing during that animation can leave the button view
     * hidden. This fetch comes after the animation, and every fetch gives the tile's buttons a new identity
     * (AddTileService.fresh), so the renderer builds new button views instead of keeping a hidden one.
     */
    fun surfacesAfterReturn(context: Context, delayMs: Long = 2500L) {
        val app = context.applicationContext
        pendingSurfaces?.let { main.removeCallbacks(it) }
        val r = Runnable { pendingSurfaces = null; surfaces(app) }
        pendingSurfaces = r
        main.postDelayed(r, delayMs)
    }
}
