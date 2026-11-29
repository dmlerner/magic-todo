package com.magictodo.wear

import com.google.android.gms.wearable.DataEvent
import com.google.android.gms.wearable.DataEventBuffer
import com.google.android.gms.wearable.DataMapItem
import com.google.android.gms.wearable.WearableListenerService
import com.magictodo.core.WatchCapture
import com.magictodo.core.WatchGlance

/** The phone deleted /captures/<op>: the server has that capture. A new /glance: keep it and redraw the surfaces. */
class WatchListener : WearableListenerService() {
    /** `/voice-result` from the phone: the walkie recording was refused (nothing heard, not a chat). */
    override fun onMessageReceived(m: com.google.android.gms.wearable.MessageEvent) {
        if (m.path != com.magictodo.core.Walkie.RESULT_PATH) return
        val (id, err) = com.magictodo.core.Walkie.parseResult(String(m.data))
        android.os.Handler(android.os.Looper.getMainLooper()).post { WalkieState.failed(id); WalkieState.onResult?.invoke(id, err) }
    }

    override fun onDataChanged(events: DataEventBuffer) {
        for (e in events) {
            val path = e.dataItem.uri.path
            if (e.type == DataEvent.TYPE_DELETED) {
                WatchCapture.opOf(path)?.let { WatchCaptures.delivered(this, it) }
            } else if (e.type == DataEvent.TYPE_CHANGED && path == WatchGlance.PATH) {
                val json = DataMapItem.fromDataItem(e.dataItem).dataMap.getString("json") ?: continue
                WatchGlanceCache.accept(this, json)
            }
        }
    }
}

object WatchGlanceCache {
    /** Fired on the main thread when a new glance is stored (the list redraws). */
    @Volatile var onChange: (() -> Unit)? = null

    fun accept(context: android.content.Context, json: String) {
        val s = WatchSettings(context)
        s.glance = json
        WatchOps.settle(context, s.fetchedMs())
        WatchOps.surfaces(context)
        android.os.Handler(android.os.Looper.getMainLooper()).post { onChange?.invoke() }
    }
}
