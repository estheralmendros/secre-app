package es.secre.ui.components

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import es.secre.R
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType

enum class StateKind { Loading, Empty, Error, Disabled }

/** Centered message in a `surface` card: skeleton for loading, alert icon for errors, optional action. */
@Composable
fun StateBox(
    kind: StateKind,
    message: String,
    modifier: Modifier = Modifier,
    actionLabel: String? = null,
    onAction: (() -> Unit)? = null,
) {
    val colors = LocalSecreColors.current
    Column(
        modifier
            .fillMaxWidth()
            .clip(SecreShapes.listCard)
            .background(colors.surface)
            .padding(20.dp)
            .semantics(mergeDescendants = true) { if (kind == StateKind.Error) liveRegion = LiveRegionMode.Polite },
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        when (kind) {
            StateKind.Loading -> Skeleton()
            StateKind.Error -> SecreIcon(R.drawable.ic_alert, null, colors.onSurface)
            else -> Unit
        }
        Text(
            message,
            style = SecreType.body,
            color = if (kind == StateKind.Loading || kind == StateKind.Empty) colors.onSurfaceVariant else colors.onSurface,
            textAlign = TextAlign.Center,
        )
        if (actionLabel != null && onAction != null) PillButton(actionLabel, onAction)
    }
}

@Composable
private fun Skeleton() {
    val colors = LocalSecreColors.current
    val alpha by rememberInfiniteTransition(label = "skeleton").animateFloat(
        initialValue = 0.5f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(tween(900), RepeatMode.Reverse),
        label = "skeletonAlpha",
    )
    Column(Modifier.fillMaxWidth().alpha(alpha), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        listOf(1f, 0.8f, 0.6f).forEach {
            Box(Modifier.fillMaxWidth(it).height(14.dp).clip(RoundedCornerShape(7.dp)).background(colors.surfaceChip))
        }
    }
}
