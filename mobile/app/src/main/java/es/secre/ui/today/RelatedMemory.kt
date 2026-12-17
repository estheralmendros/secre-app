package es.secre.ui.today

import es.secre.core.api.RelatedEmail
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/** The `related` list of the last `calendar/next` response; "Correos relacionados" reads it (no extra request). */
data class RelatedSnapshot(val meetingTitle: String, val items: List<RelatedEmail>)

class RelatedMemory {
    private val _state = MutableStateFlow<RelatedSnapshot?>(null)
    val state: StateFlow<RelatedSnapshot?> get() = _state

    fun set(snapshot: RelatedSnapshot?) {
        _state.value = snapshot
    }
}
