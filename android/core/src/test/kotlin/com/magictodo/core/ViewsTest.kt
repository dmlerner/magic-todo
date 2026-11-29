package com.magictodo.core

import com.google.common.truth.Truth.assertThat
import org.junit.Test
import java.time.ZoneOffset

class ViewsTest {
    private val week = ViewRef("This week", null, "week", false, "who:me")
    private val car = ViewRef("Car", null, "list", false, "#car")
    private val today = ViewRef("Today", "today", "list", true, "")

    @Test fun routesFollowTheWebApp() {
        assertThat(ViewLinks.route(week)).isEqualTo("/cal?q=who%3Ame&v=week&view=This+week")
        assertThat(ViewLinks.route(car)).isEqualTo("/all?q=%23car&view=Car")
        assertThat(ViewLinks.route(ViewRef("All", null, "list", false, ""))).isEqualTo("/all?view=All")
        assertThat(ViewLinks.route(today)).isEqualTo("/today")
        assertThat(ViewLinks.route(ViewRef("Claude", "claude", "list", true, "who:claude"))).isEqualTo("/claude")
        // every route is one the app's deep-link check lets through
        for (v in listOf(week, car, today)) assertThat(Routes.hash(null, ViewLinks.route(v))).isNotNull()
    }

    @Test fun taskRouteSitsUnderTheViewsScreen() {
        assertThat(ViewLinks.taskRoute(null, "ab12")).isEqualTo("/today/t/ab12")
        assertThat(ViewLinks.taskRoute(car, "ab12")).isEqualTo("/all/t/ab12?q=%23car&view=Car")
    }

    @Test fun shortcutsAreOwnPinnedViewsThenToday() {
        val more = (1..5).map { ViewRef("V$it", null, "list", false, "") }
        val s = ViewLinks.shortcuts(listOf(today, ViewRef("Tasks", "tasks", "list", true, "")) + more)
        assertThat(s.map { it.name }).containsExactly("V1", "V2", "V3", "Today").inOrder()
        assertThat(ViewLinks.shortcuts(emptyList()).map { it.name }).containsExactly("Today")
    }

    @Test fun parseGlanceAndApiViews() {
        val g = """{"views":[{"name":"Today","slug":"today","layout":"list","builtin":true,"query":""},
            {"name":"This week","slug":null,"layout":"week","builtin":false,"query":"who:me"}]}"""
        assertThat(ViewLinks.parse(g)).containsExactly(today, week).inOrder()
        val api = """{"views":[{"name":"Car","slug":"","layout":"list","builtin":false,"query":"#car","pinned":false},
            {"name":"This week","slug":"","layout":"week","builtin":false,"query":"who:me","pinned":true}]}"""
        assertThat(ViewLinks.parse(api, pinnedOnly = true)).containsExactly(week)
        assertThat(ViewLinks.parse(api)).hasSize(2)
        assertThat(ViewLinks.parse("not json")).isEmpty()
    }

    @Test fun aViewWidgetShowsItsRowsOnlyAndMarksDone() {
        val json = """{"today":"2026-11-13","view":{"name":"This week"},"needs_you":[{"id":"n0","title":"Job","question":"q","asked":null}],
            "due":[{"id":"a","title":"Fri","due":"2026-11-14","late_days":0,"repeat":null},
                   {"id":"b","title":"Swept","due":"2026-11-12","late_days":1,"repeat":null,"done":true}]}"""
        val now = 1_800_000_000_000L
        val m = WidgetModel.build(json, now, false, now, TickBook(), emptySet(), ZoneOffset.UTC, view = week)
        assertThat(m.rows.map { it.id }).containsExactly("a", "b").inOrder()
        assertThat(m.rows[1].done).isTrue()
        assertThat(m.dueCount).isEqualTo(1)
        assertThat(m.headerText).isEqualTo("This week 1")
        assertThat(m.rows[0].later).isEqualTo("Sat")      // 2026-11-14, the day after the glance's today
        assertThat(WidgetModel.laterLabel("2026-12-03", "2026-11-13")).isEqualTo("Dec 3")
        assertThat(WidgetModel.laterLabel("2026-11-13", "2026-11-13")).isNull()
        // Today chosen as the view is the plain list, needs first
        val t = WidgetModel.build(json, now, false, now, TickBook(), emptySet(), ZoneOffset.UTC, view = today)
        assertThat(t.rows.first().isNeeds).isTrue()
        assertThat(t.headerText).isEqualTo("Today 1 · ✦ 1")
    }
}
