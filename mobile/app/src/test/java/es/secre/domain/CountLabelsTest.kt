package es.secre.domain

import es.secre.core.api.LevelCounts
import org.junit.Assert.assertEquals
import org.junit.Test

class CountLabelsTest {
    @Test fun smallCountsAreLiteral() {
        assertEquals("0", CountLabels.count(0))
        assertEquals("3", CountLabels.count(3))
        assertEquals("999", CountLabels.count(999))
    }

    @Test fun thousandsUseMilWithOneDecimalFloored() {
        assertEquals("1 mil", CountLabels.count(1000))
        assertEquals("1 mil", CountLabels.count(1099))
        assertEquals("1,2 mil", CountLabels.count(1250))
        assertEquals("1,9 mil", CountLabels.count(1999))
        assertEquals("12 mil", CountLabels.count(12000))
        assertEquals("12,5 mil", CountLabels.count(12500))
    }

    @Test fun negativeIsZero() = assertEquals("0", CountLabels.count(-4))

    @Test fun segmentLabels() {
        assertEquals(listOf("VIP · 3", "Normal · 12", "Ruido · 1,2 mil"), CountLabels.segments(LevelCounts(3, 12, 1250)))
    }

    @Test fun segmentLabelsWithoutCountsYet() {
        assertEquals(listOf("VIP", "Normal", "Ruido"), CountLabels.segments(null))
    }
}
