package com.magictodo.core

import com.google.common.truth.Truth.assertThat
import com.sun.net.httpserver.HttpServer
import org.junit.After
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.net.InetSocketAddress

/** A capture with shared files (MTD-nf2d90): the capture, its uploads, the Claude handoff, in order. */
class OutboxFilesTest {
    @get:Rule val tmp = TemporaryFolder()
    private val opened = ArrayList<JdbcDb>()
    private val servers = ArrayList<HttpServer>()
    @After fun cleanup() { opened.forEach { runCatching { it.close() } }; servers.forEach { it.stop(0) } }

    private fun outbox() = Outbox(JdbcDb(tmp.root.resolve("outbox.db").path).also { opened += it })

    private data class Seen(val method: String, val path: String, val type: String?, val body: ByteArray)

    /** Answers a capture with `{"id": captureId ?: the id asked for}`, the rest with `otherStatus`; `captureStatus` for captures. */
    private fun fake(captureId: String? = null, captureStatus: Int = 201, otherStatus: Int = 201): Pair<MutableList<Seen>, ApiClient> {
        val seen = ArrayList<Seen>()
        val s = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        s.createContext("/") { ex ->
            val body = ex.requestBody.readBytes()
            val path = ex.requestURI.rawPath + (ex.requestURI.rawQuery?.let { "?$it" } ?: "")
            seen += Seen(ex.requestHeaders.getFirst("X-HTTP-Method-Override") ?: ex.requestMethod, path, ex.requestHeaders.getFirst("Content-Type"), body)
            val (st, out) = if (path == "/api/capture") {
                val id = captureId ?: Json.field(body.toString(Charsets.UTF_8), "id")
                captureStatus to (if (captureStatus >= 400) """{"error":"nope"}""" else """{"id":"$id","title":"x"}""")
            } else otherStatus to (if (otherStatus >= 400) """{"error":"busy"}""" else "{}")
            val bytes = out.toByteArray()
            ex.sendResponseHeaders(st, bytes.size.toLong()); ex.responseBody.use { it.write(bytes) }
        }
        s.start(); servers += s
        return seen to ApiClient(ServerConfig("http://127.0.0.1:${s.address.port}", "", "t"), connectTimeoutMs = 500)
    }

    /** A copy as CaptureActivity makes it: its own folder under the app's storage. */
    private fun copy(name: String, content: String): OutboxFile {
        val d = tmp.newFolder()
        val f = File(d, name).apply { writeText(content) }
        return OutboxFile(f.path, name, if (name.endsWith(".jpg")) "image/jpeg" else "application/pdf")
    }

    @Test fun captureThenEachFileThenTheHandoffToClaude() {
        val o = outbox()
        val a = copy("PXL 1.jpg", "jpeg bytes")
        val b = copy("bill.pdf", "pdf bytes")
        val row = o.captureWithFiles("look at these", listOf(a, b), assignee = "claude")
        assertThat(row.body).doesNotContain("assignee")   // a job never starts before its files are up
        val id = Json.field(row.body, "id")!!
        val (seen, api) = fake()
        val r = o.drain(api)
        assertThat(r.sent).isEqualTo(4)
        assertThat(seen.map { it.method + " " + it.path }).containsExactly(
            "POST /api/capture",
            "POST /api/tasks/$id/attachments?filename=PXL%201.jpg",
            "POST /api/tasks/$id/attachments?filename=bill.pdf",
            "PATCH /api/tasks/$id",
        ).inOrder()
        assertThat(seen[1].type).isEqualTo("image/jpeg")
        assertThat(seen[1].body.toString(Charsets.UTF_8)).isEqualTo("jpeg bytes")
        assertThat(seen[3].body.toString(Charsets.UTF_8)).isEqualTo("""{"assignee":"claude"}""")
        assertThat(File(a.path).exists()).isFalse()                 // the phone's copies go once sent
        assertThat(File(a.path).parentFile.exists()).isFalse()
        assertThat(o.count()).isEqualTo(0)
    }

    @Test fun withoutClaudeThereIsNoHandoff() {
        val o = outbox()
        o.captureWithFiles("photo", listOf(copy("p.jpg", "x")))
        assertThat(o.pending().map { it.kind }).containsExactly("capture", "attach").inOrder()
    }

    @Test fun withoutFilesItIsAPlainCapture() {
        val o = outbox()
        val row = o.captureWithFiles("just text", emptyList(), assignee = "claude")
        assertThat(row.body).contains("\"assignee\":\"claude\"")
        assertThat(o.count()).isEqualTo(1)
    }

    @Test fun anotherIdFromTheServerRetargetsTheFiles() {
        val o = outbox()
        o.captureWithFiles("taken id", listOf(copy("p.jpg", "x")), assignee = "claude")
        val (seen, api) = fake(captureId = "zzzz")
        o.drain(api)
        assertThat(seen.drop(1).map { it.path }).containsExactly("/api/tasks/zzzz/attachments?filename=p.jpg", "/api/tasks/zzzz").inOrder()
    }

    @Test fun retargetSurvivesARunThatStopsAfterTheCapture() {
        val o = outbox()
        o.captureWithFiles("taken id", listOf(copy("p.jpg", "x")))
        // the capture goes, then the server has a bad moment: the upload waits, already pointed at the new id
        val (_, api) = fake(captureId = "zzzz", otherStatus = 503)
        assertThat(o.drain(api).sent).isEqualTo(1)
        assertThat(o.pending().single().path).isEqualTo("/api/tasks/zzzz/attachments?filename=p.jpg")
        val (seen, api2) = fake()
        o.drain(api2)
        assertThat(seen.single().path).isEqualTo("/api/tasks/zzzz/attachments?filename=p.jpg")
    }

    @Test fun aRefusedCaptureDropsItsFilesAndHandoffWithIt() {
        val o = outbox()
        val f = copy("p.jpg", "x")
        o.captureWithFiles("refused", listOf(f), assignee = "claude")
        o.capture("next one")
        val (seen, api) = fake(captureStatus = 400)
        val r = o.drain(api)
        assertThat(r.dropped.map { it.row.kind }).containsExactly("capture", "attach", "assign", "capture").inOrder()
        assertThat(r.dropped[1].message).isEqualTo("its task was not made")
        assertThat(seen.map { it.path }).containsExactly("/api/capture", "/api/capture")   // nothing went to that id
        assertThat(File(f.path).exists()).isFalse()
        assertThat(o.count()).isEqualTo(0)
    }

    @Test fun aCopyThatIsGoneIsDroppedAndTheRestGoOn() {
        val o = outbox()
        val gone = copy("gone.jpg", "x")
        o.captureWithFiles("one gone", listOf(gone, copy("kept.pdf", "y")), assignee = "claude")
        File(gone.path).delete()
        val (seen, api) = fake()
        val r = o.drain(api)
        assertThat(r.dropped.map { Json.field(it.row.body, "name") }).containsExactly("gone.jpg")
        assertThat(r.sent).isEqualTo(3)
        assertThat(seen.map { it.method }).containsExactly("POST", "POST", "PATCH").inOrder()
    }

    @Test fun jsonFieldUnescapes() {
        val body = Json.obj("file" to "/a/b \"c\"\\d\né.jpg", "name" to "x")
        assertThat(Json.field(body, "file")).isEqualTo("/a/b \"c\"\\d\né.jpg")
        assertThat(Json.field(body, "nope")).isNull()
        assertThat(Json.field("""{"t":"\u00e9"}""", "t")).isEqualTo("é")
    }

    /** Against the real temp bin/todo-server: the file lands on the task, then the task is Claude's. */
    @Test fun sharedFileLandsOnTheNewTaskAgainstTheServer() {
        val base = System.getenv("MTD_TEST_SERVER")
        assumeTrue("MTD_TEST_SERVER not set: run android/run test", base != null)
        val api = ApiClient(ServerConfig(base!!, "", System.getenv("MTD_TEST_TOKEN") ?: ""))
        val o = outbox()
        val row = o.captureWithFiles("ZZ test android shared photo", listOf(copy("ZZ shared.jpg", "not really a jpeg")), assignee = "claude")
        val r = o.drain(api)
        assertThat(r.dropped).isEmpty()
        assertThat(r.sent).isEqualTo(3)
        val id = Json.field(row.body, "id")!!
        val task = api.get("/api/tasks/$id").body
        assertThat(task).contains("ZZ shared.jpg")
        assertThat(task).containsMatch("\"assignee\"\\s*:\\s*\"claude\"")
        api.request("PATCH", "/api/tasks/$id", """{"assignee":null}""")
        api.post("/api/tasks/$id/archive")
    }
}
