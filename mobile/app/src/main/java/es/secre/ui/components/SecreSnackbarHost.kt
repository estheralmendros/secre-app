package es.secre.ui.components

import androidx.compose.material3.Snackbar
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreShapes

/** The single place for transient messages; Material snackbar in theme colours. */
@Composable
fun SecreSnackbarHost(hostState: SnackbarHostState, modifier: Modifier = Modifier) {
    val colors = LocalSecreColors.current
    SnackbarHost(hostState, modifier) { data ->
        Snackbar(
            snackbarData = data,
            shape = SecreShapes.listCard,
            containerColor = colors.onSurface,
            contentColor = colors.background,
            actionColor = colors.lilac,
        )
    }
}
