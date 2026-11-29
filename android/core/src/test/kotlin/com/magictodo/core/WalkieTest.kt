package com.magictodo.core

import com.google.common.truth.Truth.assertThat
import org.junit.Test

class WalkieTest {
    @Test fun chatIdsUseTheServersAlphabet() {
        repeat(200) { assertThat(Walkie.newChatId()).matches("[0-9abcdefghjkmnpqrstvwxyz]{4}") }
    }

    @Test fun opIdsAreServerLegal() {
        assertThat(Walkie.newOpId()).matches("[A-Za-z0-9_-]{8,64}")
    }

    @Test fun pathRoundTrips() {
        val p = Walkie.path("ab3k", "Op12345678")
        assertThat(p).isEqualTo("/voice/ab3k/Op12345678")
        assertThat(Walkie.parse(p)).isEqualTo(VoicePath("ab3k", "Op12345678"))
        assertThat(Walkie.parse("/voice/new/Op12345678")).isEqualTo(VoicePath("new", "Op12345678"))
    }

    @Test fun badPathsAreRefused() {
        assertThat(Walkie.parse(null)).isNull()
        assertThat(Walkie.parse("/captures/abc")).isNull()
        assertThat(Walkie.parse("/voice/ab3k")).isNull()
        assertThat(Walkie.parse("/voice/ab3k/short")).isNull()
        assertThat(Walkie.parse("/voice/ILOU/Op12345678")).isNull()
        assertThat(Walkie.parse("/voice/ab3k/Op12345678/x")).isNull()
        assertThat(Walkie.parse("/voice/../Op12345678")).isNull()
    }

    @Test fun shortPressIsCancelled() {
        assertThat(Walkie.tooShort(599)).isTrue()
        assertThat(Walkie.tooShort(600)).isFalse()
    }

    @Test fun resultAndErrorText() {
        assertThat(Walkie.parseResult(Walkie.resultBody("ab3k", "heard nothing"))).isEqualTo("ab3k" to "heard nothing")
        assertThat(Walkie.errorText("""{"error":"heard nothing: ''"}""")).isEqualTo("heard nothing: ''")
        assertThat(Walkie.errorText("oops")).isEqualTo("oops")
    }
}
