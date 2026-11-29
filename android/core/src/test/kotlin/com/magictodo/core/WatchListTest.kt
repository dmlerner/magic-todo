package com.magictodo.core

import com.google.common.truth.Truth.assertThat
import org.junit.Test

class WatchListTest {
    private val now = 1_800_000_000_000L

    private fun glance(due: Int = 3, needs: Int = 1, fin: Int = 2, running: Int = 1): String {
        fun q(s: String) = Json.str(s)
        val d = (0 until due).joinToString(",") { """{"id":"d$it","title":${q("Task $it")},"due":"2026-11-1${it % 10}","late_days":${it % 3},"repeat":${if (it == 1) "\"3w\"" else "null"},"list":"home","context":null}""" }
        val n = (0 until needs).joinToString(",") { """{"id":"n$it","title":"Job $it","question":"## Which one?\n\nA or B ${"x".repeat(400)}","asked":"2026-11-13T10:00:00Z"}""" }
        val f = (0 until fin).joinToString(",") { """{"id":"f$it","title":"Done job $it","outcome":"ok","first_line":"All good","finished":"2026-11-13T09:00:00Z"}""" }
        return """{"today":"2026-11-13","due":[$d],"needs_you":[$n],"running":$running,"queued":0,"finished_unread":[$f],"questions":4,"text":""}"""
    }

    private fun compact(g: String, fetched: Long = now) = WatchGlance.compact(g, fetched)!!

    @Test fun compactCapsTheListsAndKeepsTheCounts() {
        val c = compact(glance(due = 30, needs = 8, fin = 9))
        val m = WatchListModel.build(c, now)
        assertThat(m.rows.count { it.kind == WatchRowKind.DUE }).isEqualTo(15)
        assertThat(m.rows.count { it.kind == WatchRowKind.NEEDS }).isEqualTo(5)
        assertThat(m.dueCount).isEqualTo(30)
        assertThat(m.finishedCount).isEqualTo(9)
        assertThat(m.finished).hasSize(5)
        assertThat(c.length).isLessThan(8_000)
    }

    @Test fun needsFirstThenDueThenFooter() {
        val m = WatchListModel.build(compact(glance()), now)
        assertThat(m.rows.map { it.kind }).containsExactly(
            WatchRowKind.NEEDS, WatchRowKind.DUE, WatchRowKind.DUE, WatchRowKind.DUE, WatchRowKind.FOOTER,
        ).inOrder()
        assertThat(m.rows.last().title).isEqualTo("✦ 1 running · 2 finished")
        assertThat(m.rows[0].detail.length).isAtMost(WatchGlance.QUESTION_MAX)
        assertThat(m.rows[0].detail).doesNotContain("\n")
        assertThat(m.rows[2].repeats).isTrue()
        assertThat(m.tileLine).isEqualTo("3 due · ✦ 1")
        assertThat(m.complicationNumber).isEqualTo(3)
    }

    @Test fun thisWeekFollowsDueUncountedWithItsDay() {
        val week = (0 until 10).joinToString(",") { """{"id":"w$it","title":"Later $it","due":"2026-11-1${(it % 3) + 4}","late_days":0,"repeat":null}""" }
        val g = glance(due = 2, needs = 0, fin = 0, running = 0).dropLast(1) + ""","week":{"name":"This week","rows":[$week]}}"""
        val c = compact(g)
        val m = WatchListModel.build(c, now, hiddenIds = setOf("w1"))
        val later = m.rows.filter { it.section != null }
        assertThat(later).hasSize(WatchGlance.MAX_WEEK - 1)   // capped at 8 on the way over, w1 ticked
        assertThat(later.map { it.section }.toSet()).containsExactly("This week")
        assertThat(later.first().dayPill).isEqualTo("Sat")      // 2026-11-14
        assertThat(later.first().latePill).isNull()
        assertThat(m.rows.take(2).map { it.section }).containsExactly(null, null)
        assertThat(m.dueCount).isEqualTo(2)
        // an overdue week row (upkeep, left out of DUE) shows how late it is, not the weekday it was due (todo f4k8)
        val late = glance(due = 0, needs = 0, fin = 0, running = 0).dropLast(1) +
            ""","week":{"name":"This week","rows":[{"id":"u1","title":"Wash mask","due":"2026-11-11","late_days":16,"repeat":{"every":"1w"}}]}}"""
        val u = WatchListModel.build(compact(late), now).rows.single { it.section != null }
        assertThat(u.latePill).isEqualTo("16d")
        assertThat(u.dayPill).isNull()
        // an older phone's glance (no week) still parses
        assertThat(WatchListModel.build(compact(glance()), now).rows.none { it.section != null }).isTrue()
    }

    @Test fun emptyListsHaveNoFooterAndAPlainTileLine() {
        val m = WatchListModel.build(compact(glance(due = 0, needs = 0, fin = 0, running = 0)), now)
        assertThat(m.rows).isEmpty()
        assertThat(m.tileLine).isEqualTo("0 due")
        assertThat(WatchListModel.build(null, now).tileLine).isEqualTo("To-do")
    }

    @Test fun ageShowsOnlyAfterThirtyMinutes() {
        val min = 60_000L
        assertThat(WatchListModel.build(compact(glance()), now + 29 * min).age).isNull()
        assertThat(WatchListModel.build(compact(glance()), now + 31 * min).age).startsWith("updated ")
    }

    @Test fun tickedRowsAreHiddenOrShowUndo() {
        val c = compact(glance())
        val hidden = WatchListModel.build(c, now, hiddenIds = setOf("d0"))
        assertThat(hidden.rows.map { it.id }).doesNotContain("d0")
        assertThat(hidden.dueCount).isEqualTo(2)
        val undo = WatchListModel.build(c, now, hiddenIds = setOf("d0"), undoIds = setOf("d0"))
        assertThat(undo.rows.first { it.id == "d0" }.undo).isTrue()
        assertThat(undo.dueCount).isEqualTo(2)
    }

    // ---- the op queue

    @Test fun doneThenUndoWithinFourSecondsSendsNothing() {
        val q = WatchOpQueue()
        q.tick("a", now, null)
        assertThat(q.due(now + 3_999)).isEmpty()
        assertThat(q.undo("a", now + 3_999)).isTrue()
        assertThat(q.due(now + 10_000)).isEmpty()
        assertThat(q.hidden(0)).isEmpty()
    }

    @Test fun doneIsSentOnceAfterFourSeconds() {
        val q = WatchOpQueue()
        q.tick("a", now, "2026-11-10")
        assertThat(q.undoOn(now + 1000)).containsExactly("a")
        val ops = q.due(now + 4_000)
        assertThat(ops).hasSize(1)
        assertThat(ops[0].path).isEqualTo("/api/tasks/a/done")
        assertThat(ops[0].body).isEqualTo("""{"expect_due":"2026-11-10"}""")
        assertThat(q.due(now + 9_000)).isEmpty()
        assertThat(q.undo("a", now + 4_500)).isFalse()   // too late: the row is gone, History undoes it
        assertThat(q.hidden(now)).containsExactly("a")   // until a glance fetched after the send
        assertThat(q.hidden(now + 5_000)).isEmpty()
    }

    @Test fun leavingTheScreenSendsEverythingHeldInOrder() {
        val q = WatchOpQueue()
        q.tick("a", now, null); q.tick("b", now + 1000, null)
        assertThat(q.due(now + 1500, all = true).map { it.id }).containsExactly("a", "b").inOrder()
    }

    @Test fun theQueueSurvivesARestart() {
        val q = WatchOpQueue()
        q.tick("a", now, null, op = "op1"); q.tick("b", now, "2026-11-10", op = "op2")
        q.due(now + 4_000).let { assertThat(it).hasSize(2) }
        q.tick("c", now + 5_000, null, op = "op3")
        val r = WatchOpQueue.decode(q.encode())
        assertThat(r.nextDeadline()).isEqualTo(now + 9_000)
        assertThat(r.hidden(0)).containsExactly("a", "b", "c")
        assertThat(r.due(now + 9_000).single().op).isEqualTo("op3")
    }

    @Test fun opsMapToTheServerCalls() {
        assertThat(WatchOp.make("snooze", "x").let { it.path to it.body }).isEqualTo("/api/tasks/x/snooze" to """{"until":"tomorrow"}""")
        assertThat(WatchOp.make("reply", "x", "use  B ").let { it.path to it.body }).isEqualTo("/api/tasks/x/reply" to """{"text":"use  B"}""")
        assertThat(WatchOp.make("seen", "x").path).isEqualTo("/api/tasks/x/seen")
        assertThat(WatchOp.make("undo", "x").path).isEqualTo("/api/tasks/x/undo")
        assertThat(WatchOp.opOf("/ops/abc")).isEqualTo("abc")
        assertThat(WatchOp.opOf("/captures/abc")).isNull()
    }

    private val chatGlance = """{"due":[],"needs_you":[],"running":0,"finished_unread":[],"chats":[
        {"id":"e87r","title":"Plan the trip","running":true,"turns":[{"w":"d","t":"hi"},{"w":"c","t":"line one\nline two"}]},
        {"id":"c2","title":"B","running":false,"turns":[]},{"id":"c3","title":"C","turns":[]},{"id":"c4","title":"D"},{"id":"c5","title":"E"}]}"""

    @Test fun chatOpMapsToANewChat() {
        val o = WatchOp.make("chat", "", " what is up ")
        assertThat(o.path to o.body).isEqualTo("/api/chats" to """{"text":"what is up"}""")
        assertThat(WatchOp.KINDS).contains("chat")
    }

    @Test fun glanceChatsSurviveCompactAndParse() {
        val chats = WatchChats.parse(WatchGlance.compact(chatGlance, now))
        assertThat(chats.map { it.id }).containsExactly("e87r", "c2", "c3", "c4").inOrder()
        assertThat(chats[0].running).isTrue()
        assertThat(chats[0].turns).containsExactly(WatchTurn(true, "hi"), WatchTurn(false, "line one\nline two")).inOrder()
        assertThat(chats[0].preview).isEqualTo("line one line two")
        assertThat(chats[1].running).isFalse()
        assertThat(WatchChats.parse(null)).isEmpty()
        assertThat(WatchChats.parse("""{"due":[]}""")).isEmpty()
    }

    @Test fun longTurnsAreClippedAndOnlyTheLastSixKept() {
        val turns = (1..9).joinToString(",") { """{"w":"c","t":"${if (it == 9) "x".repeat(900) else "m$it"}"}""" }
        val c = WatchChats.parse(WatchGlance.compact("""{"chats":[{"id":"a","title":"T","running":false,"turns":[$turns]}]}""", now)).single()
        assertThat(c.turns).hasSize(6)
        assertThat(c.turns.first().text).isEqualTo("m4")
        assertThat(c.turns.last().text.length).isEqualTo(WatchGlance.TURN_MAX)
    }

    @Test fun aSentReplyShowsUntilTheGlanceHasIt() {
        val c = WatchChat("a", "T", false, listOf(WatchTurn(true, "yes"), WatchTurn(false, "ok?")))
        val p = WatchChats.pendingFor(c, " yes ", now)
        val shown = WatchChats.withPending(c, p, now + 1000)
        assertThat(shown.turns.last()).isEqualTo(WatchTurn(true, "yes"))
        assertThat(shown.running).isTrue()
        val later = c.copy(turns = c.turns + WatchTurn(true, "yes"))
        assertThat(WatchChats.isPending(later, p, now + 1000)).isFalse()
        assertThat(WatchChats.withPending(later, p, now + 1000)).isEqualTo(later)
        assertThat(WatchChats.isPending(c, p, now + WatchChats.PENDING_MAX_MS + 1)).isFalse()
        assertThat(WatchChats.lastClaude(c)).isEqualTo("ok?")
        assertThat(WatchChats.lastClaude(later)).isNull()
    }
}
