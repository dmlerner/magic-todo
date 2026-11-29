package com.magictodo.wear

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * After an app update or a reboot the watch face can hold an empty complication slot until something asks the
 * data source again (Alex saw the add-to-do complication blank until he reordered the complications, which
 * forces a fresh request). Ask for a fresh tile and complication ourselves.
 */
class SurfaceRefreshReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        WatchOps.surfaces(context)
    }
}
