package com.magictodo.wear

import androidx.wear.protolayout.ActionBuilders
import androidx.wear.protolayout.ColorBuilders.argb
import androidx.wear.protolayout.DimensionBuilders.dp as pdp
import androidx.wear.protolayout.DimensionBuilders.expand
import androidx.wear.protolayout.DimensionBuilders.sp
import androidx.wear.protolayout.LayoutElementBuilders
import androidx.wear.protolayout.LayoutElementBuilders.Box
import androidx.wear.protolayout.LayoutElementBuilders.Column
import androidx.wear.protolayout.LayoutElementBuilders.FontStyle
import androidx.wear.protolayout.LayoutElementBuilders.LayoutElement
import androidx.wear.protolayout.LayoutElementBuilders.Text
import androidx.wear.protolayout.ModifiersBuilders
import androidx.wear.protolayout.ResourceBuilders
import androidx.wear.protolayout.TimelineBuilders
import androidx.wear.tiles.RequestBuilders
import androidx.wear.tiles.TileBuilders
import androidx.wear.tiles.TileService
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import com.magictodo.core.WatchChats

/**
 * The "Chat with Claude" tile (todo wadh): the newest open chat (its title and last message; tap it to open the
 * thread), a big Talk button (tap-to-talk, a new chat, the walkie-talkie), Type (the keyboard, a new chat) and
 * Chats (the list). Drawn from the glance's `chats`, so it works with the phone away; redrawn when a glance lands.
 * The answer is spoken or only written as the "Chat answers" setting says (ChatActivity, AnswerMode).
 */
class ChatTileService : TileService() {
    override fun onTileRequest(requestParams: RequestBuilders.TileRequest): ListenableFuture<TileBuilders.Tile> {
        val h = requestParams.deviceConfiguration.screenHeightDp.toFloat().takeIf { it > 0 } ?: 213f
        val w = requestParams.deviceConfiguration.screenWidthDp.toFloat().takeIf { it > 0 } ?: h
        val chat = WatchChats.parse(WatchSettings(this).glance).firstOrNull()

        val col = Column.Builder().setHorizontalAlignment(LayoutElementBuilders.HORIZONTAL_ALIGN_CENTER)
        if (chat == null) {
            col.addContent(clickable(text("Chat with Claude", 15f, TEXT, bold = true), "chats", open()))
            col.addContent(spacer(4f))
            col.addContent(text("No open chats", 12f, DIM))
        } else {
            val last = chat.turns.lastOrNull()
            val line = when {
                chat.running -> "✦ Claude is answering…"
                last == null -> "No messages yet"
                else -> (if (last.alex) "You: " else "") + last.text.replace(Regex("\\s+"), " ").trim().let { if (it.length > 110) it.take(109).trimEnd() + "…" else it }
            }
            val body = Column.Builder().setHorizontalAlignment(LayoutElementBuilders.HORIZONTAL_ALIGN_CENTER)
                .addContent(text(chat.title.ifEmpty { "Chat" }, 13f, TEXT, bold = true))
                .addContent(text(line, 12f, if (chat.running) AMBER else DIM, lines = 3))
                .build()
            col.addContent(clickable(Box.Builder().setWidth(pdp(w * 0.74f)).addContent(body).build(), "thread", open("chat_id" to chat.id)))
        }
        col.addContent(spacer(8f))
        col.addContent(
            Box.Builder().setWidth(pdp(w * 0.56f)).setHeight(pdp(h * 0.2f))
                .setHorizontalAlignment(LayoutElementBuilders.HORIZONTAL_ALIGN_CENTER)
                .setVerticalAlignment(LayoutElementBuilders.VERTICAL_ALIGN_CENTER)
                .setModifiers(
                    ModifiersBuilders.Modifiers.Builder()
                        .fresh().setClickable(ModifiersBuilders.Clickable.Builder().setId("talk").setOnClick(open("talk" to true)).build())
                        .setBackground(ModifiersBuilders.Background.Builder().setColor(argb(LIME))
                            .setCorner(ModifiersBuilders.Corner.Builder().setRadius(pdp(h * 0.1f)).build()).build())
                        .build(),
                )
                .addContent(text("🎙 Talk", 20f, 0xFF000000.toInt(), bold = true))
                .build(),
        )
        col.addContent(spacer(8f))
        col.addContent(
            LayoutElementBuilders.Row.Builder().setVerticalAlignment(LayoutElementBuilders.VERTICAL_ALIGN_CENTER)
                .addContent(chip("Type", "type", open("type" to true)))
                .addContent(LayoutElementBuilders.Spacer.Builder().setWidth(pdp(8f)).build())
                .addContent(chip("Chats", "chats2", open()))
                .build(),
        )
        val root = Box.Builder().setWidth(expand()).setHeight(expand())
            .setHorizontalAlignment(LayoutElementBuilders.HORIZONTAL_ALIGN_CENTER)
            .setVerticalAlignment(LayoutElementBuilders.VERTICAL_ALIGN_CENTER)
            .addContent(col.build()).build()
        return Futures.immediateFuture(
            TileBuilders.Tile.Builder()
                .setResourcesVersion(RES)
                .setFreshnessIntervalMillis(15 * 60_000L)
                .setTileTimeline(TimelineBuilders.Timeline.fromLayoutElement(root))
                .build(),
        )
    }

    override fun onTileResourcesRequest(requestParams: RequestBuilders.ResourcesRequest): ListenableFuture<ResourceBuilders.Resources> =
        Futures.immediateFuture(ResourceBuilders.Resources.Builder().setVersion(RES).build())

    /** Open ChatActivity with these extras (a string or a boolean each). */
    private fun open(vararg extras: Pair<String, Any>): ActionBuilders.LaunchAction {
        val a = ActionBuilders.AndroidActivity.Builder().setPackageName(packageName).setClassName(ChatActivity::class.java.name)
        for ((k, v) in extras) when (v) {
            is Boolean -> a.addKeyToExtraMapping(k, ActionBuilders.booleanExtra(v))
            else -> a.addKeyToExtraMapping(k, ActionBuilders.stringExtra(v.toString()))
        }
        return ActionBuilders.LaunchAction.Builder().setAndroidActivity(a.build()).build()
    }

    private fun clickable(e: LayoutElement, id: String, action: ActionBuilders.LaunchAction): LayoutElement = Box.Builder()
        .setModifiers(ModifiersBuilders.Modifiers.Builder()
            .fresh().setClickable(ModifiersBuilders.Clickable.Builder().setId(id).setOnClick(action).build())
            .setPadding(ModifiersBuilders.Padding.Builder().setAll(pdp(2f)).build()).build())
        .addContent(e).build()

    private fun chip(label: String, id: String, action: ActionBuilders.LaunchAction): LayoutElement = Box.Builder()
        .setModifiers(ModifiersBuilders.Modifiers.Builder()
            .fresh().setClickable(ModifiersBuilders.Clickable.Builder().setId(id).setOnClick(action).build())
            .setBackground(ModifiersBuilders.Background.Builder().setColor(argb(CHIP))
                .setCorner(ModifiersBuilders.Corner.Builder().setRadius(pdp(14f)).build()).build())
            .setPadding(ModifiersBuilders.Padding.Builder().setStart(pdp(12f)).setEnd(pdp(12f)).setTop(pdp(6f)).setBottom(pdp(6f)).build()).build())
        .addContent(text(label, 14f, TEXT, bold = true))
        .build()

    private fun spacer(hDp: Float) = LayoutElementBuilders.Spacer.Builder().setHeight(pdp(hDp)).build()

    private fun text(s: String, size: Float, color: Int, bold: Boolean = false, lines: Int = 1) = Text.Builder()
        .setText(s).setMaxLines(lines)
        .setMultilineAlignment(LayoutElementBuilders.TEXT_ALIGN_CENTER)
        .setOverflow(LayoutElementBuilders.TEXT_OVERFLOW_ELLIPSIZE_END)
        .setFontStyle(
            FontStyle.Builder().setSize(sp(size)).setColor(argb(color))
                .apply { if (bold) setWeight(LayoutElementBuilders.FONT_WEIGHT_BOLD) }.build(),
        ).build()

    private companion object {
        const val RES = "1"
        const val TEXT = 0xFFFFFFFF.toInt()
        const val DIM = 0xFFB0B0B0.toInt()
        const val AMBER = 0xFFFFB74D.toInt()
        const val LIME = 0xFFB8E986.toInt()
        const val CHIP = 0xFF252525.toInt()
    }
}
