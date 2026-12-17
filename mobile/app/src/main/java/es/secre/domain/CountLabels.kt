package es.secre.domain

import es.secre.core.api.LevelCounts

/** Segment labels of Bandeja: `"VIP · 3"`, counts of 1000 or more as `"1,2 mil"` (one decimal, floored). */
object CountLabels {
    fun count(n: Int): String {
        if (n < 1000) return maxOf(n, 0).toString()
        val tenths = n / 100
        val whole = tenths / 10
        val decimal = tenths % 10
        return if (decimal == 0) "$whole mil" else "$whole,$decimal mil"
    }

    private fun label(name: String, n: Int?) = if (n == null) name else "$name · ${count(n)}"

    /** VIP, Normal, Ruido; plain names until the first response brings the counts. */
    fun segments(counts: LevelCounts?): List<String> =
        listOf(label("VIP", counts?.vip), label("Normal", counts?.normal), label("Ruido", counts?.noise))
}
