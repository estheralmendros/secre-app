package es.secre.ui.inbox

import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarResult
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.res.stringResource
import es.secre.R
import es.secre.nav.LocalSnackbarHost
import es.secre.ui.common.LoadError
import kotlinx.coroutines.flow.Flow

/** Snackbars of the quick actions ("Hecho..." + Deshacer, "Deshecho.", errors), shared by Bandeja and the email detail. */
@Composable
fun CollectInboxEvents(events: Flow<InboxEvent>, onUndo: (QuickActions.ListChange) -> Unit) {
    val snackbar = LocalSnackbarHost.current
    val done = stringResource(R.string.inbox_done)
    val undoLabel = stringResource(R.string.inbox_undo)
    val undone = stringResource(R.string.inbox_undone)
    val noNetwork = stringResource(R.string.load_error_no_network)
    val unreachable = stringResource(R.string.load_error_unreachable)
    val unexpected = stringResource(R.string.load_error_unexpected)
    val undo = rememberUpdatedState(onUndo)
    LaunchedEffect(events) {
        events.collect { event ->
            when (event) {
                is InboxEvent.Done -> {
                    val result = snackbar.showSnackbar(
                        done,
                        actionLabel = if (event.undo != null) undoLabel else null,
                        duration = SnackbarDuration.Long,
                    )
                    if (result == SnackbarResult.ActionPerformed) event.undo?.let(undo.value)
                }
                InboxEvent.Undone -> snackbar.showSnackbar(undone, duration = SnackbarDuration.Short)
                is InboxEvent.Failed -> snackbar.showSnackbar(
                    when (val e = event.error) {
                        is LoadError.Message -> e.text
                        LoadError.NoNetwork -> noNetwork
                        LoadError.Unreachable -> unreachable
                        LoadError.Unexpected -> unexpected
                    },
                    duration = SnackbarDuration.Short,
                )
            }
        }
    }
}
