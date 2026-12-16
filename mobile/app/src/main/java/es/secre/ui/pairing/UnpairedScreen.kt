package es.secre.ui.pairing

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.unit.dp
import es.secre.R
import es.secre.core.auth.UnpairReason
import es.secre.ui.components.PillButton
import es.secre.ui.components.SecreBubble
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens

/** State of the screen: only the wording depends on why the phone was unpaired. */
data class UnpairedUiState(val revoked: Boolean) {
    companion object {
        /** [reason] is the `Unpaired(reason)` route argument (an [UnpairReason] name, or empty). */
        fun from(reason: String): UnpairedUiState = UnpairedUiState(reason == UnpairReason.REVOKED.name)
    }
}

@Composable
fun UnpairedScreen(state: UnpairedUiState, onRepair: () -> Unit) {
    val colors = LocalSecreColors.current
    Column(
        Modifier
            .fillMaxSize()
            .background(colors.background)
            .statusBarsPadding()
            .navigationBarsPadding()
            .padding(horizontal = SecreDimens.screenX, vertical = 24.dp),
        verticalArrangement = Arrangement.spacedBy(20.dp),
    ) {
        SecreBubble(
            AnnotatedString(stringResource(if (state.revoked) R.string.unpaired_revoked else R.string.unpaired_message)),
            Modifier.fillMaxWidth(),
        )
        PillButton(
            text = stringResource(R.string.unpaired_repair),
            onClick = onRepair,
            modifier = Modifier.align(Alignment.CenterHorizontally),
        )
    }
}
