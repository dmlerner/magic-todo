package com.magictodo

import android.Manifest
import android.annotation.SuppressLint
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.provider.MediaStore
import android.webkit.PermissionRequest
import android.webkit.ValueCallback
import androidx.core.content.FileProvider
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.core.content.pm.ShortcutInfoCompat
import androidx.core.content.pm.ShortcutManagerCompat
import androidx.core.graphics.drawable.IconCompat
import com.magictodo.core.Routes
import com.magictodo.core.ServerConfig
import com.magictodo.core.ServerPicker
import java.net.URI
import kotlin.concurrent.thread

/**
 * The web app (web2, served by bin/todo-server) full screen in a WebView. Native pieces (widgets,
 * capture dialog, tile, watch) come in later tickets, in this same package.
 */
class MainActivity : AppCompatActivity() {
    private lateinit var prefs: Prefs
    private lateinit var web: WebView
    private lateinit var downloads: Downloads
    private var base: String? = null
    private var pendingHash: String? = null
    private var starting = false
    private var setupShown = false
    // Attachments (todo task fmpa): the page's file input waiting for a pick, the photo the camera
    // is writing, and a microphone request waiting for Android's permission dialog.
    private var fileCallback: ValueCallback<Array<Uri>>? = null
    private var cameraUri: Uri? = null
    private var micRequest: PermissionRequest? = null

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowCompat.getInsetsController(window, window.decorView).apply {
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }
        if (applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE != 0) WebView.setWebContentsDebuggingEnabled(true)

        web = WebView(this).apply {
            setBackgroundColor(Color.BLACK)
            layoutParams = FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true            // the offline snapshot and outbox live here
                allowFileAccess = false
                allowContentAccess = false
                setSupportMultipleWindows(false)
                mediaPlaybackRequiresUserGesture = true
                cacheMode = WebSettings.LOAD_DEFAULT
            }
            webViewClient = Client()
            webChromeClient = Chrome()
            addJavascriptInterface(Bridge(), "MagicTodoAndroid")   // web2/src/lib/android.ts
        }
        // A deliverable's Download button, or a file the WebView can't show (a PDF): Downloads.kt (todo task snz4).
        downloads = Downloads(this, ::isOursUri) { prefs.config().token }.also { it.register() }
        web.setDownloadListener { url, ua, disposition, mime, _ -> downloads.start(url, ua, disposition, mime) }
        // Edge to edge: the page sits between the system bars, and above the keyboard.
        val root = FrameLayout(this).apply { setBackgroundColor(Color.BLACK); addView(web) }
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val i = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.ime() or WindowInsetsCompat.Type.displayCutout())
            v.setPadding(i.left, i.top, i.right, i.bottom)
            WindowInsetsCompat.CONSUMED
        }
        setContentView(root)
        CookieManager.getInstance().setAcceptCookie(true)

        // Back follows the page's hash routes, then leaves the app.
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (web.canGoBack()) web.goBack() else { isEnabled = false; onBackPressedDispatcher.onBackPressed() }
            }
        })

        handleIntent(intent, fresh = true)
        if (web.url == null) start()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIntent(intent, fresh = false)
    }

    /** A configure intent (from `android/run install-phone`), then a deep link or route extra. */
    private fun handleIntent(intent: Intent, fresh: Boolean) {
        if (intent.action == ACTION_CONFIGURE) {
            val c = ServerConfig(
                tailnetUrl = intent.getStringExtra("tailnet_url") ?: ServerConfig.TAILNET_URL,
                lanUrl = intent.getStringExtra("lan_url") ?: ServerConfig.LAN_URL,
                token = intent.getStringExtra("token").orEmpty().trim(),
            )
            // The token may only be pointed at our own hosts: any app can send this intent.
            if (c.token.isNotEmpty() && ServerConfig.isAllowed(c.tailnetUrl) && ServerConfig.isAllowed(c.lanUrl)) {
                prefs.save(c)
                Sender.kick(this)   // captures made before it was configured
                CookieManager.getInstance().removeAllCookies(null)   // sign in again with this token
                if (!fresh) { web.stopLoading(); start() }
            }
            return
        }
        val hash = Routes.hash(intent.dataString, intent.getStringExtra(EXTRA_ROUTE))
        if (hash != null) {
            pendingHash = hash
            if (!fresh && web.url != null) applyHash()
        }
    }

    /** Move the loaded page to the pending route. */
    private fun applyHash() {
        val h = pendingHash ?: return
        pendingHash = null
        web.evaluateJavascript("location.hash='${h.removePrefix("#")}'", null)
    }

    private fun start() {
        if (starting) return
        if (!prefs.hasToken()) { showSetup(); return }
        starting = true
        val cfg = prefs.config()
        thread(name = "pick-server") {
            val picked = ServerPicker.pick(cfg, prefs.lastBase)
            runOnUiThread {
                starting = false
                if (isDestroyed) return@runOnUiThread
                load(picked, cfg)
            }
        }
    }

    private fun load(picked: String, cfg: ServerConfig) {
        base = picked
        prefs.lastBase = picked
        val signedIn = CookieManager.getInstance().getCookie(picked)?.contains("${ServerConfig.COOKIE}=") == true
        val hash = pendingHash
        if (signedIn) {
            pendingHash = null
            web.loadUrl(picked + "/" + (hash ?: ""))
        } else {
            // Once per install: /login sets the ten-year cookie and redirects to /; the route follows.
            web.loadUrl("$picked/login?token=${Uri.encode(cfg.token)}")
        }
    }

    private fun showSetup() {
        if (setupShown) return
        setupShown = true
        @Suppress("DEPRECATION")
        startActivityForResult(Intent(this, SetupActivity::class.java), REQ_SETUP)
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        @Suppress("DEPRECATION") super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == REQ_FILE) {
            val cb = fileCallback ?: return
            fileCallback = null
            val clip = data?.clipData
            val picked: Array<Uri>? = when {
                resultCode != RESULT_OK -> null
                clip != null -> Array(clip.itemCount) { clip.getItemAt(it).uri }
                data?.data != null -> arrayOf(data.data!!)
                cameraUri != null -> arrayOf(cameraUri!!)   // the camera answers with no data: the photo is at EXTRA_OUTPUT
                else -> null
            }
            cameraUri = null
            cb.onReceiveValue(picked)
            return
        }
        if (requestCode == REQ_SETUP) {
            setupShown = false
            if (prefs.hasToken()) { CookieManager.getInstance().removeAllCookies(null); start() } else finish()
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode != REQ_MIC) return
        val r = micRequest ?: return
        micRequest = null
        if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) r.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE)) else r.deny()
    }

    /** File inputs and the microphone for the web app's attachments (Photo, Record, File). */
    private inner class Chrome : WebChromeClient() {
        override fun onShowFileChooser(view: WebView, cb: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
            fileCallback?.onReceiveValue(null)
            fileCallback = null
            cameraUri = null
            val accepts = params.acceptTypes.flatMap { it.split(",") }.map { it.trim() }.filter { it.isNotEmpty() }
            val intent = if (params.isCaptureEnabled && accepts.any { it.startsWith("image/") }) {
                // Photo: straight to the camera, which writes a full-size JPEG into our cache.
                val dir = File(cacheDir, "camera").apply { mkdirs() }
                dir.listFiles()?.filter { it.lastModified() < System.currentTimeMillis() - 86_400_000 }?.forEach { it.delete() }
                val f = File(dir, "Photo " + SimpleDateFormat("yyyy-MM-dd HH.mm.ss", Locale.US).format(Date()) + ".jpg")
                val uri = FileProvider.getUriForFile(this@MainActivity, "com.magictodo.files", f)
                cameraUri = uri
                Intent(MediaStore.ACTION_IMAGE_CAPTURE).putExtra(MediaStore.EXTRA_OUTPUT, uri)
                    .addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION or Intent.FLAG_GRANT_READ_URI_PERMISSION)
            } else {
                val pick = Intent(Intent.ACTION_GET_CONTENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType(accepts.singleOrNull() ?: "*/*")
                    .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, params.mode == FileChooserParams.MODE_OPEN_MULTIPLE)
                if (accepts.size > 1) pick.putExtra(Intent.EXTRA_MIME_TYPES, accepts.toTypedArray())
                Intent.createChooser(pick, "Attach")
            }
            return try {
                @Suppress("DEPRECATION")
                startActivityForResult(intent, REQ_FILE)
                fileCallback = cb
                true
            } catch (_: Exception) {
                cameraUri = null
                false   // nothing can pick files: the page's input stays empty
            }
        }

        override fun onPermissionRequest(request: PermissionRequest) {
            runOnUiThread {
                val audio = PermissionRequest.RESOURCE_AUDIO_CAPTURE
                // Only our own pages, and only the microphone (the Record button); never the camera or anything else.
                if (!isOursUri(request.origin) || audio !in request.resources) { request.deny(); return@runOnUiThread }
                if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                    request.grant(arrayOf(audio))
                } else {
                    micRequest?.deny()
                    micRequest = request
                    requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQ_MIC)
                }
            }
        }

        override fun onPermissionRequestCanceled(request: PermissionRequest) {
            if (micRequest == request) micRequest = null
        }
    }

    /**
     * What the web app asks of the shell (`window.MagicTodoAndroid`, web2/src/lib/android.ts; docs/design-panes.md F7):
     * immersive mode for its `?full=1` solo layout, Pin to home screen in place of Pop out (one WebView has no second
     * window), and Copy link through the share sheet. Only a page of ours may ask: the methods run on a WebView thread,
     * so each hops to the UI thread and checks the page there.
     */
    private inner class Bridge {
        @JavascriptInterface fun setFullScreen(on: Boolean) = onOurPage { fullScreen(on) }

        @JavascriptInterface fun canPin(): Boolean = ShortcutManagerCompat.isRequestPinShortcutSupported(this@MainActivity)

        /** `route`: a permalink's route, `/i/<kind>/<id>`; `icon`: today, view, claude or task. */
        @JavascriptInterface fun pin(route: String, label: String, icon: String) = onOurPage {
            val link = Routes.pinLink(route) ?: return@onOurPage
            val name = label.trim().ifEmpty { "To-do" }
            val res = when (icon) { "today" -> R.drawable.ic_today; "view" -> R.drawable.ic_view; "claude" -> R.drawable.ic_claude; else -> R.drawable.ic_ring }
            val info = ShortcutInfoCompat.Builder(this@MainActivity, "ref:" + link.substringAfter("#/i/").substringBefore('?'))
                .setShortLabel(name.take(25))
                .setLongLabel(name.take(80))
                .setIcon(shortcutIcon(res))
                .setIntent(Intent(Intent.ACTION_VIEW, Uri.parse(link)).setClass(this@MainActivity, MainActivity::class.java))
                .build()
            runCatching { ShortcutManagerCompat.requestPinShortcut(this@MainActivity, info, null) }   // the launcher asks Alex
        }

        /** Copies the link and opens the share sheet with it (Android's own Copy is there too). */
        @JavascriptInterface fun shareLink(url: String, title: String) = onOurPage {
            if (!isOursUri(Uri.parse(url))) return@onOurPage
            getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText(title.ifBlank { "Link" }, url))
            val send = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, url)
                .putExtra(Intent.EXTRA_TITLE, title.ifBlank { url })
            runCatching { startActivity(Intent.createChooser(send, null)) }
        }
    }

    /** A pinned shortcut's icon, like the app's own: the glyph in lime on black. The drawables are white (they are
     *  tinted in the long-press menu), which a launcher's white icon plate would hide. */
    private fun shortcutIcon(res: Int): IconCompat {
        val px = (108 * resources.displayMetrics.density).toInt()   // an adaptive icon's full size; 72 of it shows
        val bmp = android.graphics.Bitmap.createBitmap(px, px, android.graphics.Bitmap.Config.ARGB_8888)
        val canvas = android.graphics.Canvas(bmp).apply { drawColor(Color.BLACK) }
        val glyph = px * 44 / 108
        val at = (px - glyph) / 2
        androidx.core.content.ContextCompat.getDrawable(this, res)?.mutate()?.apply {
            setTint(0xFFC8F169.toInt())
            setBounds(at, at, at + glyph, at + glyph)
            draw(canvas)
        }
        return IconCompat.createWithAdaptiveBitmap(bmp)
    }

    private fun onOurPage(block: () -> Unit) = runOnUiThread {
        if (!isDestroyed && web.url?.let { isOursUri(Uri.parse(it)) } == true) block()
    }

    /** Immersive: the system bars hide (a swipe from the edge shows them for a moment); the insets listener pads by what
     *  is still showing, so the page grows into the freed space. */
    private fun fullScreen(on: Boolean) {
        val c = WindowCompat.getInsetsController(window, window.decorView)
        if (on) {
            c.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            c.hide(WindowInsetsCompat.Type.systemBars())
        } else c.show(WindowInsetsCompat.Type.systemBars())
    }

    private fun isOursUri(u: Uri): Boolean = prefs.config().baseUrls.any {
        val b = URI(it)
        b.scheme == u.scheme && b.host == u.host && (if (b.port == -1) (if (b.scheme == "https") 443 else 80) else b.port) ==
            (if (u.port == -1) (if (u.scheme == "https") 443 else 80) else u.port)
    }

    override fun onPause() {
        Sender.onSent = null
        web.onPause()
        web.pauseTimers()
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        web.resumeTimers()
        web.onResume()
        // After a native write (the capture sheet, the tile, a share), the page refetches: the outbox
        // sent something while we are showing. `online` is what the page's live feed already listens for.
        Sender.onSent = { if (!isDestroyed) web.evaluateJavascript("window.dispatchEvent(new Event('online'))", null) }
        if (Outboxes.get(this).count() > 0) Sender.kick(this)
        com.magictodo.widget.WidgetRefresh.enqueue(this)   // widgets: the app came to the front
        ViewShortcuts.refreshSoon(this)   // launcher shortcuts for the pinned saved views
    }

    override fun onDestroy() {
        downloads.unregister()
        (web.parent as? ViewGroup)?.removeView(web)
        web.destroy()
        super.onDestroy()
    }

    private inner class Client : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val u = request.url
            if (u.scheme == "magictodo" && u.host == "retry") { start(); return true }
            if (isOursUri(u)) return false
            try {
                startActivity(Intent(Intent.ACTION_VIEW, u).addCategory(Intent.CATEGORY_BROWSABLE))
            } catch (_: Exception) { /* nothing can open it */ }
            return true
        }


        override fun onPageFinished(view: WebView, url: String) {
            if (pendingHash != null && base != null && url.startsWith(base!!)) applyHash()
        }

        override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, errorResponse: WebResourceResponse) {
            // The login link answered 401: the saved token is wrong. Ask for it again.
            if (request.isForMainFrame && errorResponse.statusCode == 401 && request.url.path == "/login") showSetup()
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (!request.isForMainFrame) return
            fullScreen(false)   // the error page has no way out of full screen
            view.loadDataWithBaseURL(
                null,
                "<body style='background:#000;color:#ddd;font:18px sans-serif;padding:32px'>" +
                    "<h2 style='color:#c8f169'>Can't reach the server</h2>" +
                    "<p>${error.description}</p><p><a style='color:#c8f169' href='magictodo://retry'>Try again</a></p>",
                "text/html", "utf-8", null,
            )
        }
    }

    companion object {
        const val ACTION_CONFIGURE = "com.magictodo.CONFIGURE"
        const val EXTRA_ROUTE = "route"
        private const val REQ_SETUP = 1
        private const val REQ_FILE = 2
        private const val REQ_MIC = 3
    }
}
