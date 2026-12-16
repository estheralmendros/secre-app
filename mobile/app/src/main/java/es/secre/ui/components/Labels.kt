package es.secre.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType

/** 20 dp status badge ("En prueba", "Desactivada"), 11/700. */
@Composable
fun Badge(
    text: String,
    modifier: Modifier = Modifier,
    container: Color = LocalSecreColors.current.sky,
    content: Color = LocalSecreColors.current.onSky,
) {
    Box(
        modifier.height(20.dp).clip(SecreShapes.badge).background(container).padding(horizontal = 8.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(text, style = SecreType.badge, color = content, maxLines = 1)
    }
}

/** 24 dp reason/label chip on `surfaceChip`, 12/600. */
@Composable
fun Chip(text: String, modifier: Modifier = Modifier) {
    val colors = LocalSecreColors.current
    Box(
        modifier.height(24.dp).clip(RoundedCornerShape(12.dp)).background(colors.surfaceChip).padding(horizontal = 10.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(text, style = SecreType.meta.copy(fontWeight = FontWeight.SemiBold), color = colors.onSurface, maxLines = 1)
    }
}
