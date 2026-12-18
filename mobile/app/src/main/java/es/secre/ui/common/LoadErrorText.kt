package es.secre.ui.common

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.res.stringResource
import es.secre.R

@Composable
fun LoadError.text(): String = when (this) {
    is LoadError.Message -> text
    LoadError.NoNetwork -> stringResource(R.string.load_error_no_network)
    LoadError.Unreachable -> stringResource(R.string.load_error_unreachable)
    LoadError.Unexpected -> stringResource(R.string.load_error_unexpected)
}

/**
 * [LoadError] to text for use inside effects (snackbars): the three fixed strings are resolved up front, so they
 * follow configuration changes, unlike `context.getString` called from a coroutine.
 */
@Composable
fun rememberLoadErrorText(): (LoadError) -> String {
    val noNetwork = stringResource(R.string.load_error_no_network)
    val unreachable = stringResource(R.string.load_error_unreachable)
    val unexpected = stringResource(R.string.load_error_unexpected)
    return remember(noNetwork, unreachable, unexpected) {
        { error ->
            when (error) {
                is LoadError.Message -> error.text
                LoadError.NoNetwork -> noNetwork
                LoadError.Unreachable -> unreachable
                LoadError.Unexpected -> unexpected
            }
        }
    }
}
