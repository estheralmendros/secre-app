package es.secre.nav

import kotlinx.serialization.Serializable

/** Type-safe destinations (prd2 section 4). Tabs first, then secondary screens, sheets and gate routes. */
@Serializable data object Today

@Serializable data class Inbox(val level: String = "vip")

@Serializable data object Search

@Serializable data object Rules

@Serializable data object Settings

@Serializable data class Lists(val tab: String? = null)

/** `Lists.tab` value that opens the Patrones tab (prd4 reads it). */
const val LISTS_TAB_PATTERNS = "patterns"

@Serializable data class EmailDetail(val id: Long)

@Serializable data object RelatedMail

/** Rule editor: `id` null = new rule, `invalidFile` = an unloadable `<file>.yml` to fix (prd4). */
@Serializable data class RuleEditor(val id: String? = null, val invalidFile: String? = null)

@Serializable data class RunHistory(val rule: String? = null)

/** Sheet: voice dictation. `autoStart` is set by the `secre://voice?autostart=true` deep link. */
@Serializable data class Voice(val autoStart: Boolean = false)

/** Sheet: context mode picker. */
@Serializable data object Mode

/** Gate: first pairing. */
@Serializable data object Pairing

/** Gate: the device was revoked or its token was cleared. */
@Serializable data class Unpaired(val reason: String = "")

/** Deep link of the voice sheet (widget, shortcut, tile). `{autoStart}` binds to [Voice.autoStart]. */
const val VOICE_DEEP_LINK = "secre://voice?autostart={autoStart}"

/** Re-pairing from Ajustes: the old device [oldDeviceId] is revoked once the new pairing works; [name] is a free device name. */
@Serializable data class PairAgain(val oldDeviceId: Long, val name: String)
