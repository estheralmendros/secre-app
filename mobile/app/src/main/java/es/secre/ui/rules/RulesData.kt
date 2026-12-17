package es.secre.ui.rules

import es.secre.core.api.ApiClient
import es.secre.core.api.ContextDto
import es.secre.core.api.RuleItem
import es.secre.core.api.RulesPage
import es.secre.core.api.RunsPage

/** What Reglas reads and writes; a seam so the ViewModel is tested without HTTP. */
interface RulesData {
    suspend fun rules(): RulesPage

    /** The 2 latest runs that did something (`ok`, `error`, `dry_run`). */
    suspend fun runs(): RunsPage

    /** Only for the mode names of the run phrases. */
    suspend fun context(): ContextDto
    suspend fun toggle(id: String): RuleItem
}

class ApiRulesData(private val api: ApiClient) : RulesData {
    override suspend fun rules() = api.rules()
    override suspend fun runs() = api.runs(null, WHY_STATUSES, null, RulesPresenter.WHY_LIMIT)
    override suspend fun context() = api.context()
    override suspend fun toggle(id: String) = api.toggleRule(id)

    private companion object {
        val WHY_STATUSES = setOf("ok", "error", "dry_run")
    }
}
