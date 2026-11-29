package com.magictodo

import android.app.DownloadManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.Uri
import android.os.Environment
import android.webkit.CookieManager
import android.webkit.URLUtil
import android.widget.Toast
import androidx.core.content.ContextCompat

/**
 * Files the web app hands over (todo task snz4): a deliverable's Download button
 * (`/api/artifacts/ID/file?download=1`), or a file the WebView can't show itself, such as a PDF.
 * Android's download manager saves it to Downloads (with a notification), and once it is there
 * it opens in whatever app shows that kind of file. Our own server gets the token and the login
 * cookie; nobody else does.
 */
class Downloads(private val activity: MainActivity, private val isOurs: (Uri) -> Boolean, private val token: () -> String) {
    private val dm = activity.getSystemService(DownloadManager::class.java)
    private val mine = mutableSetOf<Long>()
    private val done = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            val id = intent.getLongExtra(DownloadManager.EXTRA_DOWNLOAD_ID, -1)
            if (mine.remove(id)) open(id)
        }
    }

    fun register() {
        ContextCompat.registerReceiver(activity, done, IntentFilter(DownloadManager.ACTION_DOWNLOAD_COMPLETE), ContextCompat.RECEIVER_EXPORTED)
    }

    fun unregister() {
        try { activity.unregisterReceiver(done) } catch (_: IllegalArgumentException) {}
    }

    /** WebView's DownloadListener. */
    fun start(url: String, userAgent: String?, contentDisposition: String?, mimetype: String?) {
        val u = Uri.parse(url)
        if (u.scheme != "https" && u.scheme != "http") return
        val name = URLUtil.guessFileName(url, contentDisposition, mimetype)
        val req = DownloadManager.Request(u)
            .setTitle(name)
            .setMimeType(mimetype)
            .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
            .setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name)
        if (!userAgent.isNullOrBlank()) req.addRequestHeader("User-Agent", userAgent)
        if (isOurs(u)) {
            CookieManager.getInstance().getCookie(url)?.let { req.addRequestHeader("Cookie", it) }
            token().takeIf { it.isNotBlank() }?.let { req.addRequestHeader("Authorization", "Bearer $it") }
        }
        try {
            mine += dm.enqueue(req)
            Toast.makeText(activity, "Downloading $name…", Toast.LENGTH_SHORT).show()
        } catch (e: Exception) {
            Toast.makeText(activity, "Can't download $name: ${e.message}", Toast.LENGTH_LONG).show()
        }
    }

    private fun open(id: Long) {
        val uri = dm.getUriForDownloadedFile(id) ?: return   // failed: the notification says so
        val type = dm.getMimeTypeForDownloadedFile(id)
        try {
            activity.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, type).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
        } catch (_: Exception) {
            Toast.makeText(activity, "Saved to Downloads", Toast.LENGTH_LONG).show()
        }
    }
}
