package com.magictodo

import android.app.Activity
import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.os.Bundle
import com.magictodo.widget.CaptureWidgetReceiver
import com.magictodo.widget.TodayWidgetReceiver

/**
 * Asks the launcher to add a widget (it shows its own "Add to home screen" dialog; nothing is added unless that
 * is confirmed): `--es which capture|today`. The widget picker lists both too; this is for adb and tests.
 */
class PinWidgetActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val cls = if (intent.getStringExtra("which") == "today") TodayWidgetReceiver::class.java else CaptureWidgetReceiver::class.java
        val m = getSystemService(AppWidgetManager::class.java)
        if (m.isRequestPinAppWidgetSupported) m.requestPinAppWidget(ComponentName(this, cls), null, null)
        finish()
    }
}
