package es.secre.domain

import java.util.Locale

object SenderColor {
    private val TONES = arrayOf(Tone.PEACH, Tone.MINT, Tone.SKY)

    /** FNV-1a 32-bit over the UTF-8 bytes, as an unsigned value. */
    fun fnv1a32(text: String): Long {
        var h = 0x811C9DC5L
        for (b in text.toByteArray(Charsets.UTF_8)) {
            h = h xor (b.toLong() and 0xFF)
            h = (h * 0x01000193L) and 0xFFFFFFFFL
        }
        return h
    }

    fun of(fromAddr: String): Tone = TONES[(fnv1a32(fromAddr.trim().lowercase(Locale.ROOT)) % 3).toInt()]
}

object Initials {
    fun of(fromName: String?, fromAddr: String): String {
        val words = (fromName ?: "").split(Regex("\\s+")).map { letters(it) }.filter { it.isNotEmpty() }
        return when {
            words.size >= 2 -> upper(words[0].take(1) + words[1].take(1))
            words.size == 1 -> upper(words[0].take(2))
            else -> upper(letters(fromAddr.substringBefore('@')).take(2)).ifEmpty { "?" }
        }
    }

    private fun letters(s: String) = s.filter { it.isLetter() }
    private fun upper(s: String) = s.uppercase(Locale.ROOT)
}
