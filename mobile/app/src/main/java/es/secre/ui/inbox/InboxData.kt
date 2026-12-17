package es.secre.ui.inbox

import es.secre.core.api.ApiClient
import es.secre.core.api.EmailDetail
import es.secre.core.api.InboxPage
import es.secre.core.api.Level
import es.secre.core.api.ListChangeResult

/** What Bandeja reads and writes; a seam so the ViewModel is tested without HTTP. */
interface InboxData {
    suspend fun page(level: Level, beforeId: Long?, limit: Int): InboxPage
    suspend fun detail(id: Long): EmailDetail
    suspend fun change(change: QuickActions.ListChange): ListChangeResult
}

class ApiInboxData(private val api: ApiClient) : InboxData {
    override suspend fun page(level: Level, beforeId: Long?, limit: Int) = api.inbox(level, beforeId, limit)
    override suspend fun detail(id: Long) = api.email(id)
    override suspend fun change(change: QuickActions.ListChange) = api.changeList(change.list, change.add, change.remove)
}
