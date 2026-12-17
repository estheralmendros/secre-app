package es.secre.domain

import org.junit.Assert.assertEquals
import org.junit.Test

class GreetingTest {
    @Test fun boundaries() {
        assertEquals("Buenas noches", Greeting.forHour(0))
        assertEquals("Buenas noches", Greeting.forHour(5))
        assertEquals("Buenos días", Greeting.forHour(6))
        assertEquals("Buenos días", Greeting.forHour(13))
        assertEquals("Buenas tardes", Greeting.forHour(14))
        assertEquals("Buenas tardes", Greeting.forHour(20))
        assertEquals("Buenas noches", Greeting.forHour(21))
        assertEquals("Buenas noches", Greeting.forHour(23))
    }

    @Test fun usesMadridHour() {
        // 05:30Z in December is 06:30 Madrid; in July it is 07:30 Madrid.
        assertEquals("Buenos días", Greeting.at(java.time.Instant.parse("2026-12-17T05:30:00Z")))
        assertEquals("Buenas noches", Greeting.at(java.time.Instant.parse("2026-12-17T04:59:00Z")))
        assertEquals("Buenos días", Greeting.at(java.time.Instant.parse("2026-07-17T04:30:00Z")))
        assertEquals("Buenas tardes", Greeting.at(java.time.Instant.parse("2026-07-17T18:59:00Z")))
        assertEquals("Buenas noches", Greeting.at(java.time.Instant.parse("2026-07-17T19:00:00Z")))
    }
}
