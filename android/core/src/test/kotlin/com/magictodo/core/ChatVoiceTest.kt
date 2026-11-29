package com.magictodo.core

import com.google.common.truth.Truth.assertThat
import org.junit.Test

class ChatVoiceTest {
    @Test fun answerModeSpeaks() {
        assertThat(AnswerMode.WRITTEN.speaks(afterTalk = true)).isFalse()
        assertThat(AnswerMode.WRITTEN.speaks(afterTalk = false)).isFalse()
        assertThat(AnswerMode.AFTER_TALK.speaks(afterTalk = true)).isTrue()
        assertThat(AnswerMode.AFTER_TALK.speaks(afterTalk = false)).isFalse()
        assertThat(AnswerMode.SPOKEN.speaks(afterTalk = false)).isTrue()
    }

    @Test fun answerModeFromStoreAndLegacySwitch() {
        assertThat(AnswerMode.of(null)).isEqualTo(AnswerMode.AFTER_TALK)
        assertThat(AnswerMode.of(null, legacyReadAloud = true)).isEqualTo(AnswerMode.SPOKEN)
        assertThat(AnswerMode.of("WRITTEN", legacyReadAloud = true)).isEqualTo(AnswerMode.WRITTEN)
        assertThat(AnswerMode.of("junk")).isEqualTo(AnswerMode.AFTER_TALK)
        assertThat(AnswerMode.SPOKEN.next()).isEqualTo(AnswerMode.WRITTEN)
    }

    @Test fun speedSteps() {
        assertThat(SpeechSpeed.of(null)).isEqualTo(1f)
        assertThat(SpeechSpeed.of(1.3f)).isEqualTo(1.25f)
        assertThat(SpeechSpeed.of(Float.NaN)).isEqualTo(1f)
        assertThat(SpeechSpeed.faster(1f)).isEqualTo(1.25f)
        assertThat(SpeechSpeed.faster(2f)).isEqualTo(2f)
        assertThat(SpeechSpeed.slower(0.75f)).isEqualTo(0.75f)
        assertThat(SpeechSpeed.slower(1.5f)).isEqualTo(1.25f)
        assertThat(SpeechSpeed.cycle(2f)).isEqualTo(0.75f)
    }

    @Test fun speedLabels() {
        assertThat(SpeechSpeed.label(1f)).isEqualTo("1×")
        assertThat(SpeechSpeed.label(1.5f)).isEqualTo("1.5×")
        assertThat(SpeechSpeed.label(1.25f)).isEqualTo("1.25×")
        assertThat(SpeechSpeed.label(0.75f)).isEqualTo("0.75×")
    }

    @Test fun restartsAtTheWordBeingSpoken() {
        val t = "Your list has three things today."
        assertThat(SpeechSpeed.rest(t, 0)).isEqualTo(t)
        assertThat(SpeechSpeed.rest(t, t.indexOf("three"))).isEqualTo("three things today.")
        assertThat(SpeechSpeed.rest(t, t.indexOf("hree"))).isEqualTo("three things today.")
        assertThat(SpeechSpeed.rest(t, 999)).isEqualTo("")
    }
}
