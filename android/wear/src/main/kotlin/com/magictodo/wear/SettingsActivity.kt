package com.magictodo.wear

import android.app.Activity
import android.os.Bundle
import android.view.Gravity
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.magictodo.core.CountdownMode
import com.magictodo.core.SpeechSpeed
import com.magictodo.core.Target

/** Rows: default target (Claude / Mine), countdown (3 s / send at once / wait for a tap), chat answers (written / spoken
 * after I talk / always spoken) and speech speed. A tap changes the row. */
class SettingsActivity : Activity() {
    private lateinit var store: WatchSettings
    private lateinit var target: TextView
    private lateinit var countdown: TextView
    private lateinit var answers: TextView
    private lateinit var speed: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        store = WatchSettings(this)
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(30f), dp(36f), dp(30f), dp(36f))
        }
        col.addView(TextView(this).apply { text = "To-do"; setTextColor(Pal.DIM); textSize = 13f; gravity = Gravity.CENTER })
        target = pill("").also { v -> v.setOnClickListener { cycleTarget() }; col.addView(v, rowParams()) }
        countdown = pill("").also { v -> v.setOnClickListener { cycleCountdown() }; col.addView(v, rowParams()) }
        answers = pill("").also { v -> v.setOnClickListener { store.answerMode = store.answerMode.next(); render() }; col.addView(v, rowParams()) }
        speed = pill("").also { v -> v.setOnClickListener { store.speechRate = SpeechSpeed.cycle(store.speechRate); render() }; col.addView(v, rowParams()) }
        col.addView(TextView(this).apply {
            text = "Tap a row to change it"; setTextColor(Pal.DIM); textSize = 11f; gravity = Gravity.CENTER
            setPadding(0, dp(8f), 0, 0)
        })
        setContentView(ScrollView(this).apply { setBackgroundColor(Pal.BG); addView(col) })
        render()
    }

    override fun onResume() { super.onResume(); render() }   // the chat screen changes two of these rows too

    private fun rowParams() = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = dp(8f) }

    private fun cycleTarget() {
        val p = store.prefs
        store.prefs = p.copy(target = if (p.target == Target.CLAUDE) Target.MINE else Target.CLAUDE)
        render()
    }

    private fun cycleCountdown() {
        val p = store.prefs
        val all = CountdownMode.values()
        store.prefs = p.copy(countdown = all[(p.countdown.ordinal + 1) % all.size])
        render()
    }

    private fun render() {
        val p = store.prefs
        target.text = "Send to: " + (if (p.target == Target.CLAUDE) "✦ " else "") + p.target.label
        countdown.text = "Countdown: " + p.countdown.label
        answers.text = "Chat answers: " + store.answerMode.label
        speed.text = "Speech speed: " + SpeechSpeed.label(store.speechRate)
    }
}
