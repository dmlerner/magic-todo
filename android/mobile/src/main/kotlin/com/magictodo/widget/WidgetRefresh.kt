package com.magictodo.widget

import android.content.Context
import androidx.glance.appwidget.updateAll
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.magictodo.Prefs
import com.magictodo.core.ApiClient
import com.magictodo.core.ViewLinks
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.withContext
import java.util.concurrent.TimeUnit

/**
 * When the widgets fetch and redraw: after every native write that was sent (`SendWorker`), when the app comes to
 * the front (`MainActivity.onResume`), 5 s after a tick (so the greyed row leaves), and every 15 minutes (the
 * WorkManager floor). A fetch is a conditional GET (ETag); the answer is cached on disk (`GlanceStore`).
 */
object WidgetRefresh {
    private const val PERIODIC = "widgets-periodic"
    private const val NOW = "widgets-now"

    /** Bumped on every redraw so a still-running Glance session reloads from disk (provideGlance is not run again). */
    val ticks = MutableStateFlow(0L)

    /** Is a widget of ours on a home screen? (Nothing runs otherwise.) */
    fun any(context: Context): Boolean = Prefs(context).watchPaired || runCatching {
        val aw = android.appwidget.AppWidgetManager.getInstance(context)
        listOf(CaptureWidgetReceiver::class.java, TodayWidgetReceiver::class.java).any {
            aw.getAppWidgetIds(android.content.ComponentName(context, it)).isNotEmpty()
        }
    }.getOrDefault(true)

    /** Fetch and redraw soon. `afterMs` > 0: a delayed one (the end of a tick's Undo). */
    fun enqueue(context: Context, afterMs: Long = 0, fetch: Boolean = true) {
        if (!any(context)) return
        WorkManager.getInstance(context.applicationContext).enqueueUniqueWork(
            if (afterMs > 0) "$NOW-late" else NOW, ExistingWorkPolicy.REPLACE,
            OneTimeWorkRequestBuilder<RefreshWorker>()
                .setInitialDelay(afterMs, TimeUnit.MILLISECONDS)
                .setInputData(androidx.work.workDataOf("fetch" to fetch))
                .build(),
        )
    }

    fun schedulePeriodic(context: Context) {
        WorkManager.getInstance(context.applicationContext).enqueueUniquePeriodicWork(
            PERIODIC, ExistingPeriodicWorkPolicy.KEEP, PeriodicWorkRequestBuilder<RefreshWorker>(15, TimeUnit.MINUTES).build(),
        )
    }

    fun cancelPeriodic(context: Context) {
        WorkManager.getInstance(context.applicationContext).cancelUniqueWork(PERIODIC)
    }

    /** Redraw both widgets from what is on disk. */
    suspend fun redraw(context: Context) {
        ticks.value = ticks.value + 1
        CaptureWidget().updateAll(context)
        TodayWidget().updateAll(context)
    }

    /** One conditional GET of /api/glance into the cache, then one per saved view a Today widget shows
     *  (`?view=NAME`). The plain one also goes to the watch and sets the launcher's view shortcuts. Never throws. */
    suspend fun fetch(context: Context) = withContext(Dispatchers.IO) {
        val prefs = Prefs(context)
        if (!prefs.hasToken()) return@withContext
        val api = ApiClient(prefs.config(), "android", connectTimeoutMs = 4000, readTimeoutMs = 10000)
        val changed = fetchOne(context, api, null)
        if (changed != null && prefs.watchPaired) com.magictodo.WatchSync.push(context)
        if (changed == true) com.magictodo.ViewShortcuts.publish(context, ViewLinks.parse(GlanceStore.load(context).json))
        for (v in WidgetViews.inUse(context).filter { !it.isToday }) fetchOne(context, api, v.name)
    }

    /** true: new data, false: unchanged (304), null: failed. */
    private fun fetchOne(context: Context, api: ApiClient, view: String?): Boolean? {
        val cached = GlanceStore.load(context, view)
        return try {
            val headers = if (cached.json != null && cached.etag != null) mapOf("If-None-Match" to cached.etag) else emptyMap()
            val path = "/api/glance" + (view?.let { "?view=" + java.net.URLEncoder.encode(it, "UTF-8") } ?: "")
            val r = api.get(path, headers)
            when {
                r.status == 304 -> { GlanceStore.touch(context, System.currentTimeMillis(), view); false }
                r.ok -> { GlanceStore.saveFresh(context, r.body, r.etag, System.currentTimeMillis(), view); true }
                else -> { GlanceStore.markFailed(context, view); null }
            }
        } catch (e: Exception) {   // Unreachable, or anything else: the widget says so once it is old
            GlanceStore.markFailed(context, view); null
        }
    }
}

class RefreshWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        if (inputData.getBoolean("fetch", true)) WidgetRefresh.fetch(applicationContext)
        WidgetRefresh.redraw(applicationContext)
        return Result.success()
    }
}
