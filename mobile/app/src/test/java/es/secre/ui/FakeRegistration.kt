package es.secre.ui

import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic

/** Shared `RefreshRegistration` fake for the ViewModel tests: records visibility and closing. */
class FakeRegistration : RefreshRegistration {
    var visible: Boolean? = null
    var closed = false
    override fun setVisible(visible: Boolean) { this.visible = visible }
    override suspend fun reloadNow(topics: Set<Topic>) {}
    override fun isStale(topic: Topic) = false
    override fun close() { closed = true }
}
