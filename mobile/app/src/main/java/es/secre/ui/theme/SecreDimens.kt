package es.secre.ui.theme

import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp

/** `tokens.json > size` and `space` (dp). */
object SecreDimens {
    val avatarTile = 40.dp
    val secreAvatar = 44.dp
    val iconButton = 48.dp
    val navBarHeight = 68.dp
    val navIconTarget = 48.dp
    val fab = 60.dp
    val switchWidth = 52.dp
    val switchHeight = 32.dp
    val switchThumbOn = 24.dp
    val switchThumbOff = 16.dp
    val button = 44.dp
    val chip = 36.dp
    val segment = 40.dp
    val searchField = 56.dp
    val icon = 22.dp
    val iconSmall = 20.dp

    val screenX = 16.dp
    val headerLeft = 20.dp
    val heroGap = 12.dp
    val listGap = 8.dp
    val rulesGap = 6.dp
    val cardPadding = 16.dp
    val heroPadding = 20.dp
    val listCardPadding = 14.dp
    val navInsetX = 16.dp
    val navInsetBottom = 20.dp
    val fabRight = 20.dp
    val fabBottom = 104.dp
}

/** `tokens.json > radius`. Asymmetric shapes have a small bottom-left corner (speech-bubble tail). */
object SecreShapes {
    val heroCard = RoundedCornerShape(24.dp)
    val listCard = RoundedCornerShape(20.dp)
    val avatarTile = RoundedCornerShape(14.dp)
    val bubble = RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp, bottomEnd = 20.dp, bottomStart = 4.dp)
    val avatarBubble = RoundedCornerShape(topStart = 16.dp, topEnd = 16.dp, bottomEnd = 16.dp, bottomStart = 4.dp)
    val pill = RoundedCornerShape(22.dp)
    val chip = RoundedCornerShape(18.dp)
    val segmentTrack = RoundedCornerShape(24.dp)
    val segment = RoundedCornerShape(20.dp)
    val searchField = RoundedCornerShape(28.dp)
    val navBar = RoundedCornerShape(34.dp)
    val navSelected = RoundedCornerShape(24.dp)
    val badge = RoundedCornerShape(10.dp)
    val fab = CircleShape
}

/** The only shadow of the design: the voice FAB (`0 6 16` at 28 % #1E1A2E). Everything else is flat. */
fun Modifier.fabShadow(): Modifier = shadow(
    elevation = 12.dp,
    shape = SecreShapes.fab,
    ambientColor = Color(0x471E1A2E),
    spotColor = Color(0x471E1A2E),
)
