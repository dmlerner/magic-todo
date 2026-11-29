package com.magictodo.wear

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import com.google.android.gms.tasks.Tasks
import com.google.android.gms.wearable.PutDataMapRequest
import com.google.android.gms.wearable.Wearable
import com.magictodo.core.AnswerMode
import com.magictodo.core.CountdownMode
import com.magictodo.core.SpeechSpeed
import com.magictodo.core.Outbox
import com.magictodo.core.SqlDb
import com.magictodo.core.Target
import com.magictodo.core.WatchCapture
import com.magictodo.core.WatchPrefs
import com.magictodo.core.WatchListModel
import com.magictodo.core.WatchOpQueue
import org.json.JSONObject
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/** The two settings rows and the unsent draft ("wait for a tap" mode), in the watch's private storage. */
class WatchSettings(context: Context) {
    private val p = context.applicationContext.getSharedPreferences("watch", Context.MODE_PRIVATE)

    var prefs: WatchPrefs
        get() = WatchPrefs(Target.of(p.getString("target", null)), CountdownMode.of(p.getString("countdown", null)))
        set(v) { p.edit().putString("target", v.target.name).putString("countdown", v.countdown.name).apply() }

    /** What was dictated but not sent, so leaving the screen in "wait for a tap" loses nothing. */
    var draft: String?
        get() = p.getString("draft", null)?.takeIf { it.isNotBlank() }
        set(v) { p.edit().putString("draft", v).apply() }

    /** The compact glance the phone put on the Data Layer (WatchGlance.compact), kept so the list, tile and complication draw with no phone. */
    var glance: String?
        get() = p.getString("glance", null)
        set(v) { p.edit().putString("glance", v).apply() }

    /** Chat: how Claude's answers come (AnswerMode); before todo wadh this was the boolean "read_aloud" (on = SPOKEN). */
    var answerMode: AnswerMode
        get() = AnswerMode.of(p.getString("answer_mode", null), p.getBoolean("read_aloud", false))
        set(v) { p.edit().putString("answer_mode", v.name).apply() }

    /** Chat: the watch TTS speech rate (SpeechSpeed steps, 1 = normal). */
    var speechRate: Float
        get() = SpeechSpeed.of(p.getFloat("speech_rate", SpeechSpeed.DEFAULT))
        set(v) { p.edit().putFloat("speech_rate", SpeechSpeed.of(v)).apply() }

    /** Walkie: seconds from letting go to the first spoken word of the last answer, and which chat. */
    var walkieSeconds: Float
        get() = p.getFloat("walkie_s", -1f)
        set(v) { p.edit().putFloat("walkie_s", v).apply() }
    var walkieChat: String?
        get() = p.getString("walkie_chat", null)
        set(v) { p.edit().putString("walkie_chat", v).apply() }

    /** The watch's held and sent ticks (WatchOpQueue.encode). */
    var queue: String?
        get() = p.getString("queue", null)
        set(v) { p.edit().putString("queue", v).apply() }

    /** The list as drawn now (ticks hidden). */
    fun model(nowMs: Long = System.currentTimeMillis()): WatchListModel {
        val q = WatchOpQueue.decode(queue)
        val fetched = fetchedMs()
        return WatchListModel.build(glance, nowMs, q.hidden(fetched), q.undoOn(nowMs))
    }

    fun fetchedMs(): Long = glance?.let { Regex("\"fetched\":(\\d+)").find(it)?.groupValues?.get(1)?.toLongOrNull() } ?: 0L

    /** The due count for the complication and tile; null until the phone has sent a glance. */
    val dueCount: Int? get() = glance?.let { model().dueCount }
}

private class Helper(context: Context) : SQLiteOpenHelper(context, "captures.db", null, 1) {
    override fun onCreate(db: SQLiteDatabase) {}
    override fun onUpgrade(db: SQLiteDatabase, o: Int, n: Int) {}
}

private class AndroidDb(private val db: SQLiteDatabase) : SqlDb {
    override fun exec(sql: String, vararg args: Any?) = db.execSQL(sql, args.map { it }.toTypedArray())
    override fun query(sql: String, vararg args: Any?): List<List<Any?>> =
        db.rawQuery(sql, args.map { it.toString() }.toTypedArray()).use { c ->
            val out = ArrayList<List<Any?>>()
            while (c.moveToNext()) out += (0 until c.columnCount).map {
                when (c.getType(it)) {
                    android.database.Cursor.FIELD_TYPE_INTEGER -> c.getLong(it)
                    android.database.Cursor.FIELD_TYPE_NULL -> null
                    else -> c.getString(it)
                }
            }
            out
        }
}

/**
 * Never lost: a capture is a row here first (the same Outbox as the phone's, in the watch's own database),
 * then an item `/captures/<op>` on the Data Layer, which Play services keeps until the phone has it. The
 * phone deletes the item once the server has the task; [WatchListener] then drops the row here.
 */
object WatchCaptures {
    private val io = Executors.newSingleThreadExecutor()
    @Volatile private var outbox: Outbox? = null

    private fun box(context: Context): Outbox = outbox ?: synchronized(this) {
        outbox ?: Outbox(AndroidDb(Helper(context.applicationContext).writableDatabase)).also { outbox = it }
    }

    /** Writes the row (fast, on the caller's thread) and starts the Data Layer put on a worker thread. */
    fun save(context: Context, text: String, assignee: String?, onDone: (phoneReachable: Boolean) -> Unit): WatchCapture {
        val c = WatchCapture.make(text, assignee)
        val app = context.applicationContext
        box(app).watchCapture(c)
        io.execute {
            val reachable = try { put(app, c); phoneReachable(app) } catch (e: Exception) { false }
            onDone(reachable)
        }
        return c
    }

    private fun put(context: Context, c: WatchCapture) {
        val req = PutDataMapRequest.create(WatchCapture.path(c.op)).apply {
            dataMap.putString("text", c.text)
            dataMap.putString("assignee", c.assignee ?: "")
            dataMap.putString("time", c.time)
        }.asPutDataRequest().setUrgent()
        Tasks.await(Wearable.getDataClient(context).putDataItem(req), 5, TimeUnit.SECONDS)
    }

    fun phoneReachable(context: Context): Boolean = try {
        Tasks.await(Wearable.getNodeClient(context).connectedNodes, 1500, TimeUnit.MILLISECONDS).isNotEmpty()
    } catch (e: Exception) { false }

    /** The phone has it (it deleted the item): forget our copy. */
    fun delivered(context: Context, op: String) {
        val b = box(context)
        b.pending().firstOrNull { it.op == op }?.let { b.delete(it.seq) }
    }

    /** Rows still here (the phone has not confirmed them), put on the Data Layer again: a no-op when the item is still there. */
    fun resend(context: Context) {
        val app = context.applicationContext
        io.execute {
            for (row in box(app).pending()) {
                val j = runCatching { JSONObject(row.body) }.getOrNull() ?: continue
                runCatching { put(app, WatchCapture(row.op, j.optString("text"), j.optString("assignee").ifEmpty { null }, j.optString("time"))) }
            }
        }
    }

    fun waiting(context: Context): Int = box(context).count()
}
