package es.secre.core.live

import org.junit.Assert.assertEquals
import org.junit.Test

class WsMessageTest {
    @Test fun authOk() = assertEquals(WsMessage.AuthOk, WsMessage.parse("""{"type":"auth_ok","device_id":3}"""))

    @Test fun pingAndUnknownAreIgnored() {
        assertEquals(WsMessage.Ignored, WsMessage.parse("""{"type":"ping"}"""))
        assertEquals(WsMessage.Ignored, WsMessage.parse("""{"type":"something_new","x":1}"""))
        assertEquals(WsMessage.Ignored, WsMessage.parse("not json"))
        assertEquals(WsMessage.Ignored, WsMessage.parse("[1]"))
        assertEquals(WsMessage.Ignored, WsMessage.parse("""{"nope":1}"""))
    }

    @Test fun notification() =
        assertEquals(WsMessage.Notification, WsMessage.parse("""{"type":"notification","title":"x","message":"y"}"""))

    @Test fun changedKeepsKnownTopicsOnly() {
        val m = WsMessage.parse("""{"type":"changed","ts":"2026-12-16T07:12:06Z","topics":["inbox","runs","future"]}""")
        assertEquals(WsMessage.Changed(setOf(Topic.INBOX, Topic.RUNS)), m)
    }

    @Test fun changedWithoutKnownTopicsIsIgnored() {
        assertEquals(WsMessage.Ignored, WsMessage.parse("""{"type":"changed","topics":["future"]}"""))
        assertEquals(WsMessage.Ignored, WsMessage.parse("""{"type":"changed"}"""))
    }
}
