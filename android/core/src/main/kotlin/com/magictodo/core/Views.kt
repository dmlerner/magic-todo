package com.magictodo.core

import java.net.URLEncoder

/** A saved view as the glance's `views` list and GET /api/views give it (magictodo/savedviews.py). */
data class ViewRef(val name: String, val slug: String?, val layout: String, val builtin: Boolean, val query: String) {
    val isToday get() = builtin && slug == "today"
}

/**
 * Saved views on the phone (docs/design-calendar-filters.md 8): the app route each opens (as the web app's
 * `pinHref`, web2/src/lib/pins.ts and web2/src/data/views.ts), and which pinned ones become launcher shortcuts.
 */
object ViewLinks {
    /** The built-in views' own screens (web2/src/lib/pins.ts BUILTIN_HREF). */
    private val BUILTIN = mapOf(
        "today" to "/today", "tasks" to "/all", "claude" to "/claude", "chats" to "/chat", "calendar" to "/cal",
        "ready" to "/ready", "blocked" to "/blocked", "recent" to "/recent", "history" to "/history", "files" to "/files",
    )

    /** Most launchers show four shortcuts; three are the manifest's (Add task, Claude job, Needs you). */
    const val MAX_VIEW_SHORTCUTS = 3

    private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")

    /** The app route a view opens: `/cal?q=who%3Ame&v=week&view=This+week`, `/all?view=Car`, or a built-in's screen. */
    fun route(v: ViewRef): String {
        if (v.builtin) BUILTIN[v.slug]?.let { return it }
        val params = buildList {
            if (v.query.isNotBlank()) add("q" to v.query)
            if (v.layout != "list") add("v" to v.layout)
            add("view" to v.name)
        }
        val screen = if (v.layout != "list") "/cal" else "/all"
        return screen + "?" + params.joinToString("&") { (k, x) -> "$k=${enc(x)}" }
    }

    /** The task page under a view's screen (a widget row's title). */
    fun taskRoute(v: ViewRef?, id: String): String {
        if (v == null || v.isToday) return "/today/t/$id"
        val r = route(v)
        return r.substringBefore('?') + "/t/$id" + (r.substringAfter('?', "").takeIf { it.isNotEmpty() }?.let { "?$it" } ?: "")
    }

    /** The views the launcher offers, in rank order: Alex's own pinned views (up to three, in pin order), then
     *  Today, so a launcher showing four puts the first saved view beside Add task, Claude job and Needs you. */
    fun shortcuts(pinned: List<ViewRef>): List<ViewRef> {
        val own = pinned.filter { !it.builtin }.take(MAX_VIEW_SHORTCUTS)
        val today = pinned.firstOrNull { it.isToday } ?: ViewRef("Today", "today", "list", true, "")
        return own + today
    }

    /** `views` from a glance, or `views` from GET /api/views (only the pinned ones when `pinnedOnly`). */
    fun parse(json: String?, pinnedOnly: Boolean = false): List<ViewRef> {
        val m = json?.let { runCatching { JsonRead.parse(it) as Map<*, *> }.getOrNull() } ?: return emptyList()
        return (m["views"] as? List<*>).orEmpty().filterIsInstance<Map<*, *>>()
            .filter { !pinnedOnly || it["pinned"] != false }
            .mapNotNull { v ->
                val name = v["name"] as? String ?: return@mapNotNull null
                ViewRef(name, (v["slug"] as? String)?.takeIf { it.isNotEmpty() }, v["layout"] as? String ?: "list",
                    v["builtin"] == true, v["query"] as? String ?: "")
            }
    }
}
