package es.secre.nav

import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.compose.runtime.DisposableEffect
import androidx.core.util.Consumer
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHostState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigation.NavController
import androidx.navigation.NavDestination
import androidx.navigation.NavDestination.Companion.hasRoute
import androidx.navigation.NavDestination.Companion.hierarchy
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import es.secre.AppGraph
import es.secre.R
import es.secre.ui.components.FloatingNavBar
import es.secre.ui.components.LocalBanner
import es.secre.ui.components.SecreSnackbarHost
import es.secre.ui.components.VoiceFab
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow

/** Emits the tab that was re-selected while active; tab screens scroll their list to the top. */
val LocalTabReselect = staticCompositionLocalOf<SharedFlow<TabKey>> { MutableSharedFlow() }

/** Bottom content padding tab lists must apply so the bar and FAB never hide the last item. */
val LocalTabBottomPadding = staticCompositionLocalOf { 180.dp }

/** Single place for transient messages (`SecreSnackbarHost`). */
val LocalSnackbarHost = staticCompositionLocalOf { SnackbarHostState() }

private tailrec fun Context.findComponentActivity(): ComponentActivity? = when (this) {
    is ComponentActivity -> this
    is ContextWrapper -> baseContext.findComponentActivity()
    else -> null
}

private fun NavDestination?.tabKey(): TabKey? =
    this?.hierarchy?.firstNotNullOfOrNull { d -> TabKey.entries.firstOrNull { d.hasRoute(it.route::class) } }

private fun NavDestination?.isSheet(): Boolean = this != null && (hasRoute<Voice>() || hasRoute<Mode>())

private fun NavController.openTab(tab: TabKey) = navigate(tab.route) {
    popUpTo<Today> { saveState = true }
    launchSingleTop = true
    restoreState = true
}

/**
 * Navigation shell: NavHost plus the floating nav bar and voice FAB, drawn over the 4 tab screens only
 * (and kept under the Voice/Mode sheets) in a plain `Box` with no Scaffold bottom bar.
 */
@Composable
fun SecreShell(graph: AppGraph) {
    val colors = LocalSecreColors.current
    val navController = rememberNavController()
    val paired by graph.isPaired.collectAsStateWithLifecycle()
    val banner by graph.banner.collectAsStateWithLifecycle()
    val start = remember { startDestinationFor(paired) }
    val reselects = remember { MutableSharedFlow<TabKey>(extraBufferCapacity = 1) }
    val snackbarHost = remember { SnackbarHostState() }

    val entry by navController.currentBackStackEntryAsState()
    val destination = entry?.destination
    val currentTab = destination.tabKey()
    val onSheet = destination.isSheet()
    // Under a sheet the tab behind it stays selected.
    val shownTab = currentTab ?: if (onSheet) navController.previousBackStackEntry?.destination.tabKey() ?: TabKey.TODAY else null
    val showChrome = showsNavChrome(onTab = currentTab != null, onSheet = onSheet)

    val context = LocalContext.current

    // singleTop activity: a deep link (`secre://voice?...`) for an already running app lands here, not in onCreate.
    DisposableEffect(navController, context) {
        val activity = context.findComponentActivity()
        val listener = Consumer<Intent> { navController.handleDeepLink(it) }
        activity?.addOnNewIntentListener(listener)
        onDispose { activity?.removeOnNewIntentListener(listener) }
    }

    // Any unpair (REST 401 today, WebSocket in slice 4): show Unpaired(reason) with an empty back stack.
    LaunchedEffect(graph) {
        graph.session.unpairEvents.collect { reason ->
            navController.navigate(Unpaired(reason.name)) { popUpTo(navController.graph.id) { inclusive = true } }
        }
    }
    // Resolved in composition (lint: LocalContextGetResourceValueCall); formatted when the event arrives.
    val pairingSuccess = stringResource(R.string.pairing_success)
    val unpairOffline = stringResource(R.string.settings_unpair_offline)
    LaunchedEffect(graph) {
        graph.pairedAnnouncements.collect { name ->
            snackbarHost.showSnackbar(pairingSuccess.format(name))
        }
    }

    LaunchedEffect(graph) {
        graph.unpairNotices.collect { name ->
            snackbarHost.showSnackbar(unpairOffline.format(name), duration = SnackbarDuration.Long)
        }
    }

    // Gate: once paired, leave the pairing screen.

    LaunchedEffect(paired) {
        if (paired && navController.currentDestination?.hasRoute<Pairing>() == true) {
            navController.navigate(Today) { popUpTo<Pairing> { inclusive = true } }
        }
    }

    BackHandler(enabled = backAction(currentTab) == BackAction.GO_TO_TODAY) { navController.openTab(TabKey.TODAY) }

    val gestureInset: Dp = WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding()

    Box(Modifier.fillMaxSize().background(colors.background)) {
        CompositionLocalProvider(
            LocalBanner provides banner,
            LocalTabReselect provides reselects,
            LocalTabBottomPadding provides tabContentBottomPadding(gestureInset),
            LocalSnackbarHost provides snackbarHost,
        ) {
            SecreNavHost(navController, start, graph)
        }
        if (showChrome && shownTab != null) {
            VoiceFab(
                onClick = { navController.navigate(Voice()) { launchSingleTop = true } },
                modifier = Modifier
                    .align(Alignment.BottomEnd)
                    .padding(end = SecreDimens.fabRight, bottom = SecreDimens.fabBottom + gestureInset),
            )
            FloatingNavBar(
                selected = shownTab,
                onSelect = { target ->
                    when (tabSelectAction(currentTab, target)) {
                        TabAction.SCROLL_TO_TOP -> reselects.tryEmit(target)
                        TabAction.SWITCH -> navController.openTab(target)
                    }
                },
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .padding(
                        start = SecreDimens.navInsetX,
                        end = SecreDimens.navInsetX,
                        bottom = SecreDimens.navInsetBottom + gestureInset,
                    ),
            )
        }
        SecreSnackbarHost(
            snackbarHost,
            Modifier
                .align(Alignment.BottomCenter)
                .padding(bottom = if (showChrome) SecreDimens.navInsetBottom + SecreDimens.navBarHeight + 8.dp + gestureInset else gestureInset),
        )
    }
}
