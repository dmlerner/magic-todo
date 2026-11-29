package com.magictodo

import android.content.Context
import android.util.Log
import com.google.android.gms.tasks.Tasks
import com.google.android.gms.wearable.ChannelClient
import com.google.android.gms.wearable.Wearable
import com.google.android.gms.wearable.WearableListenerService
import com.magictodo.core.ApiClient
import com.magictodo.core.Unreachable
import com.magictodo.core.Walkie
import java.io.File
import java.util.concurrent.TimeUnit

/**
 * The watch's walkie-talkie, phone half (docs/watch-chat.md section 3). The watch opens a channel
 * `/voice/<chatId>/<opId>` and streams its recording; it is stored in `filesDir/voice-outbox/<chatId>_<opId>.ogg`
 * and uploaded to `POST /api/chats/<chatId>/voice` (the op id makes a retry safe). Sent: the file goes, the watch
 * gets a fresh glance. Network down: the file stays and `SendWorker` retries it. Refused (400): the file goes and the
 * watch is told with `/voice-result`, so it can say "Didn't catch that".
 */
object WatchVoice {
    private const val TAG = "walkie"
    private val lock = Any()

    private fun dir(context: Context) = File(context.filesDir, "voice-outbox").apply { mkdirs() }

    fun pending(context: Context): List<File> = dir(context).listFiles { f -> f.name.endsWith(".ogg") }?.sortedBy { it.lastModified() } ?: emptyList()

    fun file(context: Context, chatId: String, op: String) = File(dir(context), "${chatId}_$op.ogg")

    /** `<chatId>_<op>.ogg` -> (chatId, op). Ids and ops never contain `_` in the id part (4 chars of the id alphabet). */
    private fun parts(f: File): Pair<String, String>? {
        val n = f.name.removeSuffix(".ogg")
        val id = n.substringBefore('_', ""); val op = n.substringAfter('_', "")
        return if (id.isNotEmpty() && op.isNotEmpty()) id to op else null
    }

    /** Upload every waiting file. True when some are still waiting (the network is down). */
    fun flush(context: Context, watchNode: String? = null): Boolean = synchronized(lock) {
        val prefs = Prefs(context)
        if (!prefs.hasToken()) return pending(context).isNotEmpty()
        val api = ApiClient(prefs.config(), "watch", readTimeoutMs = 60_000)
        var left = false
        for (f in pending(context)) {
            val (id, op) = parts(f) ?: run { f.delete(); null } ?: continue
            try {
                val r = api.postBytes(Walkie.uploadPath(id), f.readBytes(), "audio/ogg", op, source = "watch")
                when {
                    r.ok -> { Log.i(TAG, "uploaded $id $op: ${r.body.take(200)}"); f.delete(); refreshWatch(context) }
                    r.status in 400..499 -> { f.delete(); tell(context, watchNode, id, Walkie.errorText(r.body)) }
                    else -> left = true   // 5xx: try again later
                }
            } catch (e: Unreachable) { left = true } catch (e: java.io.IOException) { left = true }
        }
        left
    }

    private fun refreshWatch(context: Context) {
        com.magictodo.widget.WidgetRefresh.enqueue(context)   // fetch, then WatchSync.push
        WatchSync.push(context)
    }

    private fun tell(context: Context, node: String?, chatId: String, error: String) {
        try {
            val nodes = if (node != null) listOf(node) else Tasks.await(Wearable.getNodeClient(context).connectedNodes, 2, TimeUnit.SECONDS).map { it.id }
            for (n in nodes) Wearable.getMessageClient(context).sendMessage(n, Walkie.RESULT_PATH, Walkie.resultBody(chatId, error).toByteArray())
        } catch (e: Exception) { Log.w(TAG, "could not tell the watch: $e") }
    }

    /** A channel from the watch: store the stream, then try the upload at once. */
    fun receive(context: Context, client: ChannelClient, channel: ChannelClient.Channel) {
        val v = Walkie.parse(channel.path) ?: return
        val id = if (v.chatId == "new") null else v.chatId
        if (id == null) { Log.w(TAG, "channel for 'new' chat id ignored: the watch picks the id"); return }
        val f = file(context, id, v.op)
        val tmp = File(f.parentFile, f.name + ".part")
        try {
            val stream = Tasks.await(client.getInputStream(channel), 10, TimeUnit.SECONDS)
            stream.use { i -> tmp.outputStream().use { o -> i.copyTo(o) } }
            if (!tmp.renameTo(f)) { tmp.delete(); return }
            Prefs(context).watchPaired = true
        } catch (e: Exception) { Log.w(TAG, "receive failed: $e"); tmp.delete(); return }
        try { Tasks.await(client.close(channel), 2, TimeUnit.SECONDS) } catch (e: Exception) { /* the watch closes it too */ }
        if (flush(context, channel.nodeId)) Sender.kick(context)
    }
}

/** Channels `/voice/...` from the watch. */
class WatchVoiceListener : WearableListenerService() {
    override fun onChannelOpened(channel: ChannelClient.Channel) {
        if (!channel.path.startsWith(Walkie.PREFIX)) return
        WatchVoice.receive(this, Wearable.getChannelClient(this), channel)
    }
}
