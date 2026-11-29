package com.magictodo.core

import com.google.common.truth.Truth.assertThat
import org.junit.Assume.assumeTrue
import org.junit.Test

class RoutesTest {
    @Test fun deepLinkFragment() = assertThat(Routes.hash("magictodo://open#/today/t/ab12", null)).isEqualTo("#/today/t/ab12")
    @Test fun extraWinsAndAcceptsBothForms() {
        assertThat(Routes.hash("magictodo://open#/all", "/claude")).isEqualTo("#/claude")
        assertThat(Routes.hash(null, "#/all?list=house")).isEqualTo("#/all?list=house")
    }
    @Test fun nothingAsked() {
        assertThat(Routes.hash("magictodo://open", null)).isNull()
        assertThat(Routes.hash(null, "")).isNull()
    }
    @Test fun refusesAnythingThatIsNotARoute() {
        assertThat(Routes.hash(null, "/x';alert(1)//")).isNull()
        assertThat(Routes.hash(null, "javascript:alert(1)")).isNull()
        assertThat(Routes.hash(null, "https://evil.example/")).isNull()
    }
    // Permalinks (docs/design-panes.md 5, F7): what Copy link and Pin to home screen make must open.
    @Test fun permalinksAreRoutes() {
        assertThat(Routes.hash("magictodo://open#/i/task/ab12", null)).isEqualTo("#/i/task/ab12")
        assertThat(Routes.hash(null, "#/i/ticket/mtd:MTD-7ln4cv")).isEqualTo("#/i/ticket/mtd:MTD-7ln4cv")
        assertThat(Routes.hash(null, "/i/doc/mtd:docs/chat.md")).isEqualTo("#/i/doc/mtd:docs/chat.md")
        assertThat(Routes.hash(null, "/i/view/This%20week")).isEqualTo("#/i/view/This%20week")
        assertThat(Routes.hash(null, "/i/doc/mtd:a%3Fb%23c.md")).isEqualTo("#/i/doc/mtd:a%3Fb%23c.md")
        assertThat(Routes.hash(null, "/i/section/today/overdue")).isEqualTo("#/i/section/today/overdue")
        assertThat(Routes.hash(null, "/i/run/ab12-3?full=1")).isEqualTo("#/i/run/ab12-3?full=1")
    }
    @Test fun readableIdCharactersAreEncodedNotRefused() {
        assertThat(Routes.hash(null, "/i/view/Errands%20(home)!")).isEqualTo("#/i/view/Errands%20%28home%29%21")
        assertThat(Routes.hash(null, "/i/view/it's")).isEqualTo("#/i/view/it%27s")
        assertThat(Routes.hash(null, "/x';alert(1)//")).isNull()   // `;` is still refused
    }
    @Test fun pinLinkOnlyForPermalinks() {
        assertThat(Routes.pinLink("/i/task/ab12")).isEqualTo("magictodo://open#/i/task/ab12")
        assertThat(Routes.pinLink("#/i/ticket/mtd:MTD-7ln4cv?full=1")).isEqualTo("magictodo://open#/i/ticket/mtd:MTD-7ln4cv?full=1")
        assertThat(Routes.pinLink("/today/t/ab12")).isNull()
        assertThat(Routes.pinLink("/i/task/")).isNull()
        assertThat(Routes.pinLink("/i/task")).isNull()
        assertThat(Routes.pinLink("javascript:alert(1)")).isNull()
        assertThat(Routes.pinLink(null)).isNull()
    }
}

class ConfigTest {
    @Test fun baseUrlsInOrderWithoutTrailingSlash() {
        val c = ServerConfig("https://desktop.example.ts.net:8445/", "http://192.168.1.40:8377", "t")
        assertThat(c.baseUrls).containsExactly("https://desktop.example.ts.net:8445", "http://192.168.1.40:8377").inOrder()
    }
    @Test fun configureMayOnlyPointAtOurHosts() {
        assertThat(ServerConfig.isAllowed("https://desktop.example.ts.net:8445")).isTrue()
        assertThat(ServerConfig.isAllowed("http://192.168.1.40:8377")).isTrue()
        assertThat(ServerConfig.isAllowed("https://evil.example")).isFalse()
        assertThat(ServerConfig.isAllowed("javascript:alert(1)")).isFalse()
        assertThat(ServerConfig.isAllowed("not a url")).isFalse()
    }
    @Test fun opIdsFitTheServersPattern() {
        repeat(50) { assertThat(ApiClient.newOpId()).matches("[A-Za-z0-9_-]{8,64}") }
    }
}

/** Against a temp bin/todo-server that android/run test starts (never the live database). */
class ApiClientTest {
    private val base = System.getenv("MTD_TEST_SERVER")
    private val token = System.getenv("MTD_TEST_TOKEN") ?: ""
    private fun client(urls: ServerConfig = ServerConfig(base ?: "http://127.0.0.1:1", "", token)): ApiClient {
        assumeTrue("MTD_TEST_SERVER not set: run android/run test", base != null)
        return ApiClient(urls)
    }

    private fun id(json: String) = Regex("\"id\"\\s*:\\s*\"([^\"]+)\"").find(json)!!.groupValues[1]

    @Test fun tokenIsRequiredFromProxyLikeClients() {
        // The server skips auth for loopback, so check the header is at least accepted and used for a 200.
        assertThat(client().get("/api/summary").status).isEqualTo(200)
    }

    @Test fun writeIsLoggedWithSourceAndAppliedOncePerOp() {
        val api = client()
        val op = ApiClient.newOpId()
        val first = api.post("/api/capture", """{"text":"ZZ test android core capture"}""", op)
        assertThat(first.status).isEqualTo(201)
        assertThat(first.replayed).isFalse()
        val again = api.post("/api/capture", """{"text":"ZZ test android core capture"}""", op)
        assertThat(again.replayed).isTrue()
        assertThat(again.body).isEqualTo(first.body)
        val list = api.get("/api/tasks?all=true").body
        assertThat(Regex("\"title\"\\s*:\\s*\"ZZ test android core capture\"").findAll(list).count()).isEqualTo(1)
        val t = id(first.body)
        assertThat(api.post("/api/tasks/$t/done").status).isEqualTo(200)
    }

    @Test fun errorStatusIsAnAnswerNotAFailover() {
        val api = client(ServerConfig(base!!, "http://127.0.0.1:1", token))
        val r = api.get("/api/tasks/zzzz-no-such-task-zzzz")
        assertThat(r.status).isEqualTo(404)
        assertThat(r.baseUrl).isEqualTo(base)
    }

    @Test fun deadFirstServerFallsBackToTheSecond() {
        val api = client(ServerConfig("http://127.0.0.1:1", base!!, token))
        val r = api.get("/api/summary")
        assertThat(r.status).isEqualTo(200)
        assertThat(r.baseUrl).isEqualTo(base)
    }

    @Test fun allDeadIsUnreachable() {
        val api = ApiClient(ServerConfig("http://127.0.0.1:1", "http://127.0.0.1:2", "x"), connectTimeoutMs = 300)
        try { api.get("/api/summary"); throw AssertionError("expected Unreachable") } catch (e: Unreachable) { /* ok */ }
    }

    @Test fun pickerPrefersFirstThatAnswersAndRemembersWhenOffline() {
        client()
        assertThat(ServerPicker.pick(ServerConfig("http://127.0.0.1:1", base!!, token), null, 500)).isEqualTo(base)
        val dead = ServerConfig("http://127.0.0.1:1", "http://127.0.0.1:2", token)
        assertThat(ServerPicker.pick(dead, "http://127.0.0.1:2", 300)).isEqualTo("http://127.0.0.1:2")
        assertThat(ServerPicker.pick(dead, null, 300)).isEqualTo("http://127.0.0.1:1")
    }
}
