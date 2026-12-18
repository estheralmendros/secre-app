package es.secre.ui.today

import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import es.secre.domain.TextSegment

/** Styled text for the Secre bubble: [TextSegment.bold] runs are bold. */
fun List<TextSegment>.toAnnotated(): AnnotatedString = buildAnnotatedString {
    for (s in this@toAnnotated) {
        if (s.bold) withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(s.text) } else append(s.text)
    }
}
