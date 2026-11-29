package com.magictodo.wear

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.magictodo.core.WatchListModel
import com.magictodo.core.WatchRow
import com.magictodo.core.WatchRowKind

/**
 * The list on the wrist (design-v3 section 5): Needs you, Due, and "✦ n running · m finished". Drawn from the
 * glance the phone put on the Data Layer; opening it asks the phone for a fresh one; nothing polls.
 *  - Needs you: tap shows Claude's question, Reply (voice, the capture ring), Open on phone.
 *  - Due: the circle completes at once with a 4 s Undo chip; a tap on the title gives Done / Tomorrow.
 *  - Finished: opens the first lines of each result and marks them seen.
 * `--es glance "<json>"` (adb tests) stores a compact glance as if the phone had sent it.
 */
class ListActivity : Activity() {
    private val ui = Handler(Looper.getMainLooper())
    private lateinit var settings: WatchSettings
    private lateinit var scroll: ScrollView
    private var detail: View? = null
    private lateinit var root: FrameLayout

    private val tickDeadline = Runnable { WatchOps.flush(this); render() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        settings = WatchSettings(this)
        intent.getStringExtra("glance")?.let { settings.glance = it; WatchOps.surfaces(this) }
        root = FrameLayout(this).apply { setBackgroundColor(Pal.BG) }
        scroll = ScrollView(this).apply { isVerticalScrollBarEnabled = false; setBackgroundColor(Pal.BG) }
        root.addView(scroll, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        setContentView(root)
        WatchOps.surfaces(this)  // opening the app re-requests tile and complication data
        render()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        intent.getStringExtra("glance")?.let { settings.glance = it; WatchOps.surfaces(this) }
        closeDetail(); render()
    }

    override fun onResume() {
        super.onResume()
        WatchGlanceCache.onChange = { if (detail == null) render() }
        WatchOps.flush(this)
        WatchOps.requestRefresh(this)
        WatchOps.surfaces(this)  // opening the app re-requests tile and complication data
        render()
    }

    override fun onPause() {
        super.onPause()
        WatchGlanceCache.onChange = null
        ui.removeCallbacks(tickDeadline)
        WatchOps.flush(this, all = true)   // leaving the screen accepts every tick
    }

    override fun onStop() {
        super.onStop()
        WatchOps.surfacesAfterReturn(this)   // the tile's buttons can come back hidden (todo yszp)
    }

    @Suppress("OVERRIDE_DEPRECATION")
    override fun onBackPressed() { if (detail != null) { closeDetail(); render() } else super.onBackPressed() }

    private fun closeDetail() { detail?.let { root.removeView(it) }; detail = null; scroll.visibility = View.VISIBLE }

    private fun showDetail(col: LinearLayout) {
        closeDetail()
        scroll.visibility = View.GONE
        detail = ScrollView(this).apply { isVerticalScrollBarEnabled = false; setBackgroundColor(Pal.BG); addView(col) }
        root.addView(detail, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
    }

    // ---- the list ----

    private fun render() {
        if (detail != null) return
        val now = System.currentTimeMillis()
        val m = settings.model(now)
        val col = column()
        col.addView(text(if (m.noData) "To-do" else "${m.dueCount} due", 14f, Pal.DIM, Gravity.CENTER))
        m.age?.let { col.addView(text(it, 11f, AMBER, Gravity.CENTER)) }
        col.addView(text("✦ Chat with Claude", 15f, Pal.LIME, Gravity.CENTER, bold = true).apply {
            setPadding(0, dp(8f), 0, dp(4f)); isClickable = true
            setOnClickListener { startActivity(Intent(this@ListActivity, ChatActivity::class.java)) }
        })
        if (m.noData) {
            col.addView(text("Waiting for the phone", 16f, Pal.TEXT, Gravity.CENTER).apply { setPadding(0, dp(18f), 0, 0) })
            col.addView(text("Open the To-do app on it once", 12f, Pal.DIM, Gravity.CENTER))
        } else if (m.rows.none { it.kind == WatchRowKind.NEEDS || (it.kind == WatchRowKind.DUE && it.section == null) }) {
            col.addView(text("Nothing due", 18f, Pal.LIME, Gravity.CENTER).apply { setPadding(0, dp(14f), 0, dp(6f)) })
        }
        var needsHeader = false; var dueHeader = false; var laterHeader: String? = null
        for (r in m.rows) {
            if (r.kind == WatchRowKind.NEEDS && !needsHeader) { needsHeader = true; col.addView(section("Needs you")) }
            if (r.kind == WatchRowKind.DUE && r.section == null && !dueHeader) { dueHeader = true; col.addView(section("Due")) }
            if (r.kind == WatchRowKind.DUE && r.section != null && laterHeader != r.section) { laterHeader = r.section; col.addView(section(r.section ?: "")) }
            col.addView(when (r.kind) {
                WatchRowKind.NEEDS -> needsRow(r)
                WatchRowKind.DUE -> if (r.undo) undoRow(r) else dueRow(r)
                WatchRowKind.FOOTER -> footer(r, m)
            })
        }
        col.addView(text("Settings", 12f, Pal.DIM, Gravity.CENTER).apply {
            setPadding(0, dp(14f), 0, dp(6f)); isClickable = true
            setOnClickListener { startActivity(Intent(this@ListActivity, SettingsActivity::class.java)) }
        })
        val y = scroll.scrollY
        scroll.removeAllViews(); scroll.addView(col)
        scroll.post { scroll.scrollTo(0, y) }
        ui.removeCallbacks(tickDeadline)
        WatchOps.nextDeadline(this)?.let { ui.postDelayed(tickDeadline, (it - now).coerceAtLeast(50) + 30) }
    }

    private fun needsRow(r: WatchRow) = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        setPadding(0, dp(5f), 0, dp(5f)); isClickable = true
        addView(text("✦", 20f, AMBER, Gravity.CENTER), LinearLayout.LayoutParams(dp(34f), ViewGroup.LayoutParams.WRAP_CONTENT))
        addView(title(r.title), LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        setOnClickListener { showNeeds(r) }
    }

    private fun dueRow(r: WatchRow) = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        setPadding(0, dp(3f), 0, dp(3f))
        addView(circle(r), LinearLayout.LayoutParams(dp(40f), dp(40f)))
        addView(title(r.title).apply { isClickable = true; setOnClickListener { showDue(r) } }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        r.latePill?.let { addView(text(it, 11f, LATE, Gravity.CENTER).apply { setPadding(dp(6f), 0, 0, 0) }) }
        r.dayPill?.let { addView(text(it, 11f, Pal.DIM, Gravity.CENTER).apply { setPadding(dp(6f), 0, 0, 0) }) }
    }

    /** The circle: a 40 dp touch target around a 24 dp ring; one tap completes. */
    private fun circle(r: WatchRow) = FrameLayout(this).apply {
        val ring = View(context).apply {
            background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setStroke(dp(2.5f), if (r.lateDays > 0) LATE else Pal.DIM); setColor(Color.TRANSPARENT) }
        }
        addView(ring, FrameLayout.LayoutParams(dp(24f), dp(24f), Gravity.CENTER))
        isClickable = true; contentDescription = "Done: ${r.title}"
        setOnClickListener { tick(r) }
    }

    private fun tick(r: WatchRow) {
        WatchOps.tick(this, r.id, if (r.repeats) r.due else null)
        window.decorView.performHapticFeedback(android.view.HapticFeedbackConstants.CONFIRM)
        WatchOps.surfaces(this)  // opening the app re-requests tile and complication data
        render()
    }

    private fun undoRow(r: WatchRow) = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        setPadding(0, dp(3f), 0, dp(3f))
        addView(text("✓", 20f, Pal.LIME, Gravity.CENTER), LinearLayout.LayoutParams(dp(40f), dp(40f)))
        addView(title(r.title).apply { paintFlags = paintFlags or android.graphics.Paint.STRIKE_THRU_TEXT_FLAG; setTextColor(Pal.DIM) }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        addView(pill("Undo", Pal.CHIP, Pal.LIME, 12f).apply {
            minHeight = dp(32f); setPadding(dp(10f), 0, dp(10f), 0)
            setOnClickListener { WatchOps.undo(this@ListActivity, r.id); render() }
        })
    }

    private fun footer(r: WatchRow, m: WatchListModel) = text(r.title, 13f, AMBER, Gravity.CENTER).apply {
        setPadding(0, dp(12f), 0, dp(4f))
        if (m.finishedCount > 0) { isClickable = true; setOnClickListener { showFinished(m) } }
    }

    // ---- details ----

    private fun showNeeds(r: WatchRow) {
        val col = column()
        col.addView(text("✦ Claude asks", 13f, AMBER, Gravity.CENTER))
        col.addView(text(r.title, 15f, Pal.TEXT, Gravity.CENTER, bold = true).apply { setPadding(0, dp(4f), 0, dp(4f)) })
        col.addView(text(r.detail.ifEmpty { "(no question text)" }, 13f, Pal.DIM, Gravity.CENTER))
        col.addView(pill("Reply", Pal.LIME, Pal.BG).apply {
            setOnClickListener {
                startActivity(Intent(this@ListActivity, CaptureActivity::class.java).putExtra("reply_to", r.id).putExtra("reply_title", r.title))
                closeDetail(); render()
            }
        }, rowParams())
        col.addView(pill("Open on phone").apply { setOnClickListener { openOnPhone(r.id) } }, rowParams())
        col.addView(pill("Back").apply { setOnClickListener { closeDetail(); render() } }, rowParams())
        showDetail(col)
    }

    private fun showDue(r: WatchRow) {
        val col = column()
        col.addView(text(r.title, 16f, Pal.TEXT, Gravity.CENTER, bold = true).apply { setPadding(0, dp(4f), 0, dp(6f)) })
        col.addView(pill("Done", Pal.LIME, Pal.BG).apply { setOnClickListener { closeDetail(); tick(r) } }, rowParams())
        col.addView(pill("Tomorrow").apply {
            setOnClickListener { WatchOps.send(this@ListActivity, "snooze", r.id); closeDetail(); render() }
        }, rowParams())
        col.addView(pill("Back").apply { setOnClickListener { closeDetail(); render() } }, rowParams())
        showDetail(col)
    }

    private fun showFinished(m: WatchListModel) {
        val col = column()
        col.addView(text("✦ Finished", 13f, AMBER, Gravity.CENTER))
        for (f in m.finished) {
            col.addView(text(f.title, 14f, Pal.TEXT, Gravity.START, bold = true).apply { setPadding(0, dp(8f), 0, 0) })
            if (f.firstLine.isNotEmpty()) col.addView(text(f.firstLine, 12f, Pal.DIM, Gravity.START))
            WatchOps.send(this, "seen", f.id)   // opening marks seen
        }
        if (m.finishedCount > m.finished.size) col.addView(text("+ ${m.finishedCount - m.finished.size} more on the phone", 11f, Pal.DIM, Gravity.CENTER).apply { setPadding(0, dp(8f), 0, 0) })
        col.addView(pill("Back").apply { setOnClickListener { closeDetail(); render() } }, rowParams())
        showDetail(col)
    }

    private fun openOnPhone(id: String) {
        val app = applicationContext
        Thread {
            val ok = try {
                val node = com.google.android.gms.tasks.Tasks.await(com.google.android.gms.wearable.Wearable.getNodeClient(app).connectedNodes, 2, java.util.concurrent.TimeUnit.SECONDS).firstOrNull()
                val i = Intent(Intent.ACTION_VIEW).addCategory(Intent.CATEGORY_BROWSABLE).setData(Uri.parse("magictodo://open#/claude/t/$id"))
                androidx.wear.remote.interactions.RemoteActivityHelper(app).startRemoteActivity(i, node?.id).get(4, java.util.concurrent.TimeUnit.SECONDS)
                node != null
            } catch (e: Exception) { false }
            ui.post { android.widget.Toast.makeText(app, if (ok) "Opened on phone" else "Phone not reachable", android.widget.Toast.LENGTH_SHORT).show() }
        }.start()
    }

    // ---- small helpers ----

    private fun column() = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(34f), dp(36f), dp(34f), dp(40f))
    }

    private fun section(t: String) = text(t.uppercase(), 11f, Pal.DIM, Gravity.START).apply { setPadding(dp(4f), dp(10f), 0, dp(2f)); letterSpacing = 0.1f }

    private fun title(t: String) = TextView(this).apply {
        text = t; setTextColor(Pal.TEXT); textSize = 15f; maxLines = 2; ellipsize = TextUtils.TruncateAt.END
    }

    private fun text(t: String, size: Float, color: Int, gravity: Int, bold: Boolean = false) = TextView(this).apply {
        text = t; textSize = size; setTextColor(color); this.gravity = gravity
        if (bold) typeface = Typeface.DEFAULT_BOLD
    }

    private fun rowParams() = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(40f)).apply { topMargin = dp(8f) }

    companion object {
        const val AMBER = 0xFFFFB74D.toInt()
        const val LATE = 0xFFFF8A80.toInt()
    }
}
