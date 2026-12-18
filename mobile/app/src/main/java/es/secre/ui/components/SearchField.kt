package es.secre.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import es.secre.R
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType

/** Visible [label] (screen title) above a 56 dp field with a 48 dp lilac mic button. */
@Composable
fun SearchField(
    value: String,
    onChange: (String) -> Unit,
    onMic: () -> Unit,
    label: String,
    modifier: Modifier = Modifier,
    hint: String? = null,
    onSearch: () -> Unit = {},
    /** The mic is listening: it turns accent and offers "Dejar de dictar". */
    dictating: Boolean = false,
) {
    val colors = LocalSecreColors.current
    val fieldStyle = SecreType.body.copy(fontSize = 16.sp, fontWeight = FontWeight.Medium)
    Column(modifier, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(
            label,
            style = SecreType.screenTitle,
            color = colors.onSurface,
            modifier = Modifier.padding(start = SecreDimens.headerLeft - SecreDimens.screenX).semantics { heading() },
        )
        Row(
            Modifier
                .fillMaxWidth()
                .height(SecreDimens.searchField)
                .clip(SecreShapes.searchField)
                .background(colors.surface)
                .padding(start = 16.dp, end = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            SecreIcon(R.drawable.ic_search, null, colors.onSurfaceVariant)
            Box(Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
                if (value.isEmpty() && hint != null) {
                    Text(hint, style = fieldStyle, color = colors.onSurfaceVariant)
                }
                BasicTextField(
                    value = value,
                    onValueChange = onChange,
                    singleLine = true,
                    textStyle = fieldStyle.copy(color = colors.onSurface),
                    cursorBrush = SolidColor(colors.accent),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                    keyboardActions = KeyboardActions(onSearch = { onSearch() }),
                    modifier = Modifier.fillMaxWidth().semantics { contentDescription = hint ?: label },
                )
            }
            RoundIconButton(
                R.drawable.ic_mic,
                stringResource(if (dictating) R.string.search_mic_stop else R.string.search_mic),
                onMic,
                container = if (dictating) colors.accent else colors.lilac,
                tint = if (dictating) colors.onAccent else colors.onLilac,
            )
        }
    }
}
