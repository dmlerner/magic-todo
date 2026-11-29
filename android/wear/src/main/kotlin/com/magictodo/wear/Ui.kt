package com.magictodo.wear

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.widget.TextView

internal object Pal {
    const val BG = Color.BLACK
    const val LIME = 0xFFB8E986.toInt()
    const val TRACK = 0xFF2E2E2E.toInt()
    const val CHIP = 0xFF252525.toInt()
    const val TEXT = Color.WHITE
    const val DIM = 0xFFB0B0B0.toInt()
}

internal fun Context.dp(v: Float) = (v * resources.displayMetrics.density).toInt()

/** A pill button: a TextView with a rounded fill (a Button's DeviceDefault style is not round and not black on Wear). */
internal fun Context.pill(label: String, fill: Int = Pal.CHIP, color: Int = Pal.TEXT, size: Float = 15f): TextView =
    TextView(this).apply {
        text = label
        setTextColor(color)
        textSize = size
        typeface = Typeface.DEFAULT_BOLD
        gravity = Gravity.CENTER
        background = GradientDrawable().apply { setColor(fill); cornerRadius = dp(22f).toFloat() }
        minHeight = dp(40f)
        isClickable = true
        isFocusable = true
        contentDescription = label
    }

/** The ring around the round screen: full when the countdown starts, empty when it sends. */
internal class RingView(context: Context) : View(context) {
    var fraction = 1f
        set(v) { field = v; invalidate() }
    var color = Pal.LIME
    private val track = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; this.color = Pal.TRACK }
    private val arc = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeCap = Paint.Cap.ROUND }
    private val box = RectF()

    override fun onDraw(c: Canvas) {
        val w = context.dp(5f).toFloat()
        track.strokeWidth = w; arc.strokeWidth = w; arc.color = color
        val inset = w / 2 + context.dp(2f)
        box.set(inset, inset, width - inset, height - inset)
        c.drawArc(box, 0f, 360f, false, track)
        if (fraction > 0f) c.drawArc(box, -90f, 360f * fraction, false, arc)
    }
}
