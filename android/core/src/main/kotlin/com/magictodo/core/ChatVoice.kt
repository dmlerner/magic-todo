package com.magictodo.core

/**
 * How the watch gives Claude's chat answers (todo wadh, docs/watch-chat.md "Answers and speed"): written only,
 * spoken after a walkie-talkie message (the default, as before), or every new answer spoken while a thread is open.
 */
enum class AnswerMode(val label: String) {
    WRITTEN("Written"),
    AFTER_TALK("Spoken after I talk"),
    SPOKEN("Always spoken");

    /** Should a new answer be spoken by itself? `afterTalk`: it answers a walkie-talkie recording. */
    fun speaks(afterTalk: Boolean): Boolean = when (this) {
        WRITTEN -> false
        AFTER_TALK -> afterTalk
        SPOKEN -> true
    }

    fun next(): AnswerMode = values()[(ordinal + 1) % values().size]

    companion object {
        /** The stored name; nothing stored yet: the old "Read answers aloud" switch (on = SPOKEN). */
        fun of(name: String?, legacyReadAloud: Boolean = false): AnswerMode =
            values().firstOrNull { it.name == name } ?: if (legacyReadAloud) SPOKEN else AFTER_TALK
    }
}

/** The watch TTS speech rate steps (1 = the engine's normal speed). */
object SpeechSpeed {
    val STEPS = listOf(0.75f, 1f, 1.25f, 1.5f, 1.75f, 2f)
    const val DEFAULT = 1f

    /** The nearest step to a stored value (anything odd becomes 1×). */
    fun of(v: Float?): Float = v?.takeIf { it.isFinite() && it > 0f }?.let { x -> STEPS.minByOrNull { kotlin.math.abs(it - x) } } ?: DEFAULT

    fun faster(v: Float): Float = STEPS.getOrElse(STEPS.indexOf(of(v)) + 1) { STEPS.last() }
    fun slower(v: Float): Float = STEPS.getOrElse(STEPS.indexOf(of(v)) - 1) { STEPS.first() }

    /** The next step, wrapping from the fastest to the slowest (a one-tap settings row). */
    fun cycle(v: Float): Float = STEPS[(STEPS.indexOf(of(v)) + 1) % STEPS.size]

    fun label(v: Float): String = of(v).let { s -> (if (s % 1f == 0f) "%.0f" else if ((s * 10f) % 1f == 0f) "%.1f" else "%.2f").format(s) + "×" }

    /**
     * Where to pick speech up again after a speed change mid-answer: the start of the word being spoken
     * (`at`, from the engine's range callback), backed up to the start of that word; the rest of the text from there.
     */
    fun rest(text: String, at: Int): String {
        if (at >= text.length) return ""
        var i = at.coerceAtLeast(0)
        while (i > 0 && !text[i - 1].isWhitespace()) i--
        return text.substring(i)
    }
}
