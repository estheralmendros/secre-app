package es.secre.ui.common

import androidx.compose.runtime.Composable
import androidx.compose.ui.res.stringResource
import es.secre.R

@Composable
fun LoadError.text(): String = when (this) {
    is LoadError.Message -> text
    LoadError.NoNetwork -> stringResource(R.string.load_error_no_network)
    LoadError.Unreachable -> stringResource(R.string.load_error_unreachable)
    LoadError.Unexpected -> stringResource(R.string.load_error_unexpected)
}
