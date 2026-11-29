package com.magictodo.core

/** Where a watch capture goes when Alex does nothing (watch settings, row 1). */
enum class Target(val assignee: String?, val label: String) {
    CLAUDE("claude", "Claude"),
    MINE(null, "Mine");

    companion object { fun of(name: String?) = values().firstOrNull { it.name == name } ?: CLAUDE }
}

/** How the confirm screen sends (watch settings, row 2). */
enum class CountdownMode(val label: String) {
    THREE_SECONDS("3 s"),
    AT_ONCE("Send at once"),
    WAIT("Wait for a tap");

    companion object { fun of(name: String?) = values().firstOrNull { it.name == name } ?: THREE_SECONDS }
}

data class WatchPrefs(val target: Target = Target.CLAUDE, val countdown: CountdownMode = CountdownMode.THREE_SECONDS)

/**
 * One capture as it travels: written to the watch's storage, put on the Data Layer as `/captures/<op>`
 * (`text`, `assignee`, `time`), turned into an outbox row on the phone. `op` is the X-Todo-Op, so the
 * server applies it once however often it is offered.
 */
data class WatchCapture(val op: String, val text: String, val assignee: String?, val time: String) {
    /** The body of POST /api/capture; the server makes the task id. */
    fun serverBody(): String = Json.obj("text" to text.trim(), "time" to time, "assignee" to assignee)

    companion object {
        const val PATH_PREFIX = "/captures/"
        fun path(op: String) = PATH_PREFIX + op
        fun opOf(path: String?): String? = path?.takeIf { it.startsWith(PATH_PREFIX) }?.removePrefix(PATH_PREFIX)?.takeIf { it.isNotEmpty() }

        fun make(text: String, assignee: String?): WatchCapture =
            WatchCapture(ApiClient.newOpId(), text.trim(), assignee, Outbox.nowIso())
    }
}

/** What the confirm screen hands over when a capture is to be sent. */
data class Send(val text: String, val target: Target)

/**
 * The confirm screen's rules (design-v3 section 5), free of Android so they are tested on the desktop.
 * The screen calls `tick` on every frame and the buttons call the rest; a `Send` comes back once.
 *
 *  - Default: the ring empties in `countdownMs`, then the capture goes to the default target.
 *  - Mine sends it as a plain task at once. + adds a spoken sentence (the countdown starts again).
 *  - Touching the text holds the ring (touch again to go on). Leaving the screen while it runs sends.
 *  - ✕ discards with an Undo that lasts `undoMs`; Undo brings the words back.
 *  - "Wait for a tap" never sends by itself; "Send at once" sends when the words arrive.
 */
class CaptureMachine(
    private val prefs: WatchPrefs,
    text: String,
    nowMs: Long,
    private val countdownMs: Long = 3000,
    private val undoMs: Long = 3000,
) {
    enum class Phase { COUNTING, HELD, SENT, DISCARDED, GONE }

    var text: String = text.trim(); private set
    var target: Target = prefs.target; private set
    var phase: Phase = Phase.COUNTING; private set
    var sent: Send? = null; private set
    private var deadline = 0L
    private var heldLeft = 0L
    private var heldByTouch = false
    private var undoDeadline = 0L

    init { restart(nowMs) }

    private fun restart(now: Long) {
        heldByTouch = false
        when (prefs.countdown) {
            CountdownMode.AT_ONCE -> { phase = Phase.COUNTING; deadline = now }
            CountdownMode.WAIT -> { phase = Phase.HELD; heldLeft = countdownMs }
            CountdownMode.THREE_SECONDS -> { phase = Phase.COUNTING; deadline = now + countdownMs }
        }
    }

    /** 1.0 full ring, 0.0 empty. */
    fun fraction(now: Long): Float = when (phase) {
        Phase.COUNTING -> ((deadline - now).coerceIn(0, countdownMs)).toFloat() / countdownMs
        Phase.HELD -> heldLeft.toFloat() / countdownMs
        else -> 0f
    }

    fun undoFraction(now: Long): Float = ((undoDeadline - now).coerceIn(0, undoMs)).toFloat() / undoMs

    /** Call often. Returns the capture to send when the countdown has run out. */
    fun tick(now: Long): Send? = when {
        phase == Phase.COUNTING && now >= deadline -> send(target)
        phase == Phase.DISCARDED && now >= undoDeadline -> { phase = Phase.GONE; null }
        else -> null
    }

    /** Touch on the text: hold the ring where it is; the next touch lets it go on. */
    fun toggleHold(now: Long) {
        when (phase) {
            Phase.COUNTING -> { heldLeft = (deadline - now).coerceAtLeast(0); phase = Phase.HELD; heldByTouch = true }
            Phase.HELD -> if (heldByTouch) { deadline = now + heldLeft; phase = Phase.COUNTING; heldByTouch = false }
            else -> {}
        }
    }

    /** + : another spoken sentence on the same capture. */
    fun append(more: String, now: Long) {
        val m = more.trim()
        if (m.isEmpty() || phase == Phase.SENT || phase == Phase.GONE) return
        text = if (text.isEmpty()) m else "$text $m"
        phase = Phase.COUNTING
        restart(now)
    }

    /** Mine: a plain task for Alex, now. */
    fun mine(): Send? = send(Target.MINE)

    /** A tap on the header: send to the default target now. */
    fun sendNow(): Send? = send(target)

    fun discard(now: Long) {
        if (phase == Phase.SENT || phase == Phase.GONE) return
        phase = Phase.DISCARDED
        undoDeadline = now + undoMs
    }

    fun undo(now: Long) {
        if (phase != Phase.DISCARDED || now >= undoDeadline) return
        restart(now)
    }

    /** The screen went away (wrist dropped, screen off, another app). Dropping it counts as doing nothing. */
    fun onActivityPaused(): Send? = when (phase) {
        Phase.COUNTING -> send(target)
        Phase.HELD -> if (prefs.countdown == CountdownMode.WAIT) null else send(target)
        Phase.DISCARDED -> { phase = Phase.GONE; null }
        else -> null
    }

    private fun send(t: Target): Send? {
        if (sent != null || text.isEmpty() || phase == Phase.GONE || phase == Phase.DISCARDED) return null
        phase = Phase.SENT
        return Send(text, t).also { sent = it }
    }
}
