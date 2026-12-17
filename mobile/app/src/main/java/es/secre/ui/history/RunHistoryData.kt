package es.secre.ui.history

import es.secre.core.api.ApiClient
import es.secre.core.api.ContextDto
import es.secre.core.api.RulesPage
import es.secre.core.api.RunsPage

class ApiRunHistoryData(private val api: ApiClient) : RunHistoryData {
    override suspend fun runs(rule: String?, statuses: Set<String>?, before: Long?, limit: Int): RunsPage =
        api.runs(rule, statuses, before, limit)

    override suspend fun rules(): RulesPage = api.rules()
    override suspend fun context(): ContextDto = api.context()
}
