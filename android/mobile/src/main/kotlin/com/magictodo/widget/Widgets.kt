package com.magictodo.widget

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.Button
import androidx.glance.ColorFilter
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.LocalSize
import androidx.glance.action.ActionParameters
import androidx.glance.action.actionParametersOf
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.lazy.LazyColumn
import androidx.glance.appwidget.lazy.items
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxHeight
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider
import com.magictodo.CaptureActivity
import com.magictodo.MainActivity
import com.magictodo.Outboxes
import com.magictodo.R
import com.magictodo.Sender
import com.magictodo.core.Json
import com.magictodo.core.UndoPlan
import com.magictodo.core.ViewLinks
import com.magictodo.core.ViewRef
import com.magictodo.core.WidgetModel
import com.magictodo.core.WidgetRow
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

// The web app's tokens (web2/src/index.css).
private val CANVAS = Color(0xFF000000)
private val WELL = Color(0xFF17171B)
private val FG = Color(0xFFF3F3F5)
private val FG2 = Color(0xFFB6B6BF)
private val FG3 = Color(0xFF85858F)
private val FG4 = Color(0xFF55555E)
private val ACCENT = Color(0xFFC8F169)
private val LATE = Color(0xFFFF7A66)
private val TODAY = Color(0xFFFFC65C)   // waiting on you
private val CLAUDE = Color(0xFFB8A4FF)

private fun cp(c: Color) = ColorProvider(c)

private fun route(context: Context, hash: String): Intent =
    Intent(Intent.ACTION_VIEW, Uri.parse("magictodo://open#$hash")).setClass(context, MainActivity::class.java)
private fun capture(context: Context, action: String): Intent = Intent(action).setClass(context, CaptureActivity::class.java)

/** Capture, 4x1 (shrinks to 2x1): the bar opens the capture sheet (Add), the star opens it for Claude, the count opens Today. */
class CaptureWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Responsive(setOf(DpSize(110.dp, 40.dp), DpSize(250.dp, 40.dp)))

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val first = GlanceStore.model(context)
        provideContent {
            val tick by WidgetRefresh.ticks.collectAsState()
            val m by produceState(first, tick) { value = withContext(Dispatchers.IO) { GlanceStore.model(context) } }
            GlanceTheme { CaptureContent(context, m) }
        }
    }

    @Composable
    private fun CaptureContent(context: Context, m: WidgetModel) {
        val wide = LocalSize.current.width >= 200.dp
        Row(
            modifier = GlanceModifier.fillMaxSize().background(CANVAS).cornerRadius(20.dp).padding(horizontal = 6.dp, vertical = 5.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(
                modifier = GlanceModifier.defaultWeight().fillMaxHeight().background(WELL).cornerRadius(16.dp).padding(horizontal = 10.dp)
                    .clickable(actionStartActivity(capture(context, CaptureActivity.ACTION_ADD))),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Image(ImageProvider(R.drawable.ic_add), "Add a task", GlanceModifier.size(20.dp), colorFilter = ColorFilter.tint(cp(ACCENT)))
                if (wide) {
                    Spacer(GlanceModifier.width(8.dp))
                    Text("Add a task…", style = TextStyle(color = cp(FG3), fontSize = 15.sp), maxLines = 1)
                }
            }
            Spacer(GlanceModifier.width(4.dp))
            Box(
                GlanceModifier.size(36.dp).clickable(actionStartActivity(capture(context, CaptureActivity.ACTION_CLAUDE))),
                contentAlignment = Alignment.Center,
            ) { Text("✦", style = TextStyle(color = cp(CLAUDE), fontSize = 20.sp), maxLines = 1) }
            Box(
                GlanceModifier.padding(horizontal = 8.dp).fillMaxHeight().clickable(actionStartActivity(route(context, "/today"))),
                contentAlignment = Alignment.Center,
            ) { Text(m.countText, style = TextStyle(color = cp(if (m.dueCount > 0 || m.needsCount > 0) FG else FG3), fontSize = 14.sp, fontWeight = FontWeight.Medium), maxLines = 1) }
        }
    }
}

/** The saved view a Today widget is set to (WidgetViewActivity), or null for the plain Today list. */
internal suspend fun viewOf(context: Context, id: GlanceId): ViewRef? =
    runCatching { WidgetViews.get(context, GlanceAppWidgetManager(context).getAppWidgetId(id)) }.getOrNull()

/** Today, 4x3 (resizable, scrolls): "Today n · ✦ m" with + and the star, a row per thing; the circle ticks, the title
 *  opens it. Set to a saved view (long-press, settings), it shows that view's rows under the view's name instead. */
class TodayWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Responsive(setOf(DpSize(180.dp, 110.dp), DpSize(250.dp, 180.dp)))

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val first = GlanceStore.model(context, view = viewOf(context, id))
        provideContent {
            val tick by WidgetRefresh.ticks.collectAsState()
            val m by produceState(first, tick) { value = withContext(Dispatchers.IO) { GlanceStore.model(context, view = viewOf(context, id)) } }
            GlanceTheme { TodayContent(context, m) }
        }
    }

    @Composable
    private fun TodayContent(context: Context, m: WidgetModel) {
        Column(modifier = GlanceModifier.fillMaxSize().background(CANVAS).cornerRadius(20.dp).padding(top = 6.dp, bottom = 4.dp, start = 4.dp, end = 4.dp)) {
            Row(modifier = GlanceModifier.fillMaxWidth().padding(start = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(
                    m.headerText, style = TextStyle(color = cp(FG), fontSize = 15.sp, fontWeight = FontWeight.Bold), maxLines = 1,
                    modifier = GlanceModifier.defaultWeight().clickable(actionStartActivity(route(context, m.view?.let { ViewLinks.route(it) } ?: "/today"))).padding(vertical = 8.dp),
                )
                Box(GlanceModifier.size(40.dp).clickable(actionStartActivity(capture(context, CaptureActivity.ACTION_ADD))), contentAlignment = Alignment.Center) {
                    Image(ImageProvider(R.drawable.ic_add), "Add a task", GlanceModifier.size(22.dp), colorFilter = ColorFilter.tint(cp(ACCENT)))
                }
                Box(GlanceModifier.size(40.dp).clickable(actionStartActivity(capture(context, CaptureActivity.ACTION_CLAUDE))), contentAlignment = Alignment.Center) {
                    Text("✦", style = TextStyle(color = cp(CLAUDE), fontSize = 20.sp), maxLines = 1)
                }
            }
            if (m.empty) {
                Box(GlanceModifier.defaultWeight().fillMaxWidth(), contentAlignment = Alignment.Center) {
                    Text(if (m.footer?.startsWith("Can't") == true) "" else if (m.isView) "Nothing here" else "Nothing due", style = TextStyle(color = cp(FG3), fontSize = 14.sp))
                }
            } else {
                LazyColumn(modifier = GlanceModifier.defaultWeight().fillMaxWidth()) {
                    items(m.rows, itemId = { it.id.hashCode().toLong() }) { Row(context, it, m.view) }
                }
            }
            m.footer?.let {
                Text(
                    it, style = TextStyle(color = cp(if (it.startsWith("Can't")) LATE else FG4), fontSize = 11.sp), maxLines = 1,
                    modifier = GlanceModifier.fillMaxWidth().padding(end = 10.dp, top = 2.dp),
                )
            }
        }
    }

    @Composable
    private fun Row(context: Context, r: WidgetRow, view: ViewRef?) {
        val tickKey = ActionParameters.Key<String>("id")
        Row(modifier = GlanceModifier.fillMaxWidth().padding(vertical = 1.dp), verticalAlignment = Alignment.CenterVertically) {
            if (r.undo) {
                Box(GlanceModifier.size(44.dp).clickable(actionRunCallback<UndoCallback>(actionParametersOf(tickKey to r.id))), contentAlignment = Alignment.Center) {
                    Image(ImageProvider(R.drawable.ic_ring_done), "Done", GlanceModifier.size(22.dp), colorFilter = ColorFilter.tint(cp(FG4)))
                }
                Text(r.title, style = TextStyle(color = cp(FG4), fontSize = 14.sp), maxLines = 1, modifier = GlanceModifier.defaultWeight())
                Text(
                    "Undo", style = TextStyle(color = cp(ACCENT), fontSize = 14.sp, fontWeight = FontWeight.Medium), maxLines = 1,
                    modifier = GlanceModifier.clickable(actionRunCallback<UndoCallback>(actionParametersOf(tickKey to r.id))).padding(horizontal = 10.dp, vertical = 12.dp),
                )
            } else if (r.isNeeds) {
                Box(GlanceModifier.size(44.dp).clickable(actionStartActivity(route(context, "/claude/t/${r.id}"))), contentAlignment = Alignment.Center) {
                    Text("✦", style = TextStyle(color = cp(TODAY), fontSize = 18.sp), maxLines = 1)
                }
                Text(
                    r.title, style = TextStyle(color = cp(FG), fontSize = 14.sp), maxLines = 2,
                    modifier = GlanceModifier.defaultWeight().padding(vertical = 6.dp, horizontal = 0.dp).clickable(actionStartActivity(route(context, "/claude/t/${r.id}"))),
                )
                Spacer(GlanceModifier.width(8.dp))
            } else if (r.done) {   // a view of finished things: ticked already, the title opens it
                Box(GlanceModifier.size(44.dp), contentAlignment = Alignment.Center) {
                    Image(ImageProvider(R.drawable.ic_ring_done), "Done", GlanceModifier.size(22.dp), colorFilter = ColorFilter.tint(cp(FG4)))
                }
                Text(
                    r.title, style = TextStyle(color = cp(FG3), fontSize = 14.sp), maxLines = 2,
                    modifier = GlanceModifier.defaultWeight().padding(vertical = 6.dp).clickable(actionStartActivity(route(context, ViewLinks.taskRoute(view, r.id)))),
                )
                Spacer(GlanceModifier.width(8.dp))
            } else {
                Box(GlanceModifier.size(44.dp).clickable(actionRunCallback<TickCallback>(actionParametersOf(tickKey to r.id))), contentAlignment = Alignment.Center) {
                    Image(ImageProvider(R.drawable.ic_ring), "Mark done", GlanceModifier.size(22.dp), colorFilter = ColorFilter.tint(cp(if (r.lateDays > 0) LATE else FG3)))
                }
                Text(
                    r.title, style = TextStyle(color = cp(FG), fontSize = 14.sp), maxLines = 2,
                    modifier = GlanceModifier.defaultWeight().padding(vertical = 6.dp).clickable(actionStartActivity(route(context, ViewLinks.taskRoute(view, r.id)))),
                )
                r.latePill?.let {
                    Text(it, style = TextStyle(color = cp(LATE), fontSize = 12.sp, fontWeight = FontWeight.Medium), maxLines = 1, modifier = GlanceModifier.padding(horizontal = 8.dp))
                } ?: r.later?.let {
                    Text(it, style = TextStyle(color = cp(FG3), fontSize = 12.sp), maxLines = 1, modifier = GlanceModifier.padding(horizontal = 8.dp))
                } ?: Spacer(GlanceModifier.width(8.dp))
            }
        }
    }
}

private val ID = ActionParameters.Key<String>("id")

/** The circle: complete the task through the outbox at once (it is sent now, or when the server can be reached). */
class TickCallback : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val id = parameters[ID] ?: return
        withContext(Dispatchers.IO) {
            val now = System.currentTimeMillis()
            val view = viewOf(context, glanceId)?.takeIf { !it.isToday }?.name
            val dues = GlanceStore.dueRows(context, view)
            val row = dues.firstOrNull { it["id"] == id }
            // expect_due: a repeating task ticked elsewhere meanwhile is refused (409), never done twice.
            val due = row?.get("due") as? String
            val body = if (row?.get("repeat") != null && due != null) Json.obj("expect_due" to due) else "{}"
            val queued = Outboxes.get(context).enqueue("done", "POST", "/api/tasks/$id/done", body)
            GlanceStore.editTicks(context) { it.tick(id, now, queued.seq, row?.get("title") as? String ?: "", dues.indexOf(row).coerceAtLeast(0)) }
        }
        Sender.kick(context)
        WidgetRefresh.redraw(context)
        WidgetRefresh.enqueue(context, afterMs = com.magictodo.core.TickBook.UNDO_MS + 400)   // the greyed row leaves
    }
}

/** Undo within 5 s: take back the queued `done`, or send `undo` when it already went. */
class UndoCallback : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val id = parameters[ID] ?: return
        val plan = withContext(Dispatchers.IO) {
            val outbox = Outboxes.get(context)
            val now = System.currentTimeMillis()
            GlanceStore.editTicks(context) { book ->
                val seq = book.entry(id)?.opSeq
                val queued = seq != null && outbox.pending().any { it.seq == seq }
                val p = book.undo(id, now, queued)
                when (p) {
                    UndoPlan.CANCEL_QUEUED -> outbox.delete(seq!!)
                    UndoPlan.SEND_UNDO -> outbox.enqueue("undo", "POST", "/api/tasks/$id/undo", "{}")
                    UndoPlan.TOO_LATE -> {}
                }
                p
            }
        }
        if (plan == UndoPlan.SEND_UNDO) Sender.kick(context)
        WidgetRefresh.redraw(context)
        if (plan == UndoPlan.SEND_UNDO) WidgetRefresh.enqueue(context, afterMs = 1500)
    }
}

class CaptureWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = CaptureWidget()
    override fun onEnabled(context: Context) { super.onEnabled(context); WidgetRefresh.schedulePeriodic(context); WidgetRefresh.enqueue(context) }
    override fun onUpdate(context: Context, appWidgetManager: android.appwidget.AppWidgetManager, appWidgetIds: IntArray) {
        super.onUpdate(context, appWidgetManager, appWidgetIds); WidgetRefresh.schedulePeriodic(context); WidgetRefresh.enqueue(context)
    }
}

class TodayWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = TodayWidget()
    override fun onDeleted(context: Context, appWidgetIds: IntArray) { super.onDeleted(context, appWidgetIds); WidgetViews.forget(context, appWidgetIds) }
    override fun onEnabled(context: Context) { super.onEnabled(context); WidgetRefresh.schedulePeriodic(context); WidgetRefresh.enqueue(context) }
    override fun onUpdate(context: Context, appWidgetManager: android.appwidget.AppWidgetManager, appWidgetIds: IntArray) {
        super.onUpdate(context, appWidgetManager, appWidgetIds); WidgetRefresh.schedulePeriodic(context); WidgetRefresh.enqueue(context)
    }
}
