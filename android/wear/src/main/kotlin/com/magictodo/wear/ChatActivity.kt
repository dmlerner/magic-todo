package com.magictodo.wear

import android.app.Activity
import android.Manifest
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import android.util.Log
import android.widget.Toast
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognizerIntent
import android.speech.tts.TextToSpeech
import android.text.InputType
import android.text.TextUtils
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.magictodo.core.PendingReply
import com.magictodo.core.SpeechSpeed
import com.magictodo.core.WatchChat
import com.magictodo.core.WatchChats
import com.magictodo.core.Walkie
import java.io.File

/** A reply sent from the watch that no glance has shown yet; kept across reopening the screen. */
internal object ChatPending {
    @Volatile var reply: PendingReply? = null
}

/**
 * Chat with Claude on the wrist. Two screens in one activity, both drawn from the `chats` of the glance the phone
 * put on the Data Layer: the list ("New chat" on top, then the open chats) and one thread (bubbles, the crown
 * scrolls, Reply by voice, Read aloud). Nothing polls the server: while Claude is answering (or a reply was just
 * sent) the screen asks the phone for a fresh glance every 5 s, and stops when it pauses.
 *
 * Walkie-talkie (docs/watch-chat.md): "Hold to talk" records while held (Opus), the phone uploads it, the thread opens
 * with a "Sending…" bubble and the next Claude answer is spoken whatever "Read answers" says (WalkieState).
 * The tile's Talk button starts this activity with `talk=true`: a tap-to-talk screen (recording starts at once);
 * `type=true` opens the keyboard for a new chat. "Answers" (AnswerMode) says when answers are spoken by themselves,
 * "Speed" the TTS rate; changing it mid-answer picks the speech up again at the word being spoken (todo wadh).
 *
 * Extras for adb tests: `--es glance "<compact json>"` stores a glance; `--es chat_id ID` opens that thread.
 */
class ChatActivity : Activity() {
    private val ui = Handler(Looper.getMainLooper())
    private lateinit var settings: WatchSettings
    private lateinit var root: FrameLayout
    private lateinit var scroll: ScrollView
    private var openId: String? = null          // the thread shown; null = the list
    private var held: String? = null             // words recognised, in their 3 s before they are sent
    private var heldFor: String? = null
    private var typing = false
    private var awaiting = false
    private var newChat: Pair<Int, Long>? = null // chats count and time when "New chat" was sent
    private var newChatText: String? = null

    private val rec by lazy { VoiceRecorder(this) }
    private var talking = false
    private var talkFor: String? = null          // chat being replied to by the recording; null = a new chat
    private var talkBtn: TextView? = null
    private var talkMode = false                 // the tile's tap-to-talk screen
    private var typeMode = false                 // the tile's Type: the keyboard for a new chat
    private var askedMic = false
    private var wantTalk: String? = null         // a press that waited for the microphone permission (chat id or "")
    private val talkTick = object : Runnable {
        override fun run() {
            if (!talking) return
            val s = rec.heldMs / 1000
            talkBtn?.text = "● Listening… ${s}s"
            if (rec.heldMs >= Walkie.MAX_MS) stopTalk() else ui.postDelayed(this, 500)
        }
    }

    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private var speaking = false
    private var lastSpoken: String? = null
    private var spokenText: String? = null       // what is being spoken now, and where (char offset of the word)
    @Volatile private var spokenAt = 0
    private var firstThreadRender = true

    private val poll = object : Runnable {
        override fun run() {
            if (needsPolling()) { WatchOps.requestRefresh(this@ChatActivity); ui.postDelayed(this, pollMs()) }
        }
    }
    private val sendHeld = Runnable { sendHeldNow() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        settings = WatchSettings(this)
        root = FrameLayout(this).apply { setBackgroundColor(Pal.BG) }
        scroll = ScrollView(this).apply {
            isVerticalScrollBarEnabled = false; setBackgroundColor(Pal.BG)
            isFocusable = true; isFocusableInTouchMode = true   // the crown scrolls the focused view
        }
        root.addView(scroll, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        setContentView(root)
        take(intent)
        render()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        take(intent)
        render()
    }

    private fun take(i: Intent?) {
        i?.getStringExtra("glance")?.let { settings.glance = it; WatchOps.surfaces(this) }
        i?.getStringExtra("chat_id")?.takeIf { it.isNotBlank() }?.let { openThread(it) }
        if (i?.getBooleanExtra("talk", false) == true) { i.removeExtra("talk"); talkMode = true; openId = null }
        if (i?.getBooleanExtra("type", false) == true) { i.removeExtra("type"); typeMode = true; openId = null }
    }

    override fun onResume() {
        super.onResume()
        WatchGlanceCache.onChange = { if (!typing && held == null && !talking) render() }
        WalkieState.onResult = { id, err -> walkieRefused(id, err) }
        WatchOps.requestRefresh(this)
        render()
        if (talkMode && !talking) startTalk(null)
        if (typeMode) { typeMode = false; keyboard(REQ_NEW, typed = true) }
        ui.removeCallbacks(poll); ui.postDelayed(poll, pollMs())
    }

    override fun onPause() {
        super.onPause()
        WatchGlanceCache.onChange = null
        WalkieState.onResult = null
        ui.removeCallbacks(poll)
        if (talking) stopTalk(render = false)   // leaving the screen sends what was said
        if (!awaiting) { if (held != null) sendHeldNow(render = false) }   // leaving the screen sends, like the capture ring
        stopSpeaking()
    }

    override fun onStop() {
        super.onStop()
        WatchOps.surfacesAfterReturn(this)   // the tile's buttons can come back hidden (todo yszp)
    }

    override fun onDestroy() {
        ui.removeCallbacksAndMessages(null)
        tts?.shutdown(); tts = null
        super.onDestroy()
    }

    @Suppress("OVERRIDE_DEPRECATION")
    override fun onBackPressed() {
        when {
            talking -> cancelTalk()
            talkMode -> { talkMode = false; super.onBackPressed() }
            typing -> { typing = false; render() }
            held != null -> cancelHeld()
            openId != null -> { stopSpeaking(); openId = null; firstThreadRender = true; render() }
            else -> super.onBackPressed()
        }
    }

    // ---- state ----

    private fun chats() = WatchChats.parse(settings.glance)

    private fun needsPolling(): Boolean {
        val now = System.currentTimeMillis()
        val id = openId
        if (id == null) return newChat?.let { now - it.second < NEW_CHAT_WAIT_MS } == true
        val chat = chats().firstOrNull { it.id == id }
        return WalkieState.waiting(id, now) || chat?.running == true || WatchChats.isPending(chat, ChatPending.reply?.takeIf { it.chatId == id }, now)
    }

    /** 2 s while a walkie answer is awaited (cuts the wait), 5 s otherwise. */
    private fun pollMs(): Long = if (openId?.let { WalkieState.waiting(it, System.currentTimeMillis()) } == true) WALKIE_POLL_MS else POLL_MS

    private fun kickPoll() { ui.removeCallbacks(poll); ui.postDelayed(poll, pollMs()) }

    private fun openThread(id: String) { openId = id; firstThreadRender = true; lastSpoken = null }

    // ---- drawing ----

    private fun render() {
        if (typing) return
        if (talkMode) { renderTalk(); return }
        val id = openId
        if (id == null) renderList() else renderThread(id)
    }

    private fun show(col: LinearLayout, toView: View? = null) {
        val y = scroll.scrollY
        scroll.removeAllViews(); scroll.addView(col)
        scroll.post {
            // `toView`: the newest bubble, its top just under the round edge (the buttons are below it).
            if (toView != null) scroll.scrollTo(0, (toView.top - dp(26f)).coerceAtLeast(0)) else scroll.scrollTo(0, y)
            scroll.requestFocus()
        }
    }

    private fun renderList() {
        val list = chats()
        // A new chat that has shown up in the glance (or timed out) stops the "starting" row.
        newChat?.let { (n, at) -> if (list.size > n || System.currentTimeMillis() - at > NEW_CHAT_WAIT_MS) { newChat = null; newChatText = null } }
        val col = column()
        col.addView(text("Chats", 14f, Pal.DIM, Gravity.CENTER))
        col.addView(talkButton(null), rowParams())
        col.addView(pill("＋ New chat").apply { setOnClickListener { speak(REQ_NEW) } }, rowParams())
        col.addView(pill("⌨ Type a chat").apply { setOnClickListener { keyboard(REQ_NEW, typed = true) } }, rowParams())
        newChatText?.let {
            col.addView(text("✦ Starting…", 12f, ListActivity.AMBER, Gravity.START).apply { setPadding(dp(4f), dp(12f), 0, 0) })
            col.addView(text(it, 13f, Pal.DIM, Gravity.START).apply { setPadding(dp(4f), 0, 0, 0); maxLines = 2; ellipsize = TextUtils.TruncateAt.END })
        }
        if (list.isEmpty() && newChatText == null) col.addView(text("No open chats", 13f, Pal.DIM, Gravity.CENTER).apply { setPadding(0, dp(14f), 0, 0) })
        for (c in list) col.addView(chatRow(c))
        col.addView(text("Back", 12f, Pal.DIM, Gravity.CENTER).apply {
            setPadding(0, dp(16f), 0, dp(6f)); isClickable = true; setOnClickListener { finish() }
        })
        show(col)
    }

    private fun chatRow(c: WatchChat) = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(4f), dp(8f), dp(4f), dp(4f)); isClickable = true
        addView(text(c.title.ifEmpty { "(untitled)" }, 15f, Pal.TEXT, Gravity.START, bold = true).apply { maxLines = 2; ellipsize = TextUtils.TruncateAt.END })
        if (c.running) addView(text("✦ Claude is answering…", 12f, ListActivity.AMBER, Gravity.START))
        else if (c.preview.isNotEmpty()) addView(text((if (c.turns.last().alex) "You: " else "") + c.preview, 12f, Pal.DIM, Gravity.START).apply { maxLines = 2; ellipsize = TextUtils.TruncateAt.END })
        setOnClickListener { openThread(c.id); render() }
    }

    private fun renderThread(id: String) {
        val now = System.currentTimeMillis()
        var raw = chats().firstOrNull { it.id == id }
        val sending = WalkieState.sending(id, raw?.turns?.count { it.alex } ?: 0, now)   // a recording not in the glance yet
        if (raw == null && sending) raw = WatchChat(id, "New chat", true, emptyList())
        val pending = ChatPending.reply?.takeIf { it.chatId == id }
        val chat = raw?.let { WatchChats.withPending(it, pending, now).let { c -> if (sending) c.copy(running = true) else c } }
        if (chat == null) {
            val col = column()
            col.addView(text("Chat not on the watch", 15f, Pal.TEXT, Gravity.CENTER, bold = true).apply { setPadding(0, dp(30f), 0, dp(6f)) })
            col.addView(text("It may be closed, or the phone has not sent it yet", 12f, Pal.DIM, Gravity.CENTER))
            col.addView(pill("Back").apply { setOnClickListener { openId = null; render() } }, rowParams())
            show(col); return
        }
        autoRead(chat)
        val col = column()
        col.addView(text(chat.title.ifEmpty { "Chat" }, 13f, Pal.DIM, Gravity.CENTER).apply { maxLines = 1; ellipsize = TextUtils.TruncateAt.END })
        var newest: View? = null
        for (t in chat.turns) { newest = bubble(t.text, t.alex, dim = false); col.addView(newest) }
        if (sending) { newest = bubble("Sending…", true, dim = true); col.addView(newest) }
        held?.let { newest = bubble(it, true, dim = true); col.addView(newest) }
        if (settings.walkieChat == id && settings.walkieSeconds >= 0 && chat.turns.lastOrNull()?.alex == false)
            col.addView(text("spoken %.1f s after you let go".format(settings.walkieSeconds), 10f, Pal.DIM, Gravity.START).apply { setPadding(dp(8f), 0, 0, 0) })
        if (chat.running && held == null) col.addView(text("✦ Claude is working…", 12f, ListActivity.AMBER, Gravity.START).apply { setPadding(dp(6f), dp(6f), 0, 0) })
        if (chat.turns.isEmpty() && !chat.running && held == null) col.addView(text("No messages yet", 12f, Pal.DIM, Gravity.CENTER).apply { setPadding(0, dp(10f), 0, 0) })
        if (held != null) {
            col.addView(pill("Cancel").apply { setOnClickListener { cancelHeld() } }, rowParams())
        } else {
            col.addView(talkButton(id), rowParams())
            col.addView(pill("Reply").apply { setOnClickListener { speak(REQ_REPLY) } }, rowParams())
            col.addView(pill("⌨ Type").apply { setOnClickListener { keyboard(REQ_REPLY, typed = true) } }, rowParams())
            col.addView(pill(if (speaking) "Stop reading" else "Read aloud").apply {
                setOnClickListener { toggleSpeak(WatchChats.lastClaude(chat) ?: chat.turns.lastOrNull { !it.alex }?.text) }
            }, rowParams())
            col.addView(speedRow(), rowParams())
            col.addView(text("Answers: " + settings.answerMode.label, 12f, Pal.DIM, Gravity.CENTER).apply {
                setPadding(0, dp(12f), 0, dp(6f)); isClickable = true
                setOnClickListener { settings.answerMode = settings.answerMode.next(); render() }
            })
        }
        root.keepScreenOn = WalkieState.waiting(id, now)   // the wrist dropping must not stop the wait for the spoken answer
        show(col, toView = if (firstThreadRender || held != null || sending) newest else null)
        firstThreadRender = false
        if (needsPolling()) kickPoll()
    }

    private fun bubble(t: String, alex: Boolean, dim: Boolean): View {
        val tv = TextView(this).apply {
            text = t.ifEmpty { "…" }; textSize = 13f
            setTextColor(if (alex) Pal.DIM else Pal.TEXT)
            alpha = if (dim) 0.6f else 1f
            setPadding(dp(10f), dp(6f), dp(10f), dp(6f))
            background = GradientDrawable().apply { setColor(if (alex) Pal.CHIP else CLAUDE_BG); cornerRadius = dp(14f).toFloat() }
        }
        return FrameLayout(this).apply {
            setPadding(if (alex) dp(24f) else 0, dp(3f), if (alex) 0 else dp(24f), dp(3f))
            addView(tv, FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, if (alex) Gravity.END else Gravity.START))
        }
    }

    // ---- walkie-talkie ----

    private fun talkButton(forId: String?): TextView = pill("🎙 Hold to talk", Pal.LIME, Pal.BG).apply {
        talkBtn = this
        setOnTouchListener { v, e ->
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> { v.parent.requestDisallowInterceptTouchEvent(true); startTalk(forId) }
                MotionEvent.ACTION_UP -> stopTalk()
                MotionEvent.ACTION_CANCEL -> cancelTalk()
            }
            true
        }
    }

    private fun hasMic() = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    private fun startTalk(forId: String?) {
        if (talking) return
        if (!hasMic()) {
            if (askedMic) { toast("Microphone not allowed"); talkMode = false; render(); return }
            askedMic = true; wantTalk = forId ?: ""
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQ_MIC); return
        }
        stopSpeaking()
        if (!rec.start()) { toast("Microphone busy"); talkMode = false; render(); return }
        talking = true; talkFor = forId
        window.decorView.performHapticFeedback(android.view.HapticFeedbackConstants.KEYBOARD_TAP)
        if (talkMode) renderTalk() else {
            talkBtn?.apply { text = "● Listening… 0s"; setTextColor(Pal.TEXT); (background as? GradientDrawable)?.setColor(0xFFB3261E.toInt()) }
        }
        ui.removeCallbacks(talkTick); ui.postDelayed(talkTick, 500)
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode != REQ_MIC) return
        val ok = grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED
        val want = wantTalk; wantTalk = null
        if (!ok) { toast("Microphone not allowed"); talkMode = false; render(); return }
        if (talkMode && want == "") startTalk(null) else toast("Microphone on: hold to talk")
    }

    /** Released: under 0.6 s is a slip (cancelled), anything else is sent and its thread opens. */
    private fun stopTalk(render: Boolean = true) {
        if (!talking) return
        talking = false; ui.removeCallbacks(talkTick)
        val r = rec.stop()
        window.decorView.performHapticFeedback(android.view.HapticFeedbackConstants.CONFIRM)
        val forId = talkFor; talkFor = null
        if (r == null || Walkie.tooShort(r.second)) {
            r?.first?.delete(); toast("Too short"); talkMode = false
            if (render) render(); return
        }
        sendVoice(r.first, forId, render)
    }

    private fun cancelTalk() {
        if (!talking) return
        talking = false; ui.removeCallbacks(talkTick); rec.cancel(); talkFor = null; talkMode = false; render()
    }

    private fun sendVoice(file: File, forId: String?, render: Boolean) {
        val id = forId ?: Walkie.newChatId()
        val now = System.currentTimeMillis()
        val alex = chats().firstOrNull { it.id == id }?.turns?.count { it.alex } ?: 0
        WalkieState.sent(id, alex, now)
        WalkieSender.send(this, file, id, Walkie.newOpId())
        withTts {}   // warm the speech engine now: its start-up would add to the wait
        talkMode = false
        openThread(id)
        if (render) { render(); kickPoll() }
    }

    private fun renderTalk() {
        val col = column()
        col.gravity = Gravity.CENTER_HORIZONTAL
        col.addView(text(if (talking) "Listening…" else "Starting…", 15f, Pal.TEXT, Gravity.CENTER, bold = true))
        val mic = TextView(this).apply {
            text = "🎙"; textSize = 44f; gravity = Gravity.CENTER
            background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(if (talking) 0xFFB3261E.toInt() else Pal.CHIP) }
            isClickable = true; setOnClickListener { if (talking) stopTalk() }
        }
        col.addView(mic, LinearLayout.LayoutParams(dp(110f), dp(110f)).apply { topMargin = dp(10f); gravity = Gravity.CENTER_HORIZONTAL })
        col.addView(text("Tap to send", 12f, Pal.DIM, Gravity.CENTER).apply { setPadding(0, dp(8f), 0, 0) })
        show(col)
    }

    /** The phone says the recording was refused (heard nothing, not a chat) or never left the watch. */
    private fun walkieRefused(id: String, err: String) {
        if (isDestroyed) return
        toast(err.take(60))
        if (openId == id) {
            render()
            if (settings.answerMode != com.magictodo.core.AnswerMode.WRITTEN) withTts { tts?.speak("Didn't catch that", TextToSpeech.QUEUE_FLUSH, null, "refused") }
        }
        else render()
    }

    private fun toast(t: String) = Toast.makeText(this, t, Toast.LENGTH_SHORT).show()

    // ---- voice ----

    private fun speak(req: Int) {
        awaiting = true
        val i = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false)
        try { startActivityForResult(i, req) } catch (e: ActivityNotFoundException) { awaiting = false; keyboard(req) }
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        awaiting = false
        val said = if (resultCode == RESULT_OK)
            data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)?.firstOrNull()?.trim()?.takeIf { it.isNotEmpty() } else null
        if (said != null) accept(requestCode, said) else keyboard(requestCode)
    }

    private fun accept(req: Int, words: String) {
        if (req == REQ_NEW) {
            WatchOps.send(this, "chat", "", words)
            newChat = chats().size to System.currentTimeMillis(); newChatText = words
            render(); kickPoll()
        } else {
            held = words; heldFor = openId
            render()
            ui.removeCallbacks(sendHeld); ui.postDelayed(sendHeld, HOLD_MS)
        }
    }

    private fun cancelHeld() { ui.removeCallbacks(sendHeld); held = null; heldFor = null; render() }

    private fun sendHeldNow(render: Boolean = true) {
        val words = held ?: return
        val id = heldFor ?: return
        ui.removeCallbacks(sendHeld)
        held = null; heldFor = null
        val chat = chats().firstOrNull { it.id == id }
        ChatPending.reply = if (chat != null) WatchChats.pendingFor(chat, words, System.currentTimeMillis())
            else PendingReply(id, words.trim(), 0, System.currentTimeMillis())
        WatchOps.send(this, "reply", id, words)
        window.decorView.performHapticFeedback(android.view.HapticFeedbackConstants.CONFIRM)
        if (render) { render(); kickPoll() }
    }

    /** No recognition result (or no recogniser), or Type was tapped (`typed`): the watch keyboard. */
    private fun keyboard(req: Int, typed: Boolean = false) {
        typing = true
        val col = column()
        val edit = EditText(this).apply {
            hint = if (req == REQ_NEW) "Type a message" else "Type a reply"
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
            typing = false
            accept(req, t)
        }
        edit.setOnEditorActionListener { _, _, _ -> done(); true }
        col.addView(text(if (typed) (if (req == REQ_NEW) "New chat" else "Reply") else "Didn't catch that", 13f, Pal.DIM, Gravity.CENTER))
        col.addView(edit, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = dp(8f) })
        col.addView(pill("OK", Pal.LIME, Pal.BG).apply { setOnClickListener { done() } }, rowParams())
        col.addView(pill("Cancel").apply { setOnClickListener { typing = false; render() } }, rowParams())
        show(col)
        edit.requestFocus()
        edit.post { (getSystemService(INPUT_METHOD_SERVICE) as InputMethodManager).showSoftInput(edit, 0) }
    }

    // ---- read aloud ----

    private fun withTts(then: () -> Unit) {
        if (ttsReady) { then(); return }
        if (tts != null) return
        tts = TextToSpeech(applicationContext) { status ->
            ttsReady = status == TextToSpeech.SUCCESS
            if (ttsReady) {
                tts?.setOnUtteranceProgressListener(object : android.speech.tts.UtteranceProgressListener() {
                    override fun onStart(u: String?) {
                        val id = u?.takeIf { it.startsWith("walkie:") }?.removePrefix("walkie:") ?: return
                        val from = WalkieState.release(id) ?: return
                        val sec = (System.currentTimeMillis() - from) / 1000f
                        Log.i("walkie", "release->first word %.1f s".format(sec))
                        settings.walkieSeconds = sec; settings.walkieChat = id
                        ui.post { if (!isDestroyed && openId == id && !typing) render() }
                    }
                    override fun onRangeStart(u: String?, start: Int, end: Int, frame: Int) { spokenAt = start }
                    override fun onDone(u: String?) { ui.post { speaking = false; if (!isDestroyed && openId != null && !typing) render() } }
                    @Deprecated("Deprecated in Java") override fun onError(u: String?) { ui.post { speaking = false } }
                })
                ui.post(then)
            } else { tts?.shutdown(); tts = null }
        }
    }

    private fun toggleSpeak(t: String?) {
        if (speaking) { stopSpeaking(); render(); return }
        if (t.isNullOrBlank()) return
        say(t)
    }

    private fun say(t: String, walkieChat: String? = null) = withTts {
        speaking = true; spokenText = t; spokenAt = 0
        tts?.setSpeechRate(settings.speechRate)
        tts?.speak(t, TextToSpeech.QUEUE_FLUSH, null, if (walkieChat != null) "walkie:$walkieChat" else "chat")
        render()
    }

    private fun stopSpeaking() { if (speaking) { tts?.stop(); speaking = false } }

    /** "−  1.25×  ＋": the speech rate, saved; while speaking, the answer goes on at the new speed from the current word. */
    private fun speedRow(): View = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        fun step(label: String, f: (Float) -> Float) = pill(label).apply { setOnClickListener { setSpeed(f(settings.speechRate)) } }
        addView(step("−", SpeechSpeed::slower), LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f))
        addView(text(SpeechSpeed.label(settings.speechRate), 14f, Pal.TEXT, Gravity.CENTER, bold = true),
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.2f))
        addView(step("＋", SpeechSpeed::faster), LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f))
    }

    private fun setSpeed(v: Float) {
        if (v == settings.speechRate) return
        settings.speechRate = v
        val t = spokenText
        if (speaking && t != null) {
            val rest = SpeechSpeed.rest(t, spokenAt)
            tts?.stop()
            if (rest.isNotBlank()) say(rest) else speaking = false
        }
        render()
    }

    /** A new Claude message while the thread is open (and Claude is done): read it, when the setting is on. */
    private fun autoRead(chat: WatchChat) {
        val last = WatchChats.lastClaude(chat)
        if (lastSpoken == null) { lastSpoken = last ?: ""; return }   // what was there at opening is not read
        if (last != null && last != lastSpoken && !chat.running) {
            lastSpoken = last
            val walkie = WalkieState.waiting(chat.id, System.currentTimeMillis())
            if (walkie) WalkieState.consume(chat.id)   // stops the fast polling; spoken even with "Read answers: off"
            if (settings.answerMode.speaks(afterTalk = walkie)) ui.post { say(last, if (walkie) chat.id else null) }
        }
    }

    // ---- helpers ----

    private fun column() = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(30f), dp(36f), dp(30f), dp(44f))
    }

    private fun text(t: String, size: Float, color: Int, gravity: Int, bold: Boolean = false) = TextView(this).apply {
        text = t; textSize = size; setTextColor(color); this.gravity = gravity
        if (bold) typeface = Typeface.DEFAULT_BOLD
    }

    private fun rowParams() = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(40f)).apply { topMargin = dp(8f) }

    private companion object {
        const val REQ_NEW = 11
        const val REQ_REPLY = 12
        const val REQ_MIC = 13
        const val POLL_MS = 5_000L
        const val WALKIE_POLL_MS = 2_000L
        const val HOLD_MS = 3_000L
        const val NEW_CHAT_WAIT_MS = 60_000L
        const val CLAUDE_BG = 0xFF1F2A17.toInt()
    }
}
