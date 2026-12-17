package es.secre.domain

import org.junit.Assert.assertEquals
import org.junit.Test

class TriggerStyleTest {
    private fun s(w: String) = TriggerStyle.of(w)

    @Test fun email() = assertEquals(TriggerStyle.Style(Tone.PEACH, TriggerIcon.MAIL), s("email.received"))
    @Test fun schedule() = assertEquals(TriggerStyle.Style(Tone.SKY, TriggerIcon.CLOCK), s("schedule"))
    @Test fun calendar() = assertEquals(TriggerStyle.Style(Tone.MINT, TriggerIcon.CALENDAR), s("calendar.event_starting"))
    @Test fun context() = assertEquals(TriggerStyle.Style(Tone.LILAC, TriggerIcon.WIFI), s("context.changed"))
    @Test fun voice() = assertEquals(TriggerStyle.Style(Tone.LILAC, TriggerIcon.MIC), s("voice.command"))

    @Test fun other() {
        assertEquals(TriggerStyle.Style(Tone.CHIP, TriggerIcon.RULES), s("phone.signal"))
        assertEquals(TriggerStyle.Style(Tone.CHIP, TriggerIcon.RULES), s(""))
    }

    @Test fun prefixNeedsTheDot() {
        assertEquals(TriggerStyle.Style(Tone.CHIP, TriggerIcon.RULES), s("emailish"))
        assertEquals(TriggerStyle.Style(Tone.CHIP, TriggerIcon.RULES), s("schedule.x"))
    }
}
