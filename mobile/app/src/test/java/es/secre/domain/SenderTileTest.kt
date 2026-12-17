package es.secre.domain

import org.junit.Assert.assertEquals
import org.junit.Test

class SenderTileTest {
    @Test fun fnvKnownVectors() {
        // FNV-1a 32: "" = 0x811C9DC5, "a" = 0xE40C292C
        assertEquals(0x811C9DC5L, SenderColor.fnv1a32(""))
        assertEquals(0xE40C292CL, SenderColor.fnv1a32("a"))
        assertEquals(0xBF9CF968L, SenderColor.fnv1a32("foobar"))
    }

    @Test fun toneIsHashModThree() {
        assertEquals(Tone.MINT, SenderColor.of("a")) // 3826002220 % 3 == 1
        assertEquals(Tone.MINT, SenderColor.of(""))
        // 0xBF9CF968 = 3214735720 -> % 3 = 1
        assertEquals(Tone.MINT, SenderColor.of("foobar"))
        // "c" = 0xE60C2C52 = 3859557458 -> % 3 = 2
        assertEquals(Tone.SKY, SenderColor.of("c"))
        // a case with remainder 0: "e" = 0xE30C2B30 ... checked by the all-tones test below
    }

    @Test fun caseFoldedAndTrimmed() {
        assertEquals(SenderColor.of("ana@x.com"), SenderColor.of("  ANA@X.com "))
    }

    @Test fun allThreeTonesOccur() {
        val tones = (0..60).map { SenderColor.of("user$it@x.com") }.toSet()
        assertEquals(setOf(Tone.PEACH, Tone.MINT, Tone.SKY), tones)
    }

    @Test fun initialsTwoWords() {
        assertEquals("AR", Initials.of("Ana Ruiz", "ana@x.com"))
        assertEquals("ÁN", Initials.of("Álvaro Núñez", "a@x.com"))
        assertEquals("AM", Initials.of("ana maria ruiz", "a@x.com"))
    }

    @Test fun initialsSkipNonLetters() {
        assertEquals("AR", Initials.of("\"Ana\" (Ruiz)", "a@x.com"))
        assertEquals("AR", Initials.of("- Ana  Ruiz", "a@x.com"))
    }

    @Test fun initialsOneWordUsesFirstTwoLetters() {
        assertEquals("NE", Initials.of("Netflix", "n@x.com"))
        assertEquals("X", Initials.of("X", "n@x.com").take(1))
    }

    @Test fun initialsFromLocalPart() {
        assertEquals("OF", Initials.of(null, "ofertas@super.es"))
        assertEquals("OF", Initials.of("  ", "ofertas@super.es"))
        assertEquals("JO", Initials.of(null, "j.o_hn@super.es"))
    }

    @Test fun initialsFallback() {
        assertEquals("?", Initials.of(null, ""))
        assertEquals("?", Initials.of("123 456", "1234@x.com"))
    }
}
