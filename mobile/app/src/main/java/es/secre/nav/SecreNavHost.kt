package es.secre.nav

import androidx.compose.runtime.Composable
import androidx.compose.ui.window.DialogProperties
import androidx.navigation.NavHostController
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.dialog
import androidx.navigation.navDeepLink
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import androidx.navigation.toRoute
import es.secre.AppGraph
import es.secre.R
import es.secre.ui.pairing.PairingScreen
import es.secre.ui.pairing.PairingViewModel
import es.secre.ui.pairing.UnpairedScreen
import es.secre.ui.pairing.UnpairedUiState

/** All destinations; slices 3+ replace the placeholder bodies one by one. */
@Composable
fun SecreNavHost(navController: NavHostController, start: Any, graph: AppGraph) {
    val back: () -> Unit = { navController.popBackStack() }
    val closeSheet: () -> Unit = {
        if (!navController.popBackStack()) navController.navigate(Today)
    }
    NavHost(navController, startDestination = start) {
        // Tabs
        composable<Today> {
            TodayPlaceholder(onSettings = { navController.navigate(Settings) })
        }
        composable<Inbox> { PlaceholderScreen(R.string.screen_inbox, tab = TabKey.INBOX) }
        composable<Search> { PlaceholderScreen(R.string.screen_search, tab = TabKey.SEARCH) }
        composable<Rules> { PlaceholderScreen(R.string.screen_rules, tab = TabKey.RULES) }

        // Secondary screens
        composable<Settings> { PlaceholderScreen(R.string.screen_settings, onBack = back) }
        composable<Lists> { PlaceholderScreen(R.string.screen_lists, onBack = back) }
        composable<EmailDetail> { PlaceholderScreen(R.string.screen_email, onBack = back) }
        composable<RelatedMail> { PlaceholderScreen(R.string.screen_related_mail, onBack = back) }
        composable<RuleEditor> { PlaceholderScreen(R.string.screen_rule_editor, onBack = back) }
        composable<RunHistory> { PlaceholderScreen(R.string.screen_run_history, onBack = back) }

        // Sheets (dialog destinations over the previous screen)
        dialog<Voice>(
            deepLinks = listOf(navDeepLink { uriPattern = VOICE_DEEP_LINK }),
            dialogProperties = DialogProperties(usePlatformDefaultWidth = false),
        ) {
            SheetPlaceholder(R.string.sheet_voice, onDismiss = closeSheet)
        }
        dialog<Mode>(dialogProperties = DialogProperties(usePlatformDefaultWidth = false)) {
            SheetPlaceholder(R.string.sheet_mode, onDismiss = closeSheet)
        }

        // Gates
        composable<Pairing> {
            val viewModel: PairingViewModel = viewModel(
                factory = viewModelFactory {
                    initializer { PairingViewModel(graph.pairing, graph.serverUrlMemory, graph.clock, graph::announcePaired) }
                },
            )
            PairingScreen(viewModel)
        }
        composable<Unpaired> { entry ->
            UnpairedScreen(UnpairedUiState.from(entry.toRoute<Unpaired>().reason)) {
                navController.navigate(Pairing) { popUpTo<Unpaired> { inclusive = true } }
            }
        }
    }
}
