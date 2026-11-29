package com.magictodo

import android.content.Context
import com.magictodo.core.ServerConfig

/** The server addresses and the token, in the app's private storage (no backup: allowBackup is off). */
class Prefs(context: Context) {
    private val p = context.applicationContext.getSharedPreferences("server", Context.MODE_PRIVATE)

    fun config(): ServerConfig = ServerConfig(
        tailnetUrl = p.getString("tailnet", null) ?: ServerConfig.TAILNET_URL,
        lanUrl = p.getString("lan", null) ?: ServerConfig.LAN_URL,
        token = p.getString("token", "") ?: "",
    )

    fun hasToken() = !p.getString("token", "").isNullOrBlank()

    fun save(c: ServerConfig) {
        p.edit().putString("tailnet", c.tailnetUrl).putString("lan", c.lanUrl).putString("token", c.token).apply()
    }

    /** The base URL that last answered, so an offline start opens that origin's saved list. */
    var lastBase: String?
        get() = p.getString("last_base", null)
        set(v) { p.edit().putString("last_base", v).apply() }

    /** A watch has talked to this phone: glances are fetched and pushed to it even with no widget on the home screen. */
    var watchPaired: Boolean
        get() = p.getBoolean("watch_paired", false)
        set(v) { p.edit().putBoolean("watch_paired", v).apply() }
}
