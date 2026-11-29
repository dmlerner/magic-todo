package com.magictodo

import android.content.Context
import android.content.Intent
import android.content.pm.ShortcutInfo
import android.content.pm.ShortcutManager
import android.graphics.drawable.Icon
import com.magictodo.core.ApiClient
import com.magictodo.core.ViewLinks
import com.magictodo.core.ViewRef
import kotlin.concurrent.thread

/**
 * Pinned saved views as launcher shortcuts (long-press the icon; docs/design-calendar-filters.md 8). The manifest
 * keeps Add task and Claude job; these follow them as dynamic shortcuts: the first of Alex's own pinned views,
 * Needs you, his other pinned views (up to three in all), then Today (ViewLinks.shortcuts). Launcher3 shows four
 * with at least two dynamic, so the menu is Add task, Claude job, This week, Needs you. Set from every fresh glance
 * (WidgetRefresh) and, at most every 10 minutes, when the app comes to the front.
 */
object ViewShortcuts {
    private const val THROTTLE_MS = 10 * 60_000L
    private fun p(c: Context) = c.applicationContext.getSharedPreferences("shortcuts", Context.MODE_PRIVATE)

    fun publish(context: Context, pinned: List<ViewRef>) {
        if (pinned.isEmpty()) return   // an old server without `views`, or a failed parse: keep what is there
        val want = ViewLinks.shortcuts(pinned)
        val sig = "v2\n" + want.joinToString("\n") { "${it.name}\t${ViewLinks.route(it)}" }
        if (p(context).getString("sig", null) == sig) return   // the launcher rate-limits background updates
        val sm = context.getSystemService(ShortcutManager::class.java) ?: return
        fun info(id: String, label: String, long: String, icon: Int, route: String) =
            ShortcutInfo.Builder(context, id).setShortLabel(label.take(25)).setLongLabel(long)
                .setIcon(Icon.createWithResource(context, icon))
                .setIntent(Intent(Intent.ACTION_VIEW).setClass(context, MainActivity::class.java)
                    .putExtra(MainActivity.EXTRA_ROUTE, route))
        val views = want.map { v ->
            info(if (v.isToday) "today" else "view:${v.name.lowercase()}", v.name, v.name,
                if (v.isToday) R.drawable.ic_today else R.drawable.ic_view, ViewLinks.route(v))
        }
        val needs = info("needs-you", context.getString(R.string.sc_needs), context.getString(R.string.sc_needs_long),
            R.drawable.ic_needs, "/claude")
        // Launcher3 (Pixel, Nova) shows Add task, Claude job, then the two lowest-ranked dynamic ones: the first
        // pinned view and Needs you. Was a manifest shortcut, which that rule dropped (todo 3vcr).
        val infos = (views.take(1) + needs + views.drop(1)).mapIndexed { i, b -> b.setRank(i).build() }
        if (runCatching { sm.setDynamicShortcuts(infos) }.getOrDefault(false)) p(context).edit().putString("sig", sig).apply()
    }

    /** From the app's onResume: GET /api/views (pinned ones) and publish, unless done in the last 10 minutes. */
    fun refreshSoon(context: Context) {
        val c = context.applicationContext
        val now = System.currentTimeMillis()
        if (now - p(c).getLong("checked", 0) < THROTTLE_MS || !Prefs(c).hasToken()) return
        p(c).edit().putLong("checked", now).apply()
        thread(name = "view-shortcuts") {
            runCatching {
                val r = ApiClient(Prefs(c).config(), "android", connectTimeoutMs = 4000, readTimeoutMs = 10000).get("/api/views")
                if (r.ok) publish(c, ViewLinks.parse(r.body, pinnedOnly = true))
            }
        }
    }
}
