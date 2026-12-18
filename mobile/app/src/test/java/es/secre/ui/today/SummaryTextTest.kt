package es.secre.ui.today

import es.secre.domain.TextSegment
import org.junit.Assert.assertEquals
import org.junit.Test

class SummaryTextTest {
    @Test fun boldSegmentsBecomeSpans() {
        val a = listOf(TextSegment("Tienes "), TextSegment("2 correos VIP", bold = true), TextSegment(" hoy.")).toAnnotated()
        assertEquals("Tienes 2 correos VIP hoy.", a.text)
        assertEquals(listOf("2 correos VIP"), a.spanStyles.map { a.text.substring(it.start, it.end) })
    }
}
