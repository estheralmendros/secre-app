package es.secre.ui.search

import es.secre.core.api.SearchHit
import java.time.Duration
import java.time.Instant
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.longOrNull

/** Pure decision of what a tap on a result does (prd3 §4 item 5). URLs are still server-relative here. */
object SearchTap {
    /** Signed doc links live 15 min; results older than this are re-fetched before opening. */
    val STALE_AFTER: Duration = Duration.ofMinutes(10)

    sealed interface Action {
        data class Open(val url: String) : Action
        data class Email(val id: Long) : Action
        /** Re-run the search, then decide with [afterRefresh]. */
        data object Refresh : Action
        data object Gone : Action
        /** Nothing to open (event without link, doc without url, email without id). */
        data object None : Action
    }

    fun forHit(hit: SearchHit, loadedAt: Instant, now: Instant): Action = when (hit.kind) {
        "email" -> (hit.meta["email_id"] as? JsonPrimitive)?.longOrNull?.let { Action.Email(it) } ?: Action.None
        "event" -> hit.url?.takeIf { it.isNotBlank() }?.let { Action.Open(it) } ?: Action.None
        else -> when {
            hit.url.isNullOrBlank() -> Action.None
            Duration.between(loadedAt, now) > STALE_AFTER -> Action.Refresh
            else -> Action.Open(hit.url)
        }
    }

    /** After re-running the search: the fresh url of the same doc id, or [Action.Gone]. */
    fun afterRefresh(docId: Long, fresh: List<SearchHit>): Action {
        val url = fresh.firstOrNull { it.kind == "doc" && it.id == docId }?.url
        return if (url.isNullOrBlank()) Action.Gone else Action.Open(url)
    }
}
