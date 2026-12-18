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
import es.secre.core.auth.RePair
import es.secre.ui.mode.ModeSheet
import es.secre.ui.voice.VoiceSheet
import es.secre.ui.pairing.PairingScreen
import es.secre.ui.pairing.PairingViewModel
import es.secre.ui.pairing.RePairPlan
import es.secre.ui.pairing.UnpairedScreen
import es.secre.ui.pairing.UnpairedUiState
import es.secre.ui.editor.RuleEditorScreen
import es.secre.ui.email.EmailDetailScreen
import es.secre.ui.history.RunHistoryScreen
import es.secre.ui.inbox.InboxActions
import es.secre.ui.inbox.InboxScreen
import es.secre.ui.lists.ListsScreen
import es.secre.ui.rules.RulesActions
import es.secre.ui.rules.RulesScreen
import es.secre.ui.search.SearchActions
import es.secre.ui.settings.SettingsScreen
import es.secre.ui.search.SearchScreen
import es.secre.ui.today.RelatedMailScreen
import es.secre.ui.today.TodayActions
import es.secre.ui.today.TodayScreen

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
            TodayScreen(
                graph,
                TodayActions(
                    onSettings = { navController.navigate(Settings) },
                    onMode = { navController.navigate(Mode) { launchSingleTop = true } },
                    onAllVip = { navController.openInbox("vip") },
                    onEmail = { navController.navigate(EmailDetail(it)) },
                    onRelated = { navController.navigate(RelatedMail) },
                ),
            )
        }
        composable<Inbox> { entry ->
            InboxScreen(
                graph,
                entry.toRoute<Inbox>().level,
                InboxActions(
                    onEmail = { navController.navigate(EmailDetail(it)) },
                    onLists = { navController.navigate(Lists()) },
                    onPatterns = { navController.navigate(Lists(tab = LISTS_TAB_PATTERNS)) },
                ),
            )
        }
        composable<Search> { SearchScreen(graph, SearchActions(onEmail = { navController.navigate(EmailDetail(it)) })) }
        composable<Rules> {
            RulesScreen(
                graph,
                RulesActions(
                    onNew = { navController.navigate(RuleEditor()) },
                    onEdit = { navController.navigate(RuleEditor(id = it)) },
                    onInvalid = { navController.navigate(RuleEditor(invalidFile = it)) },
                    onHistory = { navController.navigate(RunHistory()) },
                ),
            )
        }

        // Secondary screens
        composable<Settings> {
            SettingsScreen(graph, onBack = back, onRePair = { id, name -> navController.navigate(PairAgain(id, name)) })
        }
        composable<Lists> { entry -> ListsScreen(graph, entry.toRoute<Lists>().tab, back) }
        composable<EmailDetail> { entry ->
            EmailDetailScreen(
                graph,
                entry.toRoute<EmailDetail>().id,
                onBack = back,
                onPatterns = { navController.navigate(Lists(tab = LISTS_TAB_PATTERNS)) },
            )
        }
        composable<RelatedMail> {
            RelatedMailScreen(graph, onBack = back, onEmail = { navController.navigate(EmailDetail(it)) })
        }
        composable<RuleEditor> { entry ->
            val route = entry.toRoute<RuleEditor>()
            RuleEditorScreen(
                graph,
                id = route.id,
                invalidFile = route.invalidFile,
                onBack = back,
                onHistory = { navController.navigate(RunHistory(rule = it)) },
            )
        }
        composable<RunHistory> { entry -> RunHistoryScreen(graph, entry.toRoute<RunHistory>().rule, back) }

        // Sheets (dialog destinations over the previous screen)
        dialog<Voice>(
            deepLinks = listOf(navDeepLink { uriPattern = VOICE_DEEP_LINK }),
            dialogProperties = DialogProperties(usePlatformDefaultWidth = false),
        ) { entry ->
            VoiceSheet(
                graph,
                autoStart = entry.toRoute<Voice>().autoStart,
                onDismiss = closeSheet,
                onHistory = {
                    navController.popBackStack()
                    navController.navigate(RunHistory())
                },
            )
        }
        dialog<Mode>(dialogProperties = DialogProperties(usePlatformDefaultWidth = false)) {
            ModeSheet(graph, onDismiss = closeSheet)
        }

        // Gates
        composable<Pairing> {
            val viewModel: PairingViewModel = viewModel(
                factory = viewModelFactory {
                    initializer { PairingViewModel(graph.pairing, graph.serverUrlMemory, graph.clock) }
                },
            )
            PairingScreen(viewModel, onPaired = graph::announcePaired)
        }
        composable<PairAgain> { entry ->
            val route = entry.toRoute<PairAgain>()
            val viewModel: PairingViewModel = viewModel(
                factory = viewModelFactory {
                    initializer {
                        PairingViewModel(
                            graph.pairing,
                            graph.serverUrlMemory,
                            graph.clock,
                            rePair = RePairPlan(route.oldDeviceId, route.name, RePair(graph.pairing, graph.api::revokeDevice)),
                        )
                    }
                },
            )
            PairingScreen(
                viewModel,
                onPaired = { name ->
                    graph.announcePaired(name)
                    navController.popBackStack(Settings, inclusive = false)
                },
                onBack = back,
            )
        }
        composable<Unpaired> { entry ->
            UnpairedScreen(UnpairedUiState.from(entry.toRoute<Unpaired>().reason)) {
                navController.navigate(Pairing) { popUpTo<Unpaired> { inclusive = true } }
            }
        }
    }
}
