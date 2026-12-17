package es.secre.ui.search

import es.secre.core.api.SearchHit
import java.time.Duration
import java.time.Instant
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Test

class SearchTapTest {
    private val t0 = Instant.parse("2026-12-09T10:00:00Z")

    private fun doc(id: Long, url: String? = "/api/v1/search/files/$id?sig=x") = SearchHit("doc", id, url = url)

    @Test fun freshDocOpensItsUrl() {
        assertEquals(SearchTap.Action.Open("/api/v1/search/files/1?sig=x"), SearchTap.forHit(doc(1), t0, t0.plusSeconds(60)))
    }

    @Test fun docOlderThanTenMinutesNeedsARefresh() {
        assertEquals(SearchTap.Action.Refresh, SearchTap.forHit(doc(1), t0, t0.plus(Duration.ofMinutes(10)).plusSeconds(1)))
        assertEquals(SearchTap.Action.Open("/api/v1/search/files/1?sig=x"), SearchTap.forHit(doc(1), t0, t0.plus(Duration.ofMinutes(10))))
    }

    @Test fun docWithoutUrlIsDisabled() {
        assertEquals(SearchTap.Action.None, SearchTap.forHit(doc(1, url = null), t0, t0))
    }

    @Test fun eventOpensItsLinkEvenWhenStaleAndIsDisabledWithoutOne() {
        val e = SearchHit("event", 5, url = "https://calendar.google.com/e/5")
        assertEquals(SearchTap.Action.Open("https://calendar.google.com/e/5"), SearchTap.forHit(e, t0, t0.plus(Duration.ofHours(1))))
        assertEquals(SearchTap.Action.None, SearchTap.forHit(SearchHit("event", 6), t0, t0))
    }

    @Test fun emailOpensDetailByMetaEmailId() {
        val m = SearchHit("email", 9, meta = JsonObject(mapOf("email_id" to JsonPrimitive(42))))
        assertEquals(SearchTap.Action.Email(42), SearchTap.forHit(m, t0, t0.plus(Duration.ofHours(1))))
        assertEquals(SearchTap.Action.None, SearchTap.forHit(SearchHit("email", 9), t0, t0))
    }

    @Test fun freshResultsUseTheNewUrlOfTheSameId() {
        val fresh = listOf(doc(2, "/new2"), doc(1, "/new1"))
        assertEquals(SearchTap.Action.Open("/new1"), SearchTap.afterRefresh(1, fresh))
    }

    @Test fun missingIdAfterRefreshIsGone() {
        assertEquals(SearchTap.Action.Gone, SearchTap.afterRefresh(1, listOf(doc(2))))
        assertEquals(SearchTap.Action.Gone, SearchTap.afterRefresh(1, listOf(SearchHit("event", 1, url = "x"))))
    }
}
