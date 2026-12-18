package es.secre.quick

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.ColorFilter
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.appWidgetBackground
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.color.ColorProvider
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import es.secre.R
import es.secre.ui.theme.DarkSecreColors
import es.secre.ui.theme.LightSecreColors

/** The one deep link of the quick-access entry points (widget, shortcut, tile): opens the voice sheet listening. */
const val DICTATE_DEEP_LINK = "secre://voice?autostart=true"

/** Explicit VIEW intent into this app (the debug build has another package name). */
fun dictateIntent(context: Context): Intent =
    Intent(Intent.ACTION_VIEW, Uri.parse(DICTATE_DEEP_LINK))
        .setPackage(context.packageName)
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)

private fun dayNight(dark: Color, light: Color) = ColorProvider(day = light, night = dark)

/** Home screen widget, 2x1: a pill in `surface` with the avatar on `accent`, "Dictar a Secre" and a mic. Static content. */
class DictationWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent {
            val surface = dayNight(DarkSecreColors.surface, LightSecreColors.surface)
            val onSurface = dayNight(DarkSecreColors.onSurface, LightSecreColors.onSurface)
            val accent = dayNight(DarkSecreColors.accent, LightSecreColors.accent)
            val onAccent = dayNight(DarkSecreColors.onAccent, LightSecreColors.onAccent)
            Row(
                modifier = GlanceModifier
                    .fillMaxSize()
                    .appWidgetBackground()
                    .background(surface)
                    .cornerRadius(28.dp)
                    .padding(horizontal = 10.dp, vertical = 8.dp)
                    .clickable(actionStartActivity(dictateIntent(context))),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(GlanceModifier.size(36.dp).background(accent).cornerRadius(18.dp), contentAlignment = Alignment.Center) {
                    Image(
                        provider = ImageProvider(R.drawable.ic_secre_smiley),
                        contentDescription = null,
                        colorFilter = ColorFilter.tint(onAccent),
                        modifier = GlanceModifier.size(24.dp),
                    )
                }
                Spacer(GlanceModifier.width(8.dp))
                Text(
                    context.getString(R.string.widget_dictate_text),
                    style = TextStyle(color = onSurface, fontSize = 14.sp, fontWeight = FontWeight.Bold),
                    modifier = GlanceModifier.defaultWeight(),
                )
                Image(
                    provider = ImageProvider(R.drawable.ic_mic),
                    contentDescription = context.getString(R.string.widget_dictate_label),
                    colorFilter = ColorFilter.tint(accent),
                    modifier = GlanceModifier.size(24.dp),
                )
            }
        }
    }
}

class DictationWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = DictationWidget()
}
