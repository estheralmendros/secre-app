package es.secre.ui.common

import android.content.res.Resources
import androidx.annotation.PluralsRes
import androidx.annotation.StringRes
import androidx.compose.runtime.Composable
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource

/**
 * Copy a pure presenter hands to a screen: a resource id plus format args (or text that is already data, like
 * a rule title). Presenters stay JVM-testable (tests compare ids and args); screens resolve it with [text].
 * Args may themselves be [UiText].
 */
sealed interface UiText {
    data class Res(@StringRes val id: Int, val args: List<Any> = emptyList()) : UiText {
        constructor(@StringRes id: Int, vararg args: Any) : this(id, args.toList())
    }

    data class Plural(@PluralsRes val id: Int, val count: Int, val args: List<Any> = emptyList()) : UiText

    data class Raw(val value: String) : UiText

    fun resolve(resources: Resources): String = when (this) {
        is Res -> resources.getString(id, *args.resolved(resources))
        is Plural -> resources.getQuantityString(id, count, *args.resolved(resources))
        is Raw -> value
    }
}

private fun List<Any>.resolved(resources: Resources): Array<Any> =
    map { if (it is UiText) it.resolve(resources) else it }.toTypedArray()

@Composable
fun UiText.text(): String = when (this) {
    is UiText.Res -> stringResource(id, *args.resolvedComposable())
    is UiText.Plural -> pluralStringResource(id, count, *args.resolvedComposable())
    is UiText.Raw -> value
}

@Composable
private fun List<Any>.resolvedComposable(): Array<Any> = map { if (it is UiText) it.text() else it }.toTypedArray()
