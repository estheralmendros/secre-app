package es.secre.core.auth

import org.junit.Assert.assertEquals
import org.junit.Test

class PairingPayloadTest {
    private fun ok(p: PairingParse) = (p as PairingParse.Ok).payload
    private fun err(p: PairingParse) = (p as PairingParse.Failed).error

    @Test fun validQr() {
        val p = ok(PairingPayloads.parseQr("""{"v":1,"url":"https://pi.tail1234.ts.net:8443","code":"ABCD2345"}"""))
        assertEquals(PairingPayload("https://pi.tail1234.ts.net:8443", "ABCD2345"), p)
        assertEquals("ABCD-2345", p.displayCode)
    }

    @Test fun trailingSlashRemovedAndCodeNormalized() {
        val p = ok(PairingPayloads.parseQr("""{"v":1,"url":"https://pi.ts.net:8443/","code":"abcd-2345"}"""))
        assertEquals("https://pi.ts.net:8443", p.url)
        assertEquals("ABCD2345", p.code)
    }

    @Test fun otherVersionRejected() {
        assertEquals(
            "Este código es de otra versión del asistente.",
            err(PairingPayloads.parseQr("""{"v":2,"url":"https://a.ts.net","code":"ABCD2345"}""")).message,
        )
    }

    @Test fun httpRejected() {
        assertEquals(
            PairingPayloadError.INSECURE_URL,
            err(PairingPayloads.parseQr("""{"v":1,"url":"http://pi:8001","code":"ABCD2345"}""")),
        )
    }

    @Test fun badUrls() {
        listOf("https://a.ts.net/?x=1", "https://a.ts.net/#f", "ftp://a", "", "https://").forEach {
            val e = PairingPayloads.parseQr("""{"v":1,"url":"$it","code":"ABCD2345"}""")
            assert(e is PairingParse.Failed) { it }
        }
    }

    @Test fun badAlphabetAndLength() {
        listOf("ABCD234I", "ABCD234U", "ABCD234", "ABCD23456", "ABCD 23!5").forEach {
            assertEquals(it, PairingPayloadError.BAD_CODE, err(PairingPayloads.parseQr("""{"v":1,"url":"https://a.ts.net","code":"$it"}""")))
        }
    }

    @Test fun notJson() {
        assertEquals(PairingPayloadError.NOT_A_SECRE_CODE, err(PairingPayloads.parseQr("hola")))
        assertEquals(PairingPayloadError.NOT_A_SECRE_CODE, err(PairingPayloads.parseQr("[1]")))
        assertEquals(PairingPayloadError.NOT_A_SECRE_CODE, err(PairingPayloads.parseQr("""{"x":1}""")))
    }

    @Test fun manualEntryNormalizes() {
        val p = ok(PairingPayloads.parseManual("  pi.ts.net:8443/ ", "abcd 2345"))
        assertEquals(PairingPayload("https://pi.ts.net:8443", "ABCD2345"), p)
        assertEquals(PairingPayloadError.INSECURE_URL, err(PairingPayloads.parseManual("http://pi.ts.net", "ABCD-2345")))
        assertEquals(PairingPayloadError.BAD_CODE, err(PairingPayloads.parseManual("https://pi.ts.net", "ABCD-23")))
    }
}
