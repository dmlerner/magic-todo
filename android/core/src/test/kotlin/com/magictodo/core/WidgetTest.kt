package com.magictodo.core

import com.google.common.truth.Truth.assertThat
import org.junit.Test
import java.time.ZoneOffset

class WidgetTest {
    private val now = 1_800_000_000_000L
    private val utc = ZoneOffset.UTC

    private fun glance(due: List<String> = emptyList(), needs: List<String> = emptyList()): String {
        val d = due.mapIndexed { i, t -> """{"id":"d$i","title":${Json.str(t)},"due":"2026-11-1${i % 10}","late_days":$i,"repeat":${if (i == 1) """{"every":"1w"}""" else "null"},"list":null,"context":null}""" }
        val n = needs.mapIndexed { i, t -> """{"id":"n$i","title":${Json.str(t)},"question":"q","asked":"2026-11-13T10:00:00Z"}""" }
        return """{"today":"2026-11-13","due":[${d.joinToString(",")}],"needs_you":[${n.joinToString(",")}],"running":0,"queued":0,"finished_unread":[],"questions":0,"text":""}"""
    }

    private fun build(json: String?, fetched: Long = now, failed: Boolean = false, ticks: TickBook = TickBook(), pending: Set<String> = emptySet(), at: Long = now) =
        WidgetModel.build(json, fetched, failed, at, ticks, pending, utc)

    @Test fun needsYouComesFirstThenDueInServerOrder() {
        val m = build(glance(listOf("Overdue", "Today one", "Today two"), listOf("Ynab re-auth")))
        assertThat(m.rows.map { it.id }).containsExactly("n0", "d0", "d1", "d2").inOrder()
        assertThat(m.rows[0].isNeeds).isTrue()
        assertThat(m.rows[0].latePill).isNull()
        assertThat(m.rows[3].latePill).isEqualTo("2d")
        assertThat(m.rows[1].latePill).isNull()   // late_days 0
        assertThat(m.rows[2].repeats).isTrue()
    }

    @Test fun countsAndTexts() {
        val m = build(glance(listOf("a", "b", "c"), listOf("x", "y")))
        assertThat(m.dueCount).isEqualTo(3)
        assertThat(m.needsCount).isEqualTo(2)
        assertThat(m.countText).isEqualTo("3 · ✦2")
        assertThat(m.headerText).isEqualTo("Today 3 · ✦ 2")
        assertThat(build(glance(listOf("a"))).countText).isEqualTo("1")
        assertThat(build(glance(emptyList(), listOf("x"))).countText).isEqualTo("✦1")
        assertThat(build(glance()).countText).isEqualTo("0")
        assertThat(build(glance()).empty).isTrue()
    }

    @Test fun longTitlesAreClippedAndWhitespaceCollapsed() {
        val m = build(glance(listOf("word ".repeat(80) + "\n tail")))
        assertThat(m.rows[0].title.length).isAtMost(WidgetModel.TITLE_MAX)
        assertThat(m.rows[0].title).endsWith("…")
        assertThat(m.rows[0].title).doesNotContain("\n")
    }

    @Test fun thirtyDueAreAllKept() {
        val m = build(glance((1..30).map { "Task $it" }))
        assertThat(m.rows).hasSize(30)
        assertThat(m.dueCount).isEqualTo(30)
    }

    @Test fun footerAgeAndUnreachable() {
        val min = 60_000L
        assertThat(build(glance(), fetched = now - 29 * min).footer).isNull()
        // 14:05 UTC: the footer names the clock time of the data once it is older than 30 minutes
        val fetched = java.time.OffsetDateTime.parse("2026-11-13T14:05:00Z").toInstant().toEpochMilli()
        assertThat(build(glance(), fetched = fetched, at = fetched + 31 * min).footer).isEqualTo("updated 14:05")
        // a failed refresh alone says nothing while the data is under two hours old
        assertThat(build(glance(), fetched = now - 90 * min, failed = true).footer).startsWith("updated")
        assertThat(build(glance(), fetched = now - 121 * min, failed = true).footer).isEqualTo("Can't reach the list")
        // old data and the last refresh worked: still just the age
        assertThat(build(glance(), fetched = now - 300 * min, failed = false).footer).startsWith("updated")
        // nothing cached and the first fetch failed
        assertThat(build(null, fetched = 0, failed = true).footer).isEqualTo("Can't reach the list")
    }

    @Test fun badJsonDoesNotThrow() {
        val m = build("not json")
        assertThat(m.rows).isEmpty()
    }

    // ---- tick then undo

    @Test fun tickShowsUndoForFiveSecondsThenHidesTheRowUntilANewerGlance() {
        val book = TickBook()
        book.tick("d0", now, 7)
        val g = glance(listOf("Vacuum", "Dust"))
        val during = build(g, fetched = now - 1000, ticks = book, at = now + 4_999)
        assertThat(during.rows.first { it.id == "d0" }.undo).isTrue()
        assertThat(during.dueCount).isEqualTo(1)   // the ticked one no longer counts
        val after = build(g, fetched = now - 1000, ticks = book, at = now + 5_000)
        assertThat(after.rows.map { it.id }).containsExactly("d1")
        // a glance newer than the tick that still has it (server refused): it is back
        val refused = build(g, fetched = now + 6_000, ticks = book, at = now + 7_000)
        assertThat(refused.rows.map { it.id }).containsExactly("d0", "d1")
        // ... unless its done is still queued in the outbox
        val queued = build(g, fetched = now + 6_000, ticks = book, pending = setOf("d0"), at = now + 7_000)
        assertThat(queued.rows.map { it.id }).containsExactly("d1")
    }

    @Test fun aRowTheServerAlreadyCompletedStaysForItsUndoAtItsPlace() {
        val book = TickBook()
        book.tick("gone", now, 9, "Was second", pos = 1)
        val g = glance(listOf("First", "Third"))   // the server no longer lists "gone"
        val m = build(g, fetched = now + 500, ticks = book, at = now + 1000)
        assertThat(m.rows.map { it.title }).containsExactly("First", "Was second", "Third").inOrder()
        assertThat(m.rows[1].undo).isTrue()
        assertThat(m.dueCount).isEqualTo(2)
        assertThat(build(g, fetched = now + 500, ticks = book, at = now + 5_000).rows.map { it.title }).containsExactly("First", "Third")
    }

    @Test fun undoWithinFiveSecondsCancelsAQueuedDoneOrSendsUndo() {
        val book = TickBook()
        book.tick("a", now, 1)
        assertThat(book.undo("a", now + 2_000, queuedStillThere = true)).isEqualTo(UndoPlan.CANCEL_QUEUED)
        assertThat(book.entry("a")).isNull()
        book.tick("b", now, 2)
        assertThat(book.undo("b", now + 4_999, queuedStillThere = false)).isEqualTo(UndoPlan.SEND_UNDO)
        book.tick("c", now, 3)
        assertThat(book.undo("c", now + 5_000, queuedStillThere = true)).isEqualTo(UndoPlan.TOO_LATE)
        assertThat(book.undo("never", now, true)).isEqualTo(UndoPlan.TOO_LATE)
    }

    @Test fun undoneRowIsDueAgainAtOnce() {
        val book = TickBook()
        book.tick("d0", now, 1)
        book.undo("d0", now + 1000, true)
        val m = build(glance(listOf("Vacuum")), fetched = now - 1000, ticks = book, at = now + 1500)
        assertThat(m.rows.single().undo).isFalse()
        assertThat(m.dueCount).isEqualTo(1)
    }

    @Test fun settleForgetsOnlyWhatANewerGlanceHasConfirmed() {
        val book = TickBook()
        book.tick("old", now, 1); book.tick("fresh", now + 6_000, 2); book.tick("queued", now, 3)
        book.settle(now + 7_000, fetchedMs = now + 1_000, pendingDone = setOf("queued"))
        assertThat(book.all().map { it.id }).containsExactly("fresh", "queued")
    }

    @Test fun tickBookSurvivesEncodeDecode() {
        val book = TickBook(); book.tick("a", now, 4, "Vacuum, the carpets", 2); book.tick("b", now + 1, 5)
        assertThat(TickBook.decode(book.encode()).all()).isEqualTo(book.all())
        assertThat(TickBook.decode(null).all()).isEmpty()
        assertThat(TickBook.decode("garbage\n1,2").all()).isEmpty()
    }

    @Test fun jsonReaderHandlesEscapesAndNesting() {
        val v = JsonRead.parse("""{"a":[1,2.5,"x\n\"yé"],"b":null,"c":{"d":true,"e":[]},"f":{}}""") as Map<*, *>
        assertThat(v["a"]).isEqualTo(listOf(1.0, 2.5, "x\n\"yé"))
        assertThat(v["b"]).isNull()
        assertThat((v["c"] as Map<*, *>)["d"]).isEqualTo(true)
    }

    @Test fun glanceFromTheTempServerParsesAndAnswers304() {
        val base = System.getenv("MTD_TEST_SERVER")
        org.junit.Assume.assumeTrue("MTD_TEST_SERVER not set: run android/run test", base != null)
        val api = ApiClient(ServerConfig(base!!, "", System.getenv("MTD_TEST_TOKEN") ?: ""))
        val r = api.get("/api/glance")
        assertThat(r.status).isEqualTo(200)
        assertThat(r.etag).isNotNull()
        val m = build(r.body)
        assertThat(m.dueCount).isGreaterThan(0)
        assertThat(m.rows.map { it.title }).contains("Clean toilets")
        assertThat(api.get("/api/glance", mapOf("If-None-Match" to r.etag!!)).status).isEqualTo(304)
    }
}
