package es.secre.ui.search

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.Text
import androidx.compose.foundation.layout.Box
import androidx.compose.ui.Alignment
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import es.secre.AppGraph
import es.secre.R
import es.secre.core.speech.AndroidDictation
import es.secre.core.time.ClockTimes
import es.secre.domain.HitMeta
import es.secre.domain.SnippetParser
import es.secre.nav.LocalSnackbarHost
import es.secre.nav.LocalTabBottomPadding
import es.secre.nav.LocalTabReselect
import es.secre.nav.TabKey
import es.secre.core.api.SearchHit
import es.secre.ui.common.rememberLoadErrorText
import es.secre.ui.common.openExternal
import es.secre.ui.common.text
import es.secre.ui.components.AvatarTile
import es.secre.ui.components.BannerSlot
import es.secre.ui.components.FilterChips
import es.secre.ui.components.SearchField
import es.secre.ui.components.SecreBubble
import es.secre.ui.components.TextAction
import es.secre.ui.components.StateBox
import es.secre.ui.components.StateKind
import es.secre.ui.components.colors
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType

class SearchActions(val onEmail: (Long) -> Unit)

@Composable
fun SearchScreen(graph: AppGraph, actions: SearchActions) {
    val context = LocalContext.current
    val appContext = context.applicationContext
    val vm: SearchViewModel = viewModel(
        factory = viewModelFactory {
            initializer { SearchViewModel(ApiSearchData(graph.api), AndroidDictation(appContext), graph.clock) }
        },
    )
    val state by vm.state.collectAsStateWithLifecycle()
    val times = remember(graph.clock) { ClockTimes(graph.clock) }
    val hitMeta = remember(times) { HitMeta(times) }

    val snackbar = LocalSnackbarHost.current
    val noApp = stringResource(R.string.open_link_failed)
    val gone = stringResource(R.string.search_doc_gone)
    val noSpeech = stringResource(R.string.search_no_speech)
    val dictUnavailable = stringResource(R.string.search_dictation_unavailable)
    val dictFailed = stringResource(R.string.search_dictation_failed)
    val micDenied = stringResource(R.string.search_mic_denied)
    val loadErrorText = rememberLoadErrorText()
    LaunchedEffect(vm) {
        vm.events.collect { event ->
            val message = when (event) {
                is SearchEvent.OpenUrl -> if (openExternal(context, event.url)) null else noApp
                is SearchEvent.OpenEmail -> { actions.onEmail(event.id); null }
                SearchEvent.DocGone -> gone
                SearchEvent.NoSpeech -> noSpeech
                SearchEvent.DictationUnavailable -> dictUnavailable
                SearchEvent.DictationFailed -> dictFailed
                SearchEvent.MicDenied -> micDenied
                is SearchEvent.Failed -> loadErrorText(event.error)
            }
            if (message != null) snackbar.showSnackbar(message, duration = SnackbarDuration.Short)
        }
    }

    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) vm.onMic() else vm.dictationDenied()
    }
    val onMic = {
        val granted = ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        if (granted || state.dictating) vm.onMic() else permission.launch(Manifest.permission.RECORD_AUDIO)
    }

    val chipLabels = listOf(
        stringResource(R.string.search_chip_all),
        stringResource(R.string.search_chip_docs),
        stringResource(R.string.search_chip_mails),
        stringResource(R.string.search_chip_events),
    )
    val listState = rememberLazyListState()
    val reselects = LocalTabReselect.current
    LaunchedEffect(reselects) { reselects.collect { if (it == TabKey.SEARCH) listState.animateScrollToItem(0) } }
    LaunchedEffect(state.searchedQuery, state.kind) { listState.scrollToItem(0) }
    val hits by rememberUpdatedState(state.hits)
    LaunchedEffect(listState) {
        snapshotFlow { listState.layoutInfo.visibleItemsInfo.lastOrNull { it.key is String }?.index }.collect { index ->
            // item 0 is the banner slot; hits start at index 1
            if (index != null && index >= 1 && hits.isNotEmpty()) vm.onVisibleIndex(index - 1)
        }
    }

    Column(Modifier.fillMaxSize().statusBarsPadding()) {
        Column(
            Modifier.padding(horizontal = SecreDimens.screenX),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            SearchField(
                value = state.query,
                onChange = vm::onQueryChange,
                onMic = onMic,
                label = stringResource(R.string.screen_search),
                hint = stringResource(R.string.search_placeholder),
                onSearch = vm::retry,
                dictating = state.dictating,
            )
            (state.problem as? SearchProblem.Syntax)?.let {
                Text(
                    it.message,
                    style = SecreType.caption,
                    color = LocalSecreColors.current.onSurface,
                    modifier = Modifier.padding(horizontal = 16.dp),
                )
            }
            FilterChips(
                options = chipLabels,
                selected = SearchKind.entries.indexOf(state.kind),
                onSelect = { vm.onKind(SearchKind.entries[it]) },
            )
        }
        LazyColumn(
            state = listState,
            contentPadding = PaddingValues(
                start = SecreDimens.screenX, end = SecreDimens.screenX, top = 12.dp, bottom = LocalTabBottomPadding.current,
            ),
            verticalArrangement = Arrangement.spacedBy(SecreDimens.listGap),
        ) {
            item(key = "banner") { BannerSlot() }
            val problem = state.problem
            when {
                problem == SearchProblem.Disabled -> item(key = "disabled") {
                    StateBox(StateKind.Disabled, stringResource(R.string.search_disabled))
                }
                problem is SearchProblem.Load -> item(key = "error") {
                    StateBox(
                        StateKind.Error,
                        problem.error.text(),
                        actionLabel = stringResource(R.string.load_retry),
                        onAction = vm::retry,
                    )
                }
                problem is SearchProblem.Syntax -> Unit
                state.query.trim().length < SearchViewModel.MIN_QUERY -> item(key = "hint") {
                    SecreBubble(AnnotatedString(stringResource(R.string.search_hint_bubble)), small = true)
                }
                state.loading && state.hits.isEmpty() -> item(key = "loading") {
                    StateBox(StateKind.Loading, stringResource(R.string.search_loading))
                }
                state.searched && state.hits.isEmpty() -> item(key = "empty") {
                    StateBox(StateKind.Empty, stringResource(R.string.search_empty, state.searchedQuery))
                }
                else -> {
                    itemsIndexed(state.hits, key = { _, h -> "${h.kind}:${h.id}" }) { _, hit ->
                        HitCard(hit, hitMeta.of(hit), onClick = { vm.onHit(hit) })
                    }
                    if (state.loadingMore) item(key = "more") { StateBox(StateKind.Loading, stringResource(R.string.search_loading_more)) }
                    if (state.loadMoreFailed) {
                        item(key = "more-retry") {
                            Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) { TextAction(stringResource(R.string.load_retry), vm::retryLoadMore) }
                        }
                    }
                }
            }
        }
    }
}

private fun iconFor(kind: String) = when (kind) {
    "email" -> R.drawable.ic_mail
    "event" -> R.drawable.ic_calendar
    else -> R.drawable.ic_document
}

@Composable
private fun HitCard(hit: SearchHit, meta: String, onClick: () -> Unit) {
    val colors = LocalSecreColors.current
    val tone = HitMeta.tile(hit.kind).colors()
    val snippet = highlighted(hit.snippet)
    val enabled = hit.kind != "event" || !hit.url.isNullOrBlank()
    val description = stringResource(R.string.search_hit_description, hit.title, meta, snippet.text)
    Row(
        Modifier
            .fillMaxWidth()
            .clip(SecreShapes.listCard)
            .background(colors.surface)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .clearAndSetSemantics { contentDescription = description }
            .padding(SecreDimens.listCardPadding),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        AvatarTile(tone.container, tone.content, icon = iconFor(hit.kind))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(
                hit.title,
                style = SecreType.itemTitle,
                color = colors.onSurface,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            if (meta.isNotEmpty()) {
                Text(
                    meta,
                    style = SecreType.meta.copy(fontWeight = FontWeight.SemiBold),
                    color = colors.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            if (snippet.isNotEmpty()) {
                Text(
                    snippet,
                    style = SecreType.bodySmall.copy(fontSize = SecreType.caption.fontSize, lineHeight = SecreType.bodySmall.lineHeight * 19 / 20, fontWeight = FontWeight.Normal),
                    color = colors.onSurface,
                    maxLines = 3,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

/** `<mark>` spans become a lilac background + onLilac bold text; never HTML. Radius/padding are not expressible in a SpanStyle. */
@Composable
private fun highlighted(snippetHtml: String): AnnotatedString {
    val colors = LocalSecreColors.current
    return remember(snippetHtml, colors) {
        buildAnnotatedString {
            SnippetParser.parse(snippetHtml).forEach { seg ->
                if (seg.highlighted) {
                    withStyle(SpanStyle(background = colors.lilac, color = colors.onLilac, fontWeight = FontWeight.Bold)) { append(seg.text) }
                } else {
                    append(seg.text)
                }
            }
        }
    }
}
