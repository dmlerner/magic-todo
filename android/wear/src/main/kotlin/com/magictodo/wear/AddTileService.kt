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
import androidx.wear.protolayout.LayoutElementBuilders.Text
import androidx.wear.protolayout.ModifiersBuilders
import androidx.wear.protolayout.ResourceBuilders
import androidx.wear.protolayout.TimelineBuilders
import androidx.wear.tiles.RequestBuilders
import androidx.wear.tiles.TileBuilders
import androidx.wear.tiles.TileService
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture

/**
 * The tile: the top two thirds is one button, "+ Speak" (starts the capture). The bottom line is "To-do",
 * or "N due" once the list on the wrist fills the count (a later ticket).
 */
class AddTileService : TileService() {
    override fun onTileRequest(requestParams: RequestBuilders.TileRequest): ListenableFuture<TileBuilders.Tile> {
        val h = requestParams.deviceConfiguration.screenHeightDp.toFloat().takeIf { it > 0 } ?: 213f
        val model = WatchSettings(this).model()
        val line = model.tileLine + (model.age?.let { " · old" } ?: "")
        val list = ActionBuilders.LaunchAction.Builder().setAndroidActivity(
            ActionBuilders.AndroidActivity.Builder().setPackageName(packageName).setClassName(ListActivity::class.java.name).build(),
        ).build()
        val speak = ActionBuilders.LaunchAction.Builder().setAndroidActivity(
            ActionBuilders.AndroidActivity.Builder().setPackageName(packageName).setClassName(CaptureActivity::class.java.name).build(),
        ).build()
        val talk = ActionBuilders.LaunchAction.Builder().setAndroidActivity(
            ActionBuilders.AndroidActivity.Builder().setPackageName(packageName).setClassName(ChatActivity::class.java.name)
                .addKeyToExtraMapping("talk", ActionBuilders.booleanExtra(true)).build(),
        ).build()
        val button = Box.Builder()
            .setWidth(pdp(150f)).setHeight(pdp(h * 0.52f))
            .setHorizontalAlignment(LayoutElementBuilders.HORIZONTAL_ALIGN_CENTER)
            .setVerticalAlignment(LayoutElementBuilders.VERTICAL_ALIGN_CENTER)
            .setModifiers(
                ModifiersBuilders.Modifiers.Builder()
                    .fresh().setClickable(ModifiersBuilders.Clickable.Builder().setId("speak").setOnClick(speak).build())
                    .setBackground(
                        ModifiersBuilders.Background.Builder()
                            .setColor(argb(0xFFB8E986.toInt()))
                            .setCorner(ModifiersBuilders.Corner.Builder().setRadius(pdp(h * 0.26f)).build())
                            .build(),
                    ).build(),
            )
            .addContent(text("+ Speak", 26f, 0xFF000000.toInt(), bold = true))
            .build()
        val root = Box.Builder()
            .setWidth(expand()).setHeight(expand())
            .setHorizontalAlignment(LayoutElementBuilders.HORIZONTAL_ALIGN_CENTER)
            .setVerticalAlignment(LayoutElementBuilders.VERTICAL_ALIGN_CENTER)
            .addContent(
                Column.Builder()
                    .setHorizontalAlignment(LayoutElementBuilders.HORIZONTAL_ALIGN_CENTER)
                    .addContent(button)
                    .addContent(LayoutElementBuilders.Spacer.Builder().setHeight(pdp(10f)).build())
                    .addContent(
                        LayoutElementBuilders.Row.Builder()
                            .setVerticalAlignment(LayoutElementBuilders.VERTICAL_ALIGN_CENTER)
                            .addContent(
                                Box.Builder()
                                    .setModifiers(ModifiersBuilders.Modifiers.Builder()
                                        .fresh().setClickable(ModifiersBuilders.Clickable.Builder().setId("talk").setOnClick(talk).build())
                                        .setBackground(ModifiersBuilders.Background.Builder().setColor(argb(0xFF252525.toInt()))
                                            .setCorner(ModifiersBuilders.Corner.Builder().setRadius(pdp(14f)).build()).build())
                                        .setPadding(ModifiersBuilders.Padding.Builder().setAll(pdp(6f)).build()).build())
                                    .addContent(text("Talk", 15f, 0xFFFFFFFF.toInt(), bold = true))
                                    .build(),
                            )
                            .addContent(LayoutElementBuilders.Spacer.Builder().setWidth(pdp(8f)).build())
                            .addContent(
                                Box.Builder()
                                    .setModifiers(ModifiersBuilders.Modifiers.Builder()
                                        .fresh().setClickable(ModifiersBuilders.Clickable.Builder().setId("list").setOnClick(list).build())
                                        .setPadding(ModifiersBuilders.Padding.Builder().setAll(pdp(6f)).build()).build())
                                    .addContent(text(line, 15f, if (model.needsCount > 0) 0xFFFFB74D.toInt() else 0xFFB0B0B0.toInt()))
                                    .build(),
                            )
                            .build(),
                    )
                    .build(),
            ).build()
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

    private fun text(s: String, size: Float, color: Int, bold: Boolean = false) = Text.Builder()
        .setText(s).setMaxLines(1)
        .setFontStyle(
            FontStyle.Builder().setSize(sp(size)).setColor(argb(color))
                .apply { if (bold) setWeight(LayoutElementBuilders.FONT_WEIGHT_BOLD) }.build(),
        ).build()

    private companion object { const val RES = "2" }
}

private val tileFetch = java.util.concurrent.atomic.AtomicLong(System.nanoTime())

/**
 * Give a tapped element a new identity on every tile fetch (todo yszp). The tile renderer only rebuilds the views
 * whose layout changed; a tapped button the watch's open/return animation left hidden was being kept as is, so
 * the "+ Speak" button stayed invisible and dead until the tile was drawn from scratch. Invisible tag data in the
 * element's metadata changes its fingerprint, so each fetch builds a fresh, visible view.
 */
internal fun ModifiersBuilders.Modifiers.Builder.fresh(): ModifiersBuilders.Modifiers.Builder = setMetadata(
    ModifiersBuilders.ElementMetadata.Builder()
        .setTagData(java.nio.ByteBuffer.allocate(8).putLong(tileFetch.incrementAndGet()).array()).build(),
)
