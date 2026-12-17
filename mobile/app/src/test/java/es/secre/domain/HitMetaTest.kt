package es.secre.domain

import es.secre.core.api.SearchHit
import es.secre.core.api.SecreJson
import es.secre.core.time.ClockTimes
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import org.junit.Assert.assertEquals
import org.junit.Test

class HitMetaTest {
    private val meta = HitMeta(ClockTimes(Clock.fixed(Instant.parse("2026-12-17T11:00:00Z"), ZoneOffset.UTC)))

    private fun hit(json: String) = SecreJson.decodeFromString<SearchHit>(json)

    @Test fun doc() {
        val h = hit("""{"kind":"doc","id":1,"title":"C","modified_at":"2026-03-12T10:00:00Z","meta":{"folder":"Casa","path":"a.pdf"}}""")
        assertEquals("Documento · Casa · 12 mar", meta.of(h))
    }

    @Test fun docWithoutFolderOrDateDropsParts() {
        assertEquals("Documento", meta.of(hit("""{"kind":"doc","id":1}""")))
        assertEquals("Documento · Casa", meta.of(hit("""{"kind":"doc","id":1,"meta":{"folder":"Casa"}}""")))
    }

    @Test fun emailNameFromSenderWithBrackets() {
        val h = hit("""{"kind":"email","id":2,"meta":{"email_id":2,"sender":"Ana Ruiz <ana@x.com>","received_at":"2026-12-17T07:12:00Z"}}""")
        assertEquals("Correo · Ana Ruiz · 8:12", meta.of(h))
    }

    @Test fun emailBareAddress() {
        val h = hit("""{"kind":"email","id":2,"meta":{"sender":"ana@x.com","received_at":"2026-12-16T07:12:00Z"}}""")
        assertEquals("Correo · ana@x.com · Ayer", meta.of(h))
    }

    @Test fun emailBracketOnlyAddress() {
        val h = hit("""{"kind":"email","id":2,"meta":{"sender":"<ana@x.com>"}}""")
        assertEquals("Correo · ana@x.com", meta.of(h))
    }

    @Test fun eventTimed() {
        val h = hit("""{"kind":"event","id":3,"meta":{"start":"2026-12-18T09:30:00Z","all_day":false,"location":"Sala 2"}}""")
        assertEquals("Evento · Mañana 10:30 · Sala 2", meta.of(h))
    }

    @Test fun eventAllDayShowsDayOnly() {
        val h = hit("""{"kind":"event","id":3,"meta":{"start":"2026-12-20T23:00:00Z","all_day":true,"start_date":"2026-12-21"}}""")
        assertEquals("Evento · 21 dic", meta.of(h))
    }

    @Test fun eventWithoutLocationOrStart() {
        assertEquals("Evento · Hoy 13:00", meta.of(hit("""{"kind":"event","id":3,"meta":{"start":"2026-12-17T12:00:00Z","location":null}}""")))
        assertEquals("Evento", meta.of(hit("""{"kind":"event","id":3}""")))
    }

    @Test fun unknownKindBehavesLikeDoc() {
        assertEquals("Documento · X", meta.of(hit("""{"kind":"weird","id":1,"meta":{"folder":"X"}}""")))
    }

    @Test fun tileKind() {
        assertEquals(Tone.SKY, HitMeta.tile("doc"))
        assertEquals(Tone.PEACH, HitMeta.tile("email"))
        assertEquals(Tone.MINT, HitMeta.tile("event"))
        assertEquals(Tone.SKY, HitMeta.tile("whatever"))
    }
}
