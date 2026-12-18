package es.secre.ui.inbox

import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarResult
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.res.stringResource
import es.secre.R
import es.secre.nav.LocalSnackbarHost
import es.secre.ui.common.rememberLoadErrorText
import kotlinx.coroutines.flow.Flow

/** Snackbars of the quick actions ("Hecho..." + Deshacer, "Deshecho.", errors), shared by Bandeja and the email detail. */
@Composable
fun CollectInboxEvents(events: Flow<InboxEvent>, onUndo: (QuickActions.ListChange) -> Unit) {
    val snackbar = LocalSnackbarHost.current
    val done = stringResource(R.string.inbox_done)
    val undoLabel = stringResource(R.string.inbox_undo)
    val undone = stringResource(R.string.inbox_undone)
    val loadErrorText = rememberLoadErrorText()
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
                    loadErrorText(event.error),
                    duration = SnackbarDuration.Short,
                )
            }
        }
    }
}
