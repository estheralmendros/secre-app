package es.secre.ui.today

import es.secre.core.api.ApiClient
import es.secre.core.api.CalendarNext
import es.secre.core.api.CalendarToday
import es.secre.core.api.ContextDto
import es.secre.core.api.InboxPage
import es.secre.core.api.Level

/** What Hoy reads; a seam so the ViewModel is tested without HTTP. */
interface TodayData {
    suspend fun next(): CalendarNext
    suspend fun today(): CalendarToday

    /** The 20 newest VIP emails. */
    suspend fun vip(): InboxPage
    suspend fun context(): ContextDto
}

class ApiTodayData(private val api: ApiClient) : TodayData {
    override suspend fun next() = api.calendarNext()
    override suspend fun today() = api.calendarToday()
    override suspend fun vip() = api.inbox(Level.VIP, null, TodayPresenter.VIP_LIMIT)
    override suspend fun context() = api.context()
}
