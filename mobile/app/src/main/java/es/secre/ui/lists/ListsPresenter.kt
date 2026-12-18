package es.secre.ui.lists

import es.secre.R
import es.secre.ui.common.UiText
import java.util.Locale

object ListsPresenter {
    const val FILTER_THRESHOLD = 20

    /** "VIP · n"; plain names until the counts are known. */
    fun labels(values: Map<ListKind, List<String>>): List<UiText> = listOf(
        ListKind.VIP to R.string.lists_tab_vip, ListKind.MUTED to R.string.lists_tab_muted, ListKind.PATTERNS to R.string.lists_tab_patterns,
    ).map { (kind, name) ->
        val label = UiText.Res(name)
        values[kind]?.let { UiText.Res(R.string.lists_tab_with_count, label, it.size) } ?: label
    }

    fun rows(kind: ListKind, values: List<String>, filter: String): List<ListRow> {
        val needle = filter.trim().lowercase(Locale.ROOT)
        return values
            .filter { needle.isEmpty() || it.lowercase(Locale.ROOT).contains(needle) }
            .map { ListRow(it, if (kind == ListKind.MUTED) ListValueValidator.hint(it) else null) }
    }
}
