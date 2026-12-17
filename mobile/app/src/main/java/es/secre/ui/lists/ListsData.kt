package es.secre.ui.lists

import es.secre.core.api.ApiClient
import es.secre.core.api.ListChangeResult
import es.secre.ui.inbox.QuickActions

/** What Listas reads and writes; a seam so the ViewModel is tested without HTTP. */
interface ListsData {
    suspend fun values(name: String): List<String>
    suspend fun change(change: QuickActions.ListChange): ListChangeResult
}

class ApiListsData(private val api: ApiClient) : ListsData {
    override suspend fun values(name: String) = api.listValues(name).values
    override suspend fun change(change: QuickActions.ListChange) = api.changeList(change.list, change.add, change.remove)
}
