package es.secre.nav

import androidx.annotation.StringRes
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import es.secre.R
import es.secre.ui.components.BannerSlot
import es.secre.ui.components.RoundIconButton
import es.secre.ui.components.ScreenHeader
import es.secre.ui.components.StateBox
import es.secre.ui.components.StateKind
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens

/**
 * Stand-in body for every destination until its slice lands. Tab screens apply the shell's bottom padding
 * and scroll to top when their tab is re-selected.
 */
@Composable
fun PlaceholderScreen(
    @StringRes title: Int,
    modifier: Modifier = Modifier,
    tab: TabKey? = null,
    onBack: (() -> Unit)? = null,
    headerAction: (@Composable () -> Unit)? = null,
) {
    val listState = rememberLazyListState()
    if (tab != null) {
        val reselects = LocalTabReselect.current
        LaunchedEffect(reselects, tab) {
            reselects.collect { if (it == tab) listState.animateScrollToItem(0) }
        }
    }
    val bottom = if (tab != null) LocalTabBottomPadding.current else 24.dp
    Column(modifier.fillMaxSize().statusBarsPadding()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (onBack != null) {
                RoundIconButton(R.drawable.ic_back, stringResource(R.string.back), onBack, Modifier.padding(start = 8.dp))
            }
            Box(Modifier.weight(1f)) { ScreenHeader(stringResource(title), action = headerAction) }
        }
        LazyColumn(
            state = listState,
            contentPadding = PaddingValues(start = SecreDimens.screenX, end = SecreDimens.screenX, bottom = bottom),
            verticalArrangement = Arrangement.spacedBy(SecreDimens.listGap),
        ) {
            item { BannerSlot() }
            item { StateBox(StateKind.Empty, stringResource(R.string.placeholder_message)) }
        }
    }
}

@Composable
fun TodayPlaceholder(onSettings: () -> Unit) {
    PlaceholderScreen(
        title = R.string.screen_today,
        tab = TabKey.TODAY,
        headerAction = {
            RoundIconButton(R.drawable.ic_settings, stringResource(R.string.settings_action), onSettings)
        },
    )
}

/** Bottom sheet stand-in (Voice, Mode): scrim dismisses, content card sits at the bottom. */
@Composable
fun SheetPlaceholder(@StringRes title: Int, onDismiss: () -> Unit) {
    val colors = LocalSecreColors.current
    Box(
        Modifier.fillMaxSize().clickable(onClick = onDismiss),
        contentAlignment = Alignment.BottomCenter,
    ) {
        Column(
            Modifier
                .fillMaxWidth()
                .background(colors.surface, RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp))
                .clickable(enabled = false) {}
                .navigationBarsPadding()
                .padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            ScreenHeader(stringResource(title))
            StateBox(StateKind.Empty, stringResource(R.string.placeholder_message))
        }
    }
}
