package es.secre.ui.editor

import es.secre.core.api.ApiClient
import es.secre.core.api.RulePut
import es.secre.core.api.RulesPage

/** What the editor reads and writes; a seam so the ViewModel is tested without HTTP. */
interface RuleEditorData {
    suspend fun rules(): RulesPage
    suspend fun put(id: String, yaml: String): RulePut
}

class ApiRuleEditorData(private val api: ApiClient) : RuleEditorData {
    override suspend fun rules(): RulesPage = api.rules()
    override suspend fun put(id: String, yaml: String): RulePut = api.putRule(id, yaml)
}
