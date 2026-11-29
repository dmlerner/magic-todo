package com.magictodo

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.core.app.NotificationCompat
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.ForegroundInfo
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import com.magictodo.core.ApiClient
import java.util.concurrent.TimeUnit

/** Sends the outbox. A native write is stored first (Outboxes), then `Sender.kick` asks WorkManager to send. */
object Sender {
    private const val SEND = "outbox-send"
    private const val STALE = "outbox-stale"
    const val CH_PROBLEMS = "outbox-problems"
    const val CH_SENDING = "outbox-sending"
    private const val N_DROPPED = 2001
    private const val N_STALE = 2002
    private const val N_SENDING = 2003
    val STALE_AFTER_MS = TimeUnit.HOURS.toMillis(1)

    /** Called on the main thread after the outbox sent something: MainActivity refetches. */
    @Volatile var onSent: (() -> Unit)? = null

    fun kick(context: Context) {
        val c = context.applicationContext
        val wm = WorkManager.getInstance(c)
        wm.enqueueUniqueWork(
            SEND, ExistingWorkPolicy.APPEND_OR_REPLACE,
            OneTimeWorkRequestBuilder<SendWorker>()
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
                .build(),
        )
        // One quiet check an hour from now: still unsent then, one notification says how many wait.
        wm.enqueueUniqueWork(
            STALE, ExistingWorkPolicy.KEEP,
            OneTimeWorkRequestBuilder<StaleWorker>().setInitialDelay(STALE_AFTER_MS, TimeUnit.MILLISECONDS).build(),
        )
    }

    fun scheduleStaleAgain(context: Context) {
        WorkManager.getInstance(context.applicationContext).enqueueUniqueWork(
            STALE, ExistingWorkPolicy.REPLACE,
            OneTimeWorkRequestBuilder<StaleWorker>().setInitialDelay(STALE_AFTER_MS, TimeUnit.MILLISECONDS).build(),
        )
    }

    private fun channels(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        // Never a sound or a buzz: importance LOW, and the channel is silent.
        nm.createNotificationChannel(NotificationChannel(CH_PROBLEMS, "Unsent or refused captures", NotificationManager.IMPORTANCE_LOW).apply {
            setSound(null, null); enableVibration(false); setShowBadge(false)
        })
        nm.createNotificationChannel(NotificationChannel(CH_SENDING, "Sending", NotificationManager.IMPORTANCE_MIN).apply {
            setSound(null, null); enableVibration(false); setShowBadge(false)
        })
    }

    fun notification(context: Context, channel: String, title: String, text: String): Notification {
        channels(context)
        val open = PendingIntent.getActivity(context, 0, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        return NotificationCompat.Builder(context, channel)
            .setSmallIcon(android.R.drawable.stat_notify_sync_noanim)
            .setContentTitle(title).setContentText(text).setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setPriority(NotificationCompat.PRIORITY_LOW).setSilent(true).setAutoCancel(true)
            .setContentIntent(open).build()
    }

    fun post(context: Context, id: Int, n: Notification) {
        if (Build.VERSION.SDK_INT >= 33 && context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return
        context.getSystemService(NotificationManager::class.java).notify(id, n)
    }

    fun cancel(context: Context, id: Int) = context.getSystemService(NotificationManager::class.java).cancel(id)
    fun clearStale(context: Context) = cancel(context, N_STALE)
    fun reportStale(context: Context, waiting: Int) = post(context, N_STALE, notification(
        context, CH_PROBLEMS, "$waiting to-do ${if (waiting == 1) "change is" else "changes are"} still waiting to send",
        "They are saved on this phone and go as soon as the server can be reached.",
    ))
    fun reportDropped(context: Context, texts: List<String>) = post(context, N_DROPPED, notification(
        context, CH_PROBLEMS, "${texts.size} to-do ${if (texts.size == 1) "change was" else "changes were"} not accepted",
        texts.joinToString("\n"),
    ))
    fun foreground(context: Context) = ForegroundInfo(
        N_SENDING, notification(context, CH_SENDING, "Sending to-do changes", "One moment."),
        if (Build.VERSION.SDK_INT >= 29) ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC else 0,
    )
}

class SendWorker(private val ctx: Context, params: WorkerParameters) : Worker(ctx, params) {
    override fun getForegroundInfo(): ForegroundInfo = Sender.foreground(ctx)

    override fun doWork(): Result {
        val prefs = Prefs(ctx)
        if (!prefs.hasToken()) return Result.success()   // MainActivity kicks again when it is configured
        val outbox = Outboxes.get(ctx)
        WatchInbox.sweep(ctx)   // watch captures the listener has not delivered yet
        val voiceWaiting = WatchVoice.flush(ctx)   // walkie recordings kept for a retry
        if (outbox.count() == 0) return if (voiceWaiting) Result.retry() else Result.success()
        val r = outbox.drain(ApiClient(prefs.config(), "android"))
        WatchInbox.release(ctx, r.sentRows + r.dropped.map { it.row })
        if (r.dropped.isNotEmpty()) {
            Sender.reportDropped(ctx, r.dropped.map { d ->
                val what = Regex("\"(?:text|name)\":\"((?:[^\"\\\\]|\\\\.)*)\"").find(d.row.body)?.groupValues?.get(1)?.replace("\\n", " ")?.take(60) ?: d.row.kind
                "“$what”: ${d.message}"
            })
        }
        if (r.sent > 0) Handler(Looper.getMainLooper()).post { Sender.onSent?.invoke() }
        if (r.sent > 0 || r.dropped.isNotEmpty()) com.magictodo.widget.WidgetRefresh.enqueue(ctx)   // the widgets show what the server now says
        if (r.waiting == 0) Sender.clearStale(ctx)
        return if (r.retry || voiceWaiting) Result.retry() else Result.success()
    }
}

class StaleWorker(private val ctx: Context, params: WorkerParameters) : Worker(ctx, params) {
    override fun doWork(): Result {
        val outbox = Outboxes.get(ctx)
        val old = outbox.stale(System.currentTimeMillis(), Sender.STALE_AFTER_MS)
        if (old > 0) {
            Sender.reportStale(ctx, outbox.count())
            Sender.scheduleStaleAgain(ctx)   // the same notification is updated, never stacked
        }
        return Result.success()
    }
}
