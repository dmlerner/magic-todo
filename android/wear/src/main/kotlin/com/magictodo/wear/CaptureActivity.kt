package com.magictodo.wear

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.speech.RecognizerIntent
import android.text.InputType
import android.text.TextUtils
import android.view.Gravity
import android.view.HapticFeedbackConstants
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.magictodo.core.CaptureMachine
import com.magictodo.core.CaptureMachine.Phase
import com.magictodo.core.CountdownMode
import com.magictodo.core.Send
import com.magictodo.core.Target
import kotlin.math.ceil

/**
 * Speak a task (design-v3 section 5). Opens the system voice input at once, then the confirm screen: the
 * words, a ring that empties in 3 s and then sends to the default target (Claude unless the settings say
 * otherwise); Mine, Chat (a new chat with Claude), + (another sentence) and X (discard, with a 3 s Undo). Touching the words holds the
 * ring; leaving the screen while it runs sends. After sending: one haptic tick and "Sent" for a second.
 * No recognition result: the watch keyboard. The rules are in core's CaptureMachine (tested there).
 *
 * `--es text "..."` skips the voice input (adb tests: nothing is ever spoken or played on the watch).
 */
class CaptureActivity : Activity() {
    private lateinit var settings: WatchSettings
    private val ui = Handler(Looper.getMainLooper())
    private lateinit var root: FrameLayout
    private lateinit var ring: RingView
    private var machine: CaptureMachine? = null
    private var awaitingSpeech = false
    private var heldForSpeech = false
    private var finishing = false
    /** Reply mode (from a needs-you job): the words go to `POST /api/tasks/<id>/reply` instead of a new task. */
    private var replyTo: String? = null
    /** The Chat button: the words start a chat with Claude instead of becoming a task. */
    private var asChat = false

    // widgets of the confirm screen, updated every frame
    private var header: TextView? = null
    private var undoPill: TextView? = null

    private val frame = object : Runnable {
        override fun run() {
            val m = machine ?: return
            if (awaitingSpeech || finishing) return
            val now = SystemClock.elapsedRealtime()
            m.tick(now)?.let { doSend(it); return }
            when (m.phase) {
                Phase.COUNTING, Phase.HELD -> { ring.color = Pal.LIME; ring.fraction = m.fraction(now); updateHeader(now) }
                Phase.DISCARDED -> { ring.color = Pal.DIM; ring.fraction = m.undoFraction(now) }
                Phase.GONE -> { finishNow(); return }
                Phase.SENT -> return
            }
            ui.postDelayed(this, 33)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        settings = WatchSettings(this)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        root = FrameLayout(this).apply { setBackgroundColor(Pal.BG) }
        ring = RingView(this).apply { fraction = 0f }
        root.addView(ring, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        setContentView(root)
        begin(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        if (machine?.phase == Phase.SENT || finishing) return
        begin(intent)
    }

    private fun begin(i: Intent?) {
        replyTo = i?.getStringExtra("reply_to")?.takeIf { it.isNotBlank() }
        val given = i?.getStringExtra("text")?.takeIf { it.isNotBlank() } ?: (if (replyTo == null) settings.draft else null)
        if (given != null) startConfirm(given) else speak(REQ_FIRST)
    }

    // ---- speech and keyboard ----

    private fun speak(req: Int) {
        showMessage("Listening…")
        awaitingSpeech = true
        val i = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false)
        try {
            startActivityForResult(i, req)
        } catch (e: ActivityNotFoundException) {
            awaitingSpeech = false
            noText(req)
        }
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        awaitingSpeech = false
        if (requestCode == REQ_KEYBOARD) return
        val said = if (resultCode == RESULT_OK)
            data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)?.firstOrNull()?.trim()?.takeIf { it.isNotEmpty() }
        else null
        val m = machine
        when {
            requestCode == REQ_MORE && m != null -> {
                val now = SystemClock.elapsedRealtime()
                if (said != null) m.append(said, now) else if (heldForSpeech) m.toggleHold(now)
                heldForSpeech = false
                showConfirm()
            }
            said != null -> startConfirm(said)
            else -> noText(requestCode)
        }
    }

    /** Nothing recognised: say so and offer the keyboard. */
    private fun noText(req: Int) {
        if (machine != null) { showConfirm(); return }
        val col = column()
        col.addView(label("Didn't catch that", 16f, Pal.TEXT))
        col.addView(pill("Type").apply { setOnClickListener { keyboard() } }, rowParams())
        col.addView(pill("Close").apply { setOnClickListener { finishNow() } }, rowParams())
        setContent(col)
    }

    private fun keyboard() {
        val col = column()
        val edit = EditText(this).apply {
            hint = if (replyTo != null) "Type a reply" else "Type a to-do"
            setHintTextColor(Pal.DIM); setTextColor(Pal.TEXT); textSize = 15f
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            imeOptions = EditorInfo.IME_ACTION_DONE
            maxLines = 4
            setBackgroundColor(Pal.CHIP)
            setPadding(dp(12f), dp(8f), dp(12f), dp(8f))
        }
        fun done() {
            val t = edit.text.toString().trim()
            if (t.isEmpty()) return
            (getSystemService(INPUT_METHOD_SERVICE) as InputMethodManager).hideSoftInputFromWindow(edit.windowToken, 0)
            startConfirm(t)
        }
        edit.setOnEditorActionListener { _, _, _ -> done(); true }
        col.addView(edit, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        col.addView(pill("OK", Pal.LIME, Pal.BG).apply { setOnClickListener { done() } }, rowParams())
        setContent(col)
        edit.requestFocus()
        edit.post { (getSystemService(INPUT_METHOD_SERVICE) as InputMethodManager).showSoftInput(edit, 0) }
    }

    // ---- the confirm screen ----

    private fun startConfirm(text: String) {
        machine = CaptureMachine(settings.prefs, text, SystemClock.elapsedRealtime())
        showConfirm()
    }

    private fun showConfirm() {
        val m = machine ?: return
        val col = column()
        header = label("", 15f, Pal.LIME).apply {
            isClickable = true
            setOnClickListener { m.sendNow()?.let { doSend(it) } }
        }
        col.addView(header)
        val body = TextView(this).apply {
            text = m.text; setTextColor(Pal.TEXT); textSize = 16f; gravity = Gravity.CENTER
            setPadding(0, dp(6f), 0, dp(6f))
            setOnClickListener { m.toggleHold(SystemClock.elapsedRealtime()); updateHeader(SystemClock.elapsedRealtime()) }
        }
        col.addView(ScrollView(this).apply { addView(body) }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER }
        val lp = { LinearLayout.LayoutParams(0, dp(40f), 1f).apply { marginStart = dp(3f); marginEnd = dp(3f) } }
        if (replyTo == null) row.addView(pill("Mine").apply { setOnClickListener { m.mine()?.let { doSend(it) } } }, lp())
        if (replyTo == null) row.addView(pill("Chat", size = 13f).apply { setOnClickListener { m.mine()?.let { asChat = true; doSend(it) } } }, lp())
        row.addView(pill("+").apply { setOnClickListener { more() } }, lp())
        row.addView(pill("✕").apply { setOnClickListener { discard() } }, lp())
        col.addView(row)
        setContent(col)
        undoPill = null
        ring.visibility = View.VISIBLE
        ui.removeCallbacks(frame); ui.post(frame)
    }

    private fun updateHeader(now: Long) {
        val m = machine ?: return
        val who = if (replyTo != null) "↩ Reply" else (if (m.target == Target.CLAUDE) "✦ " else "") + m.target.label
        val tail = when {
            settingsMode() == CountdownMode.WAIT && m.phase == Phase.HELD -> "tap to send"
            m.phase == Phase.HELD -> "held"
            else -> ceil(m.fraction(now) * 3).toInt().coerceAtLeast(1).toString()
        }
        header?.text = "$who   $tail"
    }

    private fun settingsMode() = settings.prefs.countdown

    private fun more() {
        val m = machine ?: return
        heldForSpeech = m.phase == Phase.COUNTING
        if (heldForSpeech) m.toggleHold(SystemClock.elapsedRealtime())
        speak(REQ_MORE)
    }

    private fun discard() {
        val m = machine ?: return
        val now = SystemClock.elapsedRealtime()
        m.discard(now)
        settings.draft = null
        val col = column()
        col.addView(label("Discarded", 17f, Pal.TEXT))
        col.addView(pill("Undo", Pal.LIME, Pal.BG).apply {
            setOnClickListener { m.undo(SystemClock.elapsedRealtime()); showConfirm() }
        }, rowParams())
        setContent(col)
        ui.removeCallbacks(frame); ui.post(frame)
    }

    // ---- sending ----

    private fun doSend(s: Send) {
        if (finishing) return
        finishing = true
        ui.removeCallbacks(frame)
        settings.draft = null
        root.performHapticFeedback(HapticFeedbackConstants.CONFIRM)   // one tick, never a sound
        val app = applicationContext
        showMessage("✦ Sent", Pal.LIME, 24f)   // shown at once; replaced if the phone cannot be reached
        ring.fraction = 0f
        if (asChat) {
            WatchOps.send(app, "chat", "", s.text)
            startActivity(Intent(this, ChatActivity::class.java))
            ui.postDelayed({ if (!isDestroyed) finishNow() }, 400L)
            return
        }
        replyTo?.let { id ->
            WatchOps.send(app, "reply", id, s.text)
            ui.postDelayed({ if (!isDestroyed) finishNow() }, 1000L)
            return
        }
        WatchCaptures.save(app, s.text, s.target.assignee) { reachable ->
            ui.post {
                if (!reachable && !isDestroyed) showSaved()
                ui.postDelayed({ if (!isDestroyed) finishNow() }, if (reachable) 1000L else 2500L)
            }
        }
    }

    private fun showSaved() {
        val col = column()
        col.addView(label("Saved on the watch", 17f, Pal.TEXT))
        col.addView(label("It goes when the phone is back", 12f, Pal.DIM))
        setContent(col)
    }

    private fun finishNow() {
        finishing = true
        ui.removeCallbacksAndMessages(null)
        finishAndRemoveTask()
    }

    override fun onPause() {
        super.onPause()
        if (awaitingSpeech || finishing) return
        val m = machine ?: return
        m.onActivityPaused()?.let { doSend(it); return }
        if (m.phase == Phase.HELD && settings.prefs.countdown == CountdownMode.WAIT) settings.draft = m.text
        if (m.phase == Phase.GONE) finishNow()
        ui.removeCallbacks(frame)
    }

    override fun onResume() {
        super.onResume()
        if (machine != null && !finishing && !awaitingSpeech) { ui.removeCallbacks(frame); ui.post(frame) }
    }

    override fun onStop() {
        super.onStop()
        WatchOps.surfacesAfterReturn(this)   // the tile's button can come back hidden (todo yszp)
    }

    override fun onDestroy() {
        ui.removeCallbacksAndMessages(null)
        super.onDestroy()
    }

    // ---- small layout helpers ----

    private fun column() = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        gravity = Gravity.CENTER_HORIZONTAL
        setPadding(dp(30f), dp(32f), dp(30f), dp(36f))
    }

    private fun label(t: String, size: Float, color: Int) = TextView(this).apply {
        text = t; textSize = size; setTextColor(color); gravity = Gravity.CENTER; ellipsize = TextUtils.TruncateAt.END
    }

    private fun rowParams() = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(40f)).apply { topMargin = dp(8f) }

    private var content: View? = null
    private fun setContent(v: View) {
        content?.let { root.removeView(it) }
        content = v
        root.addView(v, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
    }

    private fun showMessage(t: String, color: Int = Pal.DIM, size: Float = 16f) {
        header = null
        val col = column().apply { gravity = Gravity.CENTER }
        col.addView(label(t, size, color))
        setContent(col)
        ring.fraction = 0f
    }

    private companion object {
        const val REQ_FIRST = 1
        const val REQ_MORE = 2
        const val REQ_KEYBOARD = 3
    }
}
