package es.secre.signals

private const val UNKNOWN_SSID = "<unknown ssid>"

/** Strips the quotes Android puts around an SSID; null for "<unknown ssid>", blank or null (unreadable). */
fun normalizeSsid(raw: String?): String? {
    var s = raw?.trim() ?: return null
    if (s.length >= 2 && s.startsWith('"') && s.endsWith('"')) s = s.substring(1, s.length - 1)
    s = s.trim()
    if (s.isEmpty() || s == "\"" || s.equals(UNKNOWN_SSID, ignoreCase = true)) return null
    return s
}
