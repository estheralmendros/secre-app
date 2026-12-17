package es.secre.ui.search

import es.secre.core.api.ApiClient
import es.secre.core.api.Kind
import es.secre.core.api.SearchPage

/** What Buscar reads; a seam so the ViewModel is tested without HTTP. */
interface SearchData {
    suspend fun search(q: String, kinds: Set<Kind>, offset: Int, limit: Int): SearchPage

    /** Server-relative signed link to a full URL string. */
    fun absolute(url: String): String
}

class ApiSearchData(private val api: ApiClient) : SearchData {
    override suspend fun search(q: String, kinds: Set<Kind>, offset: Int, limit: Int) = api.search(q, kinds, offset, limit)
    override fun absolute(url: String): String = api.absolute(url).toString()
}
