package es.secre.ui.components

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import es.secre.R

/** Back button + [ScreenHeader] for secondary routes (Correos relacionados, Ajustes, ...). */
@Composable
fun SecondaryHeader(title: String, onBack: () -> Unit, modifier: Modifier = Modifier, subtitle: String? = null) {
    Row(modifier, verticalAlignment = Alignment.CenterVertically) {
        RoundIconButton(R.drawable.ic_back, stringResource(R.string.back), onBack, Modifier.padding(start = 8.dp))
        Box(Modifier.weight(1f)) { ScreenHeader(title, subtitle = subtitle) }
    }
}
