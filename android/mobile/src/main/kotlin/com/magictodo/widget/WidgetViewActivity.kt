package com.magictodo.widget

import android.app.Activity
import android.appwidget.AppWidgetManager
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.glance.appwidget.GlanceAppWidgetManager
import com.magictodo.Prefs
import com.magictodo.core.ApiClient
import com.magictodo.core.ViewLinks
import com.magictodo.core.ViewRef
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlin.concurrent.thread

/**
 * Which saved view a Today widget shows (docs/design-calendar-filters.md 8): Today (the default: due and what
 * Claude needs from Alex), or any saved view, read from GET /api/views (the cached glance's pinned views when
 * the server can't be reached). Opened by the launcher when the widget is reconfigured (long-press, settings);
 * configuration is optional, so a new widget starts on Today without this screen.
 */
class WidgetViewActivity : Activity() {
    private var widgetId = AppWidgetManager.INVALID_APPWIDGET_ID
    private lateinit var list: LinearLayout

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        widgetId = intent.getIntExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, AppWidgetManager.INVALID_APPWIDGET_ID)
        setResult(RESULT_CANCELED, Intent().putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, widgetId))
        if (widgetId == AppWidgetManager.INVALID_APPWIDGET_ID) { finish(); return }

        list = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(8), dp(8), dp(8), dp(8)) }
        list.addView(TextView(this).apply {
            text = "Show on this widget"
            setTextColor(Color.parseColor("#F3F3F5")); setTextSize(TypedValue.COMPLEX_UNIT_SP, 18f); typeface = Typeface.DEFAULT_BOLD
            setPadding(dp(16), dp(12), dp(16), dp(8))
        })
        setContentView(ScrollView(this).apply { setBackgroundColor(Color.parseColor("#17171B")); addView(list) })

        val cached = ViewLinks.parse(GlanceStore.load(this).json)
        show(cached)
        thread(name = "widget-views") {
            val fresh = runCatching {
                val r = ApiClient(Prefs(this).config(), "android", connectTimeoutMs = 4000, readTimeoutMs = 10000).get("/api/views")
                if (r.ok) ViewLinks.parse(r.body) else null
            }.getOrNull()
            if (!fresh.isNullOrEmpty()) runOnUiThread { if (!isDestroyed) show(fresh) }
        }
    }

    /** Today first, then the views (pinned ones first, as the server orders them), the current one marked. */
    private fun show(views: List<ViewRef>) {
        while (list.childCount > 1) list.removeViewAt(1)
        val current = WidgetViews.get(this, widgetId)
        val today = views.firstOrNull { it.isToday } ?: ViewRef("Today", "today", "list", true, "")
        val choices = listOf(today) + views.filter { !it.isToday && it.slug != "history" && it.slug != "files" }
        for (v in choices) {
            val on = if (current == null) v.isToday else current.name.equals(v.name, ignoreCase = true)
            list.addView(TextView(this).apply {
                text = (if (on) "●  " else "○  ") + v.name + if (v.isToday) "  (due, and what Claude needs)" else ""
                setTextColor(Color.parseColor(if (on) "#C8F169" else "#F3F3F5")); setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
                gravity = Gravity.CENTER_VERTICAL; minHeight = dp(48); setPadding(dp(16), 0, dp(16), 0)
                isClickable = true; isFocusable = true
                setOnClickListener { pick(v) }
                contentDescription = v.name
                tag = "view:${v.name}"
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
            })
        }
    }

    private fun pick(v: ViewRef) {
        WidgetViews.set(this, widgetId, v)
        setResult(RESULT_OK, Intent().putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, widgetId))
        val app = applicationContext
        CoroutineScope(Dispatchers.IO).launch {
            runCatching { TodayWidget().update(app, GlanceAppWidgetManager(app).getGlanceIdBy(widgetId)) }
            WidgetRefresh.fetch(app)   // the view's rows, then draw them
            WidgetRefresh.redraw(app)
        }
        finish()
    }

    private fun dp(n: Int) = (n * resources.displayMetrics.density).toInt()
}
