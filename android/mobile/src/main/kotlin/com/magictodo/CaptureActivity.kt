package com.magictodo

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.provider.OpenableColumns
import android.webkit.MimeTypeMap
import android.widget.HorizontalScrollView
import android.widget.Toast
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.Gravity
import android.view.HapticFeedbackConstants
import android.view.KeyEvent
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.TextView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import com.magictodo.core.ApiClient
import com.magictodo.core.OutboxFile
import java.io.File
import kotlin.concurrent.thread

/**
 * The capture sheet (design-v3 section 3.1 and 4): a bottom sheet over whatever is showing, the keyboard
 * up at once, a text box, three chips, two send buttons (Add, Claude; the last used is ringed). The
 * draft is saved on every change and given back. Sending writes the capture to the outbox (so a bad
 * connection loses nothing), ticks once and closes. It shows over the lock screen and shows nothing
 * from the list there: write only.
 *
 * Reached from the quick-settings tile, the launcher shortcuts (ACTION_ADD / ACTION_CLAUDE), Share
 * (SEND and SEND_MULTIPLE of text or any file, through two aliases: "To-do" and "To-do: Claude") and
 * selected text (PROCESS_TEXT).
 *
 * Shared photos and files (MTD-nf2d90) are copied into the app's own storage at once (the share's
 * read grant ends with this screen) and shown as chips above the others; tap one to take it off.
 * Sending makes the task (title: the typed or shared text, else the file name) and queues one upload
 * per file behind it in the outbox (Outbox.captureWithFiles), so offline nothing is lost; a job for
 * Claude is handed over only after its files are up. Like the draft, staged files stay until sent.
 */
class CaptureActivity : Activity() {
    private lateinit var box: EditText
    private lateinit var add: Button
    private lateinit var claude: Button
    private lateinit var today: TextView
    private lateinit var listChip: TextView
    private lateinit var important: TextView
    private lateinit var sp: android.content.SharedPreferences
    private var chosenList: String? = null
    private var dueToday = false
    private var isImportant = false
    private var lastClaude = false
    private var restoring = false
    /** Shared files, already copied (see the class comment); kept in prefs `staged` like the draft. */
    private val staged = ArrayList<OutboxFile>()
    private var copying = 0
    /** Send was tapped while files were still being copied: which button (Claude or not). */
    private var sendWhenCopied: Boolean? = null
    private lateinit var filesRow: LinearLayout
    private lateinit var filesScroll: HorizontalScrollView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setShowWhenLocked(true)
        sp = getSharedPreferences("capture", MODE_PRIVATE)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_VISIBLE or WindowManager.LayoutParams.SOFT_INPUT_ADJUST_NOTHING)
        lastClaude = sp.getBoolean("last_claude", false)

        val dp = resources.displayMetrics.density
        fun px(v: Int) = (v * dp).toInt()
        fun round(fill: Int, stroke: Int = 0, strokeDp: Int = 0, r: Float = 22f) = GradientDrawable().apply {
            setColor(fill); cornerRadius = r * dp; if (strokeDp > 0) setStroke(px(strokeDp), stroke)
        }

        box = EditText(this).apply {
            hint = "Add a task"
            setHintTextColor(0xFF6B6B6B.toInt()); setTextColor(Color.WHITE); textSize = 17f
            background = null
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            minLines = 3; maxLines = 8
            gravity = Gravity.TOP or Gravity.START
            setPadding(0, px(4), 0, px(4))
            contentDescription = "Add a task"
        }
        fun chip(label: String) = TextView(this).apply {
            text = label; textSize = 14f; setTextColor(0xFFCCCCCC.toInt())
            setPadding(px(14), px(8), px(14), px(8))
            background = round(0x00000000, 0xFF3A3A3A.toInt(), 1, 18f)
            isClickable = true
        }
        today = chip("Today").apply { setOnClickListener { dueToday = !dueToday; paintChips() } }
        listChip = chip("List ▾").apply { setOnClickListener { pickList() } }
        important = chip("! Important").apply { setOnClickListener { isImportant = !isImportant; paintChips() } }
        val chips = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            addView(today); addView(listChip, LinearLayout.LayoutParams(-2, -2).apply { marginStart = px(8) })
            addView(important, LinearLayout.LayoutParams(-2, -2).apply { marginStart = px(8) })
        }
        add = Button(this).apply {
            text = "Add  ↑"; isAllCaps = false; textSize = 16f; setTypeface(null, Typeface.BOLD)
            setOnClickListener { send(false) }
        }
        claude = Button(this).apply {
            text = "✦ Claude"; isAllCaps = false; textSize = 16f; setTypeface(null, Typeface.BOLD)
            setOnClickListener { send(true) }
        }
        filesRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        filesScroll = HorizontalScrollView(this).apply { isHorizontalScrollBarEnabled = false; addView(filesRow); visibility = View.GONE }
        val buttons = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            addView(add, LinearLayout.LayoutParams(0, px(48), 1f).apply { marginEnd = px(8) })
            addView(claude, LinearLayout.LayoutParams(0, px(48), 1f))
        }
        val sheet = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply {
                setColor(0xFF111111.toInt()); setStroke(px(1), 0xFF2A2A2A.toInt())
                cornerRadii = floatArrayOf(24 * dp, 24 * dp, 24 * dp, 24 * dp, 0f, 0f, 0f, 0f)
            }
            setPadding(px(20), px(18), px(20), px(14))
            addView(box, LinearLayout.LayoutParams(-1, -2))
            addView(filesScroll, LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(8) })
            addView(chips, LinearLayout.LayoutParams(-2, -2).apply { topMargin = px(8); bottomMargin = px(14) })
            addView(buttons, LinearLayout.LayoutParams(-1, -2))
            isClickable = true   // taps on the sheet do not reach the scrim
        }
        val root = FrameLayout(this).apply {
            setBackgroundColor(0x99000000.toInt())
            addView(sheet, FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM))
            setOnClickListener { finish() }   // tap outside: the draft stays
        }
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val i = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.ime() or WindowInsetsCompat.Type.displayCutout())
            v.setPadding(i.left, i.top, i.right, i.bottom)
            WindowInsetsCompat.CONSUMED
        }
        setContentView(root)

        box.addTextChangedListener(object : TextWatcher {
            override fun afterTextChanged(s: Editable) { if (!restoring) saveDraft(s.toString()) }
            override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
            override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
        })
        box.setOnKeyListener { _, code, ev ->
            // A hardware Enter sends with the button used last; on the touch keyboard Enter is a new line.
            if (code == KeyEvent.KEYCODE_ENTER && ev.action == KeyEvent.ACTION_DOWN && !ev.isShiftPressed && ev.device?.isVirtual == false) {
                send(lastClaude); true
            } else false
        }

        restoring = true
        box.setText(sp.getString("draft", "") ?: "")
        restoring = false
        restoreStaged()
        applyIntent(intent)
        paintChips()
        paintButtons()
        box.setSelection(box.text.length)
        box.requestFocus()
        window.decorView.post { WindowCompat.getInsetsController(window, box).show(WindowInsetsCompat.Type.ime()) }
        refreshLists()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        applyIntent(intent)
        paintButtons()
    }

    /** What the entry point asks for: shared or selected text goes in the box (after any draft), the Claude entry rings Claude. */
    private fun applyIntent(i: Intent) {
        val name = i.component?.className.orEmpty()
        val claude = i.action == ACTION_CLAUDE || name.endsWith("ShareClaude")
        if (claude) lastClaude = true else if (i.action == ACTION_ADD) lastClaude = false
        takeFiles(i)
        val text = when (i.action) {
            Intent.ACTION_SEND, Intent.ACTION_SEND_MULTIPLE -> listOfNotNull(
                i.getStringExtra(Intent.EXTRA_SUBJECT)?.takeIf { it.isNotBlank() && it != i.getStringExtra(Intent.EXTRA_TEXT) },
                i.getStringExtra(Intent.EXTRA_TEXT),
            ).joinToString("\n")
            Intent.ACTION_PROCESS_TEXT -> i.getCharSequenceExtra(Intent.EXTRA_PROCESS_TEXT)?.toString().orEmpty()
            else -> ""
        }.trim()
        if (text.isNotEmpty()) {
            val cur = box.text.toString()
            box.setText(if (cur.isBlank()) text else cur.trimEnd() + "\n\n" + text)
            box.setSelection(box.text.length)
        }
    }

    private fun saveDraft(s: String) { sp.edit().putString("draft", s).apply() }

    /** The files a Share carries (EXTRA_STREAM, one or several, or only in its ClipData), copied in on a thread. */
    private fun takeFiles(i: Intent) {
        if (i.action != Intent.ACTION_SEND && i.action != Intent.ACTION_SEND_MULTIPLE) return
        @Suppress("DEPRECATION")
        val uris: List<Uri> = (if (i.action == Intent.ACTION_SEND) listOfNotNull(i.getParcelableExtra<Uri>(Intent.EXTRA_STREAM))
            else i.getParcelableArrayListExtra<Uri>(Intent.EXTRA_STREAM).orEmpty())
            .ifEmpty { i.clipData?.let { c -> (0 until c.itemCount).mapNotNull { c.getItemAt(it).uri } }.orEmpty() }
            .distinct()
        if (uris.isEmpty()) return
        val shareType = i.type?.takeIf { !it.contains('*') }
        copying++
        paintFiles()
        thread(name = "share-copy") {
            val got = uris.mapNotNull { copyIn(it, shareType) }
            runOnUiThread {
                staged += got; copying--
                saveStaged(); paintFiles(); paintButtons()
                if (copying == 0) sendWhenCopied?.let { sendWhenCopied = null; send(it) }
            }
        }
    }

    /** One shared file into filesDir/shared/<random>/<its name>; null (and a toast) when it can't be read. */
    private fun copyIn(uri: Uri, shareType: String?): OutboxFile? {
        var name: String? = null
        var size = -1L
        try {
            contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
                if (c.moveToFirst()) {
                    name = c.getString(0)
                    if (!c.isNull(1)) size = c.getLong(1)
                }
            }
        } catch (_: Exception) { /* some providers answer no queries: the name falls back below */ }
        val type = contentResolver.getType(uri) ?: shareType
            ?: MimeTypeMap.getSingleton().getMimeTypeFromExtension(name?.substringAfterLast('.', "")?.lowercase().orEmpty())
            ?: "application/octet-stream"
        val ext = MimeTypeMap.getSingleton().getExtensionFromMimeType(type)
        val clean = (name ?: uri.lastPathSegment?.substringAfterLast('/') ?: "")
            .replace(Regex("[/\\\\\\x00-\\x1f]"), "_").trim().take(150)
            .ifBlank { "Shared " + java.time.LocalDateTime.now().toString().take(19).replace(':', '.').replace('T', ' ') + (ext?.let { ".$it" } ?: "") }
        if (size > MAX_BYTES) { toast("$clean is over 1 GB: not attached"); return null }
        val dir = File(filesDir, "shared/" + ApiClient.newOpId())
        val out = File(dir, clean)
        return try {
            dir.mkdirs()
            val n = (contentResolver.openInputStream(uri) ?: throw java.io.IOException("no stream")).use { input ->
                out.outputStream().use { input.copyTo(it, 64 * 1024) }
            }
            if (n > MAX_BYTES) throw java.io.IOException("over 1 GB")
            OutboxFile(out.path, clean, type)
        } catch (e: Exception) {
            out.delete(); dir.delete()
            toast("Couldn't attach $clean: ${e.message ?: e.javaClass.simpleName}")
            null
        }
    }

    private fun toast(msg: String) = runOnUiThread { Toast.makeText(this, msg, Toast.LENGTH_LONG).show() }

    private fun saveStaged() {
        sp.edit().putString("staged", staged.joinToString("\n") { "${it.path}\t${it.name}\t${it.type}" }).apply()
    }

    /** The files staged by an earlier share that was not sent (the sheet was closed): still on the phone. */
    private fun restoreStaged() {
        staged.clear()
        (sp.getString("staged", "") ?: "").split("\n").forEach { line ->
            val p = line.split("\t")
            if (p.size == 3 && File(p[0]).isFile) staged += OutboxFile(p[0], p[1], p[2])
        }
        paintFiles()
    }

    /** Take a staged file off: its copy goes (the original is untouched where it was shared from). */
    private fun unstage(f: OutboxFile) {
        staged.remove(f)
        File(f.path).let { it.delete(); it.parentFile?.delete() }
        saveStaged(); paintFiles(); paintButtons()
    }

    private fun paintFiles() {
        val dp = resources.displayMetrics.density
        filesRow.removeAllViews()
        fun chip(label: String, onTap: (() -> Unit)?) = TextView(this).apply {
            text = label; textSize = 14f; setTextColor(0xFFE6E6E6.toInt()); maxLines = 1
            setPadding((12 * dp).toInt(), (7 * dp).toInt(), (12 * dp).toInt(), (7 * dp).toInt())
            background = GradientDrawable().apply { cornerRadius = 16 * dp; setColor(0xFF1F1F1F.toInt()); setStroke((1 * dp).toInt(), 0xFF3A3A3A.toInt()) }
            if (onTap != null) { isClickable = true; setOnClickListener { onTap() } }
        }
        for (f in staged) {
            val icon = when {
                f.type.startsWith("image/") -> "🖼"
                f.type.startsWith("video/") -> "🎬"
                f.type.startsWith("audio/") -> "🎙"
                else -> "📄"
            }
            val label = if (f.name.length > 28) f.name.take(18) + "…" + f.name.takeLast(8) else f.name
            filesRow.addView(chip("$icon $label  ✕") { unstage(f) }.apply { contentDescription = "Remove ${f.name}" },
                LinearLayout.LayoutParams(-2, -2).apply { marginEnd = (8 * dp).toInt() })
        }
        if (copying > 0) filesRow.addView(chip("Copying…", null))
        filesScroll.visibility = if (staged.isEmpty() && copying == 0) View.GONE else View.VISIBLE
    }

    private fun paintChips() {
        val dp = resources.displayMetrics.density
        fun style(v: TextView, on: Boolean) {
            v.setTextColor(if (on) 0xFF000000.toInt() else 0xFFCCCCCC.toInt())
            v.background = GradientDrawable().apply {
                cornerRadius = 18 * dp
                if (on) setColor(0xFFC8F169.toInt()) else { setColor(0); setStroke((1 * dp).toInt(), 0xFF3A3A3A.toInt()) }
            }
        }
        style(today, dueToday)
        style(listChip, chosenList != null)
        style(important, isImportant)
        listChip.text = chosenList?.let { "List: $it" } ?: "List ▾"
    }

    private fun paintButtons() {
        val dp = resources.displayMetrics.density
        fun ring(b: Button, filled: Boolean, ringed: Boolean) {
            b.setTextColor(if (filled) 0xFF000000.toInt() else 0xFFC8F169.toInt())
            val face = GradientDrawable().apply {
                cornerRadius = 24 * dp
                setColor(if (filled) 0xFFC8F169.toInt() else 0xFF1B1B1B.toInt())
                setStroke((2 * dp).toInt(), if (ringed) 0xFFFFFFFF.toInt() else 0x00000000)
            }
            b.background = face
            b.stateListAnimator = null
        }
        ring(add, true, !lastClaude)
        ring(claude, false, lastClaude)
        box.hint = when {
            staged.isEmpty() -> if (lastClaude) "Give Claude a job" else "Add a task"
            lastClaude -> "What should Claude do with ${if (staged.size == 1) "it" else "them"}?"
            else -> "Add a title (or keep the file name)"
        }
        val wait = sendWhenCopied != null
        add.text = if (wait && sendWhenCopied == false) "Copying…" else "Add  ↑"
        claude.text = if (wait && sendWhenCopied == true) "Copying…" else "✦ Claude"
    }

    private fun pickList() {
        val lists = (sp.getString("lists", "") ?: "").split("\n").filter { it.isNotBlank() }
        if (lists.isEmpty()) return   // not fetched yet (offline since install): the chip simply has nothing to offer
        val m = PopupMenu(this, listChip)
        m.menu.add(0, 0, 0, "No list")
        lists.forEachIndexed { n, l -> m.menu.add(0, n + 1, n + 1, l) }
        m.setOnMenuItemClickListener { item -> chosenList = if (item.itemId == 0) null else lists[item.itemId - 1]; paintChips(); true }
        m.show()
    }

    /** The list names for the chip, kept from the last time the server answered. Nothing from the list is shown. */
    private fun refreshLists() {
        val prefs = Prefs(this)
        if (!prefs.hasToken()) return
        thread(name = "lists") {
            try {
                val body = ApiClient(prefs.config(), "android", connectTimeoutMs = 2000, readTimeoutMs = 4000).get("/api/tasks?all=true").body
                val names = Regex("\"list\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"").findAll(body).map { it.groupValues[1] }
                    .filter { it.isNotBlank() }.groupingBy { it }.eachCount().entries.sortedByDescending { it.value }.map { it.key }
                if (names.isNotEmpty()) sp.edit().putString("lists", names.joinToString("\n")).apply()
            } catch (_: Exception) { /* offline: the saved names stay */ }
        }
    }

    private fun send(forClaude: Boolean) {
        if (copying > 0) { sendWhenCopied = forClaude; paintButtons(); return }   // goes the moment the copies are made
        val files = staged.toList()
        val raw = box.text.toString().ifBlank {
            when (files.size) { 0 -> ""; 1 -> files[0].name; else -> "${files[0].name} and ${files.size - 1} more" }
        }
        if (raw.isBlank()) return
        // Stored before anything else: the outbox rows are the capture (and its uploads). Then the worker sends them.
        Outboxes.get(this).captureWithFiles(raw, files, list = chosenList, due = if (dueToday) "today" else null, assignee = if (forClaude) "claude" else null, priority = if (isImportant) "high" else null)
        isImportant = false
        staged.clear()
        sp.edit().putString("draft", "").putString("staged", "").putBoolean("last_claude", forClaude).apply()
        Sender.kick(this)
        window.decorView.performHapticFeedback(HapticFeedbackConstants.CONFIRM)   // one tick; never a sound
        finish()
    }

    companion object {
        const val ACTION_ADD = "com.magictodo.ADD"
        const val ACTION_CLAUDE = "com.magictodo.CLAUDE"
        /** The server takes up to 1 GB per file (README "Attachments"). */
        const val MAX_BYTES = 1L shl 30
    }
}
