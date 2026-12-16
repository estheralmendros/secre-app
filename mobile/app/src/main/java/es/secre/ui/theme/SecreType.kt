package es.secre.ui.theme

import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import es.secre.R

/** Plus Jakarta Sans, bundled (never downloaded at runtime). */
val PlusJakartaSans = FontFamily(
    Font(R.font.plus_jakarta_sans_regular, FontWeight.Normal),
    Font(R.font.plus_jakarta_sans_medium, FontWeight.Medium),
    Font(R.font.plus_jakarta_sans_semibold, FontWeight.SemiBold),
    Font(R.font.plus_jakarta_sans_bold, FontWeight.Bold),
    Font(R.font.plus_jakarta_sans_extrabold, FontWeight.ExtraBold),
)

private fun style(size: Int, weight: FontWeight, lineHeight: Int? = null, spacing: Double = 0.0) = TextStyle(
    fontFamily = PlusJakartaSans,
    fontSize = size.sp,
    fontWeight = weight,
    lineHeight = lineHeight?.sp ?: androidx.compose.ui.unit.TextUnit.Unspecified,
    letterSpacing = spacing.sp,
)

/** `tokens.json > type`. Sizes in sp so the system font scale applies. */
object SecreType {
    val screenTitle = style(20, FontWeight.ExtraBold, spacing = -0.4)
    val heroTitle = style(22, FontWeight.ExtraBold, lineHeight = 28, spacing = -0.3)
    val heroNumber = style(24, FontWeight.ExtraBold, spacing = -0.5)
    val cardTitle = style(17, FontWeight.ExtraBold, lineHeight = 22)
    val itemTitle = style(15, FontWeight.Bold, lineHeight = 20)
    val body = style(15, FontWeight.Normal, lineHeight = 22)
    val bodySmall = style(14, FontWeight.Normal, lineHeight = 20)
    val caption = style(13, FontWeight.SemiBold)
    val meta = style(12, FontWeight.Normal)
    val badge = style(11, FontWeight.Bold)
    val button = style(14, FontWeight.Bold)
}
