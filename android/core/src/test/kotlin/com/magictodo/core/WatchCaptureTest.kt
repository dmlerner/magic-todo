package com.magictodo.core

import com.google.common.truth.Truth.assertThat
import com.sun.net.httpserver.HttpServer
import org.junit.After
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.net.InetSocketAddress

class CaptureMachineTest {
    private fun m(prefs: WatchPrefs = WatchPrefs(), text: String = "look into the garage sensor") = CaptureMachine(prefs, text, 0)

    @Test fun defaultSendsToClaudeAfterTheCountdown() {
        val c = m()
        assertThat(c.tick(2_999)).isNull()
        assertThat(c.fraction(1_500)).isWithin(0.001f).of(0.5f)
        val s = c.tick(3_000)
        assertThat(s).isEqualTo(Send("look into the garage sensor", Target.CLAUDE))
        assertThat(s!!.target.assignee).isEqualTo("claude")
        assertThat(c.tick(9_000)).isNull()   // once
    }

    @Test fun mineSendsAPlainTaskAtOnce() {
        val c = m()
        val s = c.mine()
        assertThat(s).isEqualTo(Send("look into the garage sensor", Target.MINE))
        assertThat(s!!.target.assignee).isNull()
        assertThat(c.tick(5_000)).isNull()
        assertThat(c.mine()).isNull()
    }

    @Test fun defaultTargetMineIsHonoured() {
        val c = m(WatchPrefs(target = Target.MINE))
        assertThat(c.tick(3_000)!!.target).isEqualTo(Target.MINE)
    }

    @Test fun plusAppendsAndRestartsTheRing() {
        val c = m(text = "buy filters")
        c.append("on friday", 2_000)
        assertThat(c.text).isEqualTo("buy filters on friday")
        assertThat(c.tick(3_000)).isNull()       // the old deadline no longer counts
        assertThat(c.tick(5_000)).isEqualTo(Send("buy filters on friday", Target.CLAUDE))
    }

    @Test fun discardThenUndoRestoresIt() {
        val c = m()
        c.discard(1_000)
        assertThat(c.tick(3_900)).isNull()
        assertThat(c.phase).isEqualTo(CaptureMachine.Phase.DISCARDED)
        c.undo(3_900)
        assertThat(c.phase).isEqualTo(CaptureMachine.Phase.COUNTING)
        assertThat(c.text).isEqualTo("look into the garage sensor")
        assertThat(c.tick(6_900)).isNotNull()
    }

    @Test fun discardWithoutUndoIsGone() {
        val c = m()
        c.discard(0)
        assertThat(c.tick(3_000)).isNull()
        assertThat(c.phase).isEqualTo(CaptureMachine.Phase.GONE)
        c.undo(3_100)
        assertThat(c.phase).isEqualTo(CaptureMachine.Phase.GONE)
        assertThat(c.onActivityPaused()).isNull()
    }

    @Test fun pausingTheActivityDuringTheCountdownSends() {
        val c = m()
        assertThat(c.onActivityPaused()).isEqualTo(Send("look into the garage sensor", Target.CLAUDE))
        assertThat(c.onActivityPaused()).isNull()
    }

    @Test fun touchHoldsTheRingAndASecondTouchContinuesFromThere() {
        val c = m()
        c.toggleHold(1_000)
        assertThat(c.tick(60_000)).isNull()
        assertThat(c.fraction(60_000)).isWithin(0.001f).of(2f / 3)
        c.toggleHold(60_000)
        assertThat(c.tick(61_999)).isNull()
        assertThat(c.tick(62_000)).isNotNull()
    }

    @Test fun leavingWhileHeldByTouchStillSends() {
        val c = m(); c.toggleHold(500)
        assertThat(c.onActivityPaused()).isNotNull()
    }

    @Test fun atOnceSendsOnFirstTick() {
        assertThat(m(WatchPrefs(countdown = CountdownMode.AT_ONCE)).tick(0)).isNotNull()
    }

    @Test fun waitForATapNeverSendsByItself() {
        val c = m(WatchPrefs(countdown = CountdownMode.WAIT))
        assertThat(c.tick(1_000_000)).isNull()
        assertThat(c.onActivityPaused()).isNull()
        assertThat(c.sendNow()).isEqualTo(Send("look into the garage sensor", Target.CLAUDE))
    }

    @Test fun emptyTextIsNeverSent() {
        val c = m(text = "  ")
        assertThat(c.tick(5_000)).isNull()
        assertThat(c.mine()).isNull()
    }
}

class WatchCaptureOutboxTest {
    @get:Rule val tmp = TemporaryFolder()
    private val opened = ArrayList<JdbcDb>()
    private val servers = ArrayList<HttpServer>()
    private fun db(name: String = "o.db") = JdbcDb(tmp.root.resolve(name).path).also { opened += it }
    @After fun cleanup() { opened.forEach { runCatching { it.close() } }; servers.forEach { it.stop(0) } }

    @Test fun theSameCaptureOfferedTwiceIsOneRowWithSourceWatch() {
        val o = Outbox(db())
        val c = WatchCapture.make("polish the widgets", "claude")
        o.watchCapture(c); o.watchCapture(c)
        assertThat(o.count()).isEqualTo(1)
        val row = o.pending()[0]
        assertThat(row.source).isEqualTo("watch")
        assertThat(row.op).isEqualTo(c.op)
        assertThat(row.body).contains("\"assignee\":\"claude\"")
        assertThat(WatchCapture.opOf(WatchCapture.path(c.op))).isEqualTo(c.op)
    }

    @Test fun mineHasNoAssigneeInTheBody() {
        assertThat(WatchCapture.make("buy filters", null).serverBody()).doesNotContain("assignee")
    }

    @Test fun oldOutboxGainsTheSourceColumn() {
        val d = db("old.db")
        d.exec("CREATE TABLE outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, op TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, method TEXT NOT NULL, path TEXT NOT NULL, body TEXT NOT NULL, created TEXT NOT NULL, created_ms INTEGER NOT NULL)")
        d.exec("INSERT INTO outbox (op,kind,method,path,body,created,created_ms) VALUES ('o1','capture','POST','/api/capture','{}','x',1)")
        assertThat(Outbox(d).pending()[0].source).isEqualTo("android")
    }

    @Test fun drainSendsTheWatchSourceHeaderAndReportsTheRow() {
        val seen = ArrayList<String?>()
        val s = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        s.createContext("/") { ex -> seen += ex.requestHeaders.getFirst("X-Todo-Source"); val b = "{}".toByteArray(); ex.sendResponseHeaders(201, b.size.toLong()); ex.responseBody.use { it.write(b) } }
        s.start(); servers += s
        val api = ApiClient(ServerConfig("http://127.0.0.1:${s.address.port}", "", "t"), connectTimeoutMs = 500)
        val o = Outbox(db())
        o.capture("from the phone"); o.watchCapture(WatchCapture.make("from the watch", "claude"))
        val r = o.drain(api)
        assertThat(seen).containsExactly("android", "watch").inOrder()
        assertThat(r.sentRows.map { it.source }).containsExactly("android", "watch").inOrder()
    }

    /** Against the temp bin/todo-server: a watch capture is a task with capture.source watch, once. */
    @Test fun againstTheRealServerOnceWithSourceWatchAndAssignee() {
        val url = System.getenv("MTD_TEST_SERVER"); val token = System.getenv("MTD_TEST_TOKEN")
        assumeTrue(url != null && token != null)
        val api = ApiClient(ServerConfig(url, url, token), "android")
        val o = Outbox(db())
        val claude = WatchCapture.make("ZZ test watch to claude ${System.nanoTime()}", "claude")
        val mine = WatchCapture.make("ZZ test watch mine ${System.nanoTime()}", null)
        // the phone gets each twice (Data Layer redelivery) and the second send happens after a restart
        o.watchCapture(claude); o.watchCapture(claude); o.watchCapture(mine)
        assertThat(o.drain(api).sent).isEqualTo(2)
        o.watchCapture(claude)
        assertThat(o.drain(api).sent).isEqualTo(1)   // replayed by X-Todo-Op: answered, not applied again
        val all = api.get("/api/tasks?all=1").body
        fun count(t: String) = Regex("\"title\"\\s*:\\s*\"" + Regex.escape(t) + "\"").findAll(all).count()
        assertThat(count(claude.text)).isEqualTo(1)
        assertThat(count(mine.text)).isEqualTo(1)
        fun task(t: String) = api.get("/api/tasks/" + java.net.URLEncoder.encode(t, "UTF-8").replace("+", "%20")).body
        val one = task(claude.text)
        assertThat(Regex("\"source\"\\s*:\\s*\"watch\"").containsMatchIn(one)).isTrue()
        assertThat(Regex("\"assignee\"\\s*:\\s*\"claude\"").containsMatchIn(one)).isTrue()
        val m = task(mine.text)
        assertThat(Regex("\"source\"\\s*:\\s*\"watch\"").containsMatchIn(m)).isTrue()
        assertThat(Regex("\"assignee\"\\s*:\\s*\"claude\"").containsMatchIn(m)).isFalse()
    }
}
