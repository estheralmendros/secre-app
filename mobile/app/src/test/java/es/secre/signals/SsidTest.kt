package es.secre.signals

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SsidTest {
    @Test fun stripsQuotes() = assertEquals("MiCasa_5G", normalizeSsid("\"MiCasa_5G\""))
    @Test fun keepsPlainNames() = assertEquals("MiCasa_5G", normalizeSsid("MiCasa_5G"))
    @Test fun keepsInnerQuotes() = assertEquals("Bar \"Pepe\" wifi", normalizeSsid("\"Bar \"Pepe\" wifi\""))
    @Test fun unknownSsidIsNull() {
        assertNull(normalizeSsid("<unknown ssid>"))
        assertNull(normalizeSsid("\"<unknown ssid>\""))
        assertNull(normalizeSsid("<UNKNOWN SSID>"))
    }
    @Test fun emptyAndNullAreNull() {
        assertNull(normalizeSsid(null))
        assertNull(normalizeSsid(""))
        assertNull(normalizeSsid("\"\""))
        assertNull(normalizeSsid("   "))
    }
    @Test fun aSingleQuoteCharacterIsNotAName() {
        assertNull(normalizeSsid("\""))
    }
}
