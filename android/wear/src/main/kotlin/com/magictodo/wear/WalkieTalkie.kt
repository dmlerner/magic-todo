package com.magictodo.wear

import android.content.Context
import android.media.MediaRecorder
import android.os.SystemClock
import android.util.Log
import com.google.android.gms.tasks.Tasks
import com.google.android.gms.wearable.Wearable
import com.magictodo.core.Walkie
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/** One recording: Opus in an Ogg file, mono 16 kHz ~24 kbps (minSdk 30, so no AAC fallback is needed). */
class VoiceRecorder(private val context: Context) {
    private var rec: MediaRecorder? = null
    private var startedAt = 0L
    var file: File? = null; private set

    /** Starts recording; false when the microphone is busy or refuses. */
    fun start(): Boolean {
        val f = File(context.cacheDir, "walkie-${System.currentTimeMillis()}.ogg")
        val r = MediaRecorder(context)
        return try {
            r.setAudioSource(MediaRecorder.AudioSource.MIC)
            r.setOutputFormat(MediaRecorder.OutputFormat.OGG)
            r.setAudioEncoder(MediaRecorder.AudioEncoder.OPUS)
            r.setAudioChannels(1); r.setAudioSamplingRate(16_000); r.setAudioEncodingBitRate(24_000)
            r.setMaxDuration(Walkie.MAX_MS.toInt())
            r.setOutputFile(f.absolutePath)
            r.prepare(); r.start()
            rec = r; file = f; startedAt = SystemClock.elapsedRealtime(); true
        } catch (e: Exception) { Log.w("walkie", "record failed: $e"); r.release(); f.delete(); false }
    }

    val running get() = rec != null
    val heldMs get() = if (rec != null) SystemClock.elapsedRealtime() - startedAt else 0L

    /** Stops; the file and how long it ran, or null when it was too short to be anything. */
    fun stop(): Pair<File, Long>? {
        val r = rec ?: return null
        val held = heldMs
        rec = null
        val f = file
        try { r.stop() } catch (e: RuntimeException) { r.release(); f?.delete(); return null }   // stop() throws when nothing was recorded
        r.release()
        return f?.let { it to held }
    }

    fun cancel() { val f = stop()?.first ?: file; rec = null; f?.delete() }
}

/** Walkie state that outlives the screen: chats whose next answer is spoken, release times, the last latency. */
object WalkieState {
    const val WAIT_MS = 3 * 60_000L
    private val speakNext = HashMap<String, Long>()   // chat id -> release time (wall clock)
    private val releasedAt = HashMap<String, Long>()
    private val baseline = HashMap<String, Int>()      // Alex turns in the glance when it was sent
    @Volatile var onResult: ((chatId: String, error: String) -> Unit)? = null

    @Synchronized fun sent(chatId: String, alexTurns: Int, now: Long) { speakNext[chatId] = now; releasedAt[chatId] = now; baseline[chatId] = alexTurns }
    @Synchronized fun waiting(chatId: String, now: Long) = speakNext[chatId]?.let { now - it < WAIT_MS } == true
    @Synchronized fun consume(chatId: String) { speakNext.remove(chatId) }
    @Synchronized fun release(chatId: String): Long? = releasedAt[chatId]
    @Synchronized fun failed(chatId: String) { speakNext.remove(chatId); baseline.remove(chatId) }
    /** The "Sending…" bubble shows until the glance has one more Alex turn than when it was sent. */
    @Synchronized fun sending(chatId: String, alexTurns: Int, now: Long) =
        baseline[chatId]?.let { alexTurns <= it && now - (releasedAt[chatId] ?: 0L) < WAIT_MS } == true
}

/** Sends a recording to the phone over a Data Layer channel; the phone uploads it (WatchVoice there). */
object WalkieSender {
    private val io = Executors.newSingleThreadExecutor()

    fun send(context: Context, file: File, chatId: String, op: String) {
        val app = context.applicationContext
        io.execute {
            try {
                val nodes = Tasks.await(Wearable.getNodeClient(app).connectedNodes, 3, TimeUnit.SECONDS)
                val node = nodes.firstOrNull { it.isNearby } ?: nodes.firstOrNull() ?: throw IllegalStateException("phone not reachable")
                val ch = Wearable.getChannelClient(app)
                val channel = Tasks.await(ch.openChannel(node.id, Walkie.path(chatId, op)), 10, TimeUnit.SECONDS)
                Tasks.await(ch.getOutputStream(channel), 10, TimeUnit.SECONDS).use { o -> file.inputStream().use { it.copyTo(o) } }
                runCatching { Tasks.await(ch.close(channel), 3, TimeUnit.SECONDS) }
                Log.i("walkie", "sent ${file.length()} bytes as ${Walkie.path(chatId, op)}")
                file.delete()
            } catch (e: Exception) {
                Log.w("walkie", "send failed: $e")
                file.delete()
                android.os.Handler(android.os.Looper.getMainLooper()).post { WalkieState.failed(chatId); WalkieState.onResult?.invoke(chatId, "Phone not reachable") }
            }
        }
    }
}
