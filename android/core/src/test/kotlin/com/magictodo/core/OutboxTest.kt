package com.magictodo.core

import com.google.common.truth.Truth.assertThat
import com.sun.net.httpserver.HttpServer
import org.junit.After
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.net.InetSocketAddress
import java.sql.Connection
import java.sql.DriverManager

/** The same SqlDb the phone uses over SQLiteDatabase, here over sqlite-jdbc (a real file, so a "restart" is a new connection). */
class JdbcDb(file: String) : SqlDb {
    private val c: Connection = DriverManager.getConnection("jdbc:sqlite:$file")
    override fun exec(sql: String, vararg args: Any?) {
        c.prepareStatement(sql).use { st -> args.forEachIndexed { i, a -> st.setObject(i + 1, a) }; st.executeUpdate() }
    }
    override fun query(sql: String, vararg args: Any?): List<List<Any?>> =
        c.prepareStatement(sql).use { st ->
            args.forEachIndexed { i, a -> st.setObject(i + 1, a) }
            st.executeQuery().use { rs ->
                val out = ArrayList<List<Any?>>()
                val n = rs.metaData.columnCount
                while (rs.next()) out += (1..n).map { rs.getObject(it) }
                out
            }
        }
    fun close() = c.close()
}

class OutboxTest {
    @get:Rule val tmp = TemporaryFolder()
    private val opened = ArrayList<JdbcDb>()
    private val servers = ArrayList<HttpServer>()
    private fun db(name: String = "outbox.db") = JdbcDb(tmp.root.resolve(name).path).also { opened += it }
    @After fun cleanup() { opened.forEach { runCatching { it.close() } }; servers.forEach { it.stop(0) } }

    /** A stand-in server: answers each request with the next status in `statuses` (the last repeats) and records the ops. */
    private class Fake(val statuses: List<Int>, val seen: MutableList<Pair<String, String>> = ArrayList())
    private fun fake(vararg statuses: Int): Pair<Fake, ApiClient> {
        val f = Fake(statuses.toList())
        val s = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        var n = 0
        s.createContext("/") { ex ->
            val body = ex.requestBody.readBytes().toString(Charsets.UTF_8)
            f.seen += ex.requestHeaders.getFirst("X-Todo-Op") to body
            val st = f.statuses[minOf(n++, f.statuses.size - 1)]
            val out = (if (st >= 400) """{"error":"nope"}""" else """{"id":"abcd"}""").toByteArray()
            ex.sendResponseHeaders(st, out.size.toLong()); ex.responseBody.use { it.write(out) }
        }
        s.start(); servers += s
        val api = ApiClient(ServerConfig("http://127.0.0.1:${s.address.port}", "", "t"), connectTimeoutMs = 500)
        return f to api
    }

    private fun title(body: String) = Regex("\"text\":\"([^\"]*)\"").find(body)!!.groupValues[1]

    @Test fun sendsInOrderEachWithItsOwnOp() {
        val o = Outbox(db())
        listOf("one", "two", "three").forEach { o.capture(it) }
        val (f, api) = fake(201)
        val r = o.drain(api)
        assertThat(r.sent).isEqualTo(3)
        assertThat(o.count()).isEqualTo(0)
        assertThat(f.seen.map { title(it.second) }).containsExactly("one", "two", "three").inOrder()
        assertThat(f.seen.map { it.first }.toSet()).hasSize(3)
    }

    @Test fun captureBodyCarriesPriorityOnlyWhenGiven() {
        val o = Outbox(db())
        o.capture("urgent", priority = "high"); o.capture("plain")
        val (a, b) = o.pending()
        assertThat(a.body).contains("\"priority\":\"high\"")
        assertThat(b.body).doesNotContain("priority")
    }

    @Test fun keepsRowsAcrossARestart() {
        val first = Outbox(db())
        first.capture("survives a restart")
        opened.forEach { it.close() }
        val again = Outbox(db())
        assertThat(again.count()).isEqualTo(1)
        assertThat(again.pending()[0].body).contains("survives a restart")
    }

    @Test fun networkErrorKeepsEverythingAndOrder() {
        val o = Outbox(db())
        o.capture("a"); o.capture("b")
        val dead = ApiClient(ServerConfig("http://127.0.0.1:1", "", "t"), connectTimeoutMs = 300)
        val r = o.drain(dead)
        assertThat(r.sent).isEqualTo(0)
        assertThat(r.retry).isTrue()
        assertThat(o.pending().map { title(it.body) }).containsExactly("a", "b").inOrder()
    }

    @Test fun serverErrorStopsTheRunAndKeepsTheRest() {
        val o = Outbox(db())
        o.capture("a"); o.capture("b")
        val (f, api) = fake(503)
        val r = o.drain(api)
        assertThat(r.sent).isEqualTo(0)
        assertThat(f.seen).hasSize(1)         // b was not tried before a
        assertThat(o.count()).isEqualTo(2)
    }

    @Test fun fourXxIsDroppedAndReportedAndTheRestGoOn() {
        val o = Outbox(db())
        o.capture("bad"); o.capture("good")
        val (_, api) = fake(400, 201)
        val r = o.drain(api)
        assertThat(r.sent).isEqualTo(1)
        assertThat(r.dropped).hasSize(1)
        assertThat(r.dropped[0].status).isEqualTo(400)
        assertThat(r.dropped[0].message).isEqualTo("nope")
        assertThat(r.dropped[0].row.body).contains("bad")
        assertThat(o.count()).isEqualTo(0)
    }

    @Test fun retryReusesTheSameOpId() {
        val o = Outbox(db())
        o.capture("x")
        val (f, api) = fake(503, 201)
        o.drain(api); o.drain(api)
        assertThat(f.seen).hasSize(2)
        assertThat(f.seen[0].first).isEqualTo(f.seen[1].first)
        assertThat(o.count()).isEqualTo(0)
    }

    @Test fun staleCountsOnlyOldRows() {
        val o = Outbox(db())
        o.capture("old", nowMs = 1_000); o.capture("new", nowMs = 5_000_000)
        assertThat(o.stale(nowMs = 4_000_000, olderThanMs = 3_600_000)).isEqualTo(1)
    }

    @Test fun captureBodyIsExactlyAsTypedWithDeviceIdAndTime() {
        val o = Outbox(db())
        val row = o.capture("  line one\n\"quoted\" \\ tab\there  ", list = "house", assignee = "claude")
        assertThat(row.body).contains("\"text\":\"line one\\n\\\"quoted\\\" \\\\ tab\\there\"")
        assertThat(row.body).contains("\"list\":\"house\"")
        assertThat(row.body).contains("\"assignee\":\"claude\"")
        assertThat(row.body).doesNotContain("\"due\"")
        assertThat(row.body).containsMatch("\"id\":\"[0-9a-hjkmnp-tv-z]{4}\"")
        assertThat(row.body).containsMatch("\"time\":\"\\d{4}-\\d\\d-\\d\\dT\\d\\d:\\d\\d:\\d\\d[+-Z]")
    }

    /** Against the real temp bin/todo-server: a replayed op id is not applied twice. */
    @Test fun replayedOpIsNotAppliedTwiceAgainstTheServer() {
        val base = System.getenv("MTD_TEST_SERVER")
        assumeTrue("MTD_TEST_SERVER not set: run android/run test", base != null)
        val api = ApiClient(ServerConfig(base!!, "", System.getenv("MTD_TEST_TOKEN") ?: ""))
        val o = Outbox(db())
        o.capture("ZZ test android outbox once", assignee = null)
        val row = o.pending()[0]
        // the answer is "lost": the row stays, the op is sent again
        assertThat(api.request(row.method, row.path, row.body, row.op).status).isEqualTo(201)
        val r = o.drain(api)
        assertThat(r.sent).isEqualTo(1)
        val list = api.get("/api/tasks?all=true").body
        assertThat(Regex("\"title\"\\s*:\\s*\"ZZ test android outbox once\"").findAll(list).count()).isEqualTo(1)
        assertThat(list).contains("\"source\":\"android\"")
        val id = Regex("\"id\"\\s*:\\s*\"([^\"]+)\"[^{}]*\"title\"\\s*:\\s*\"ZZ test android outbox once\"").find(list)?.groupValues?.get(1)
        if (id != null) api.post("/api/tasks/$id/archive")
    }
}
