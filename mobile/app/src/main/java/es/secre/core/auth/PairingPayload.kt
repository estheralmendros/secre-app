package es.secre.core.auth

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/** What the QR (or the manual form) carries: a normalized `https://host[:port]` URL and the 8-char code. */
data class PairingPayload(val url: String, val code: String) {
    /** `ABCD-2345`, as the Pi prints it. */
    val displayCode: String get() = "${code.take(4)}-${code.drop(4)}"
}

enum class PairingPayloadError(val message: String) {
    NOT_A_SECRE_CODE("Este código QR no es de Secre."),
    WRONG_VERSION("Este código es de otra versión del asistente."),
    BAD_URL("La dirección del servidor no es válida. Escríbela como https://tu-pi.ts.net:8443."),
    INSECURE_URL("La dirección del servidor debe empezar por https://."),
    BAD_CODE("El código no es válido: son 8 letras y números, por ejemplo ABCD-2345."),
}

sealed interface PairingParse {
    data class Ok(val payload: PairingPayload) : PairingParse
    data class Failed(val error: PairingPayloadError) : PairingParse
}

object PairingPayloads {
    private const val ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    private const val CODE_LENGTH = 8
    private val json = Json { ignoreUnknownKeys = true }

    /** Parses the text produced by `assistant-cli pair`: `{"v":1,"url":"https://...","code":"ABCD2345"}`. */
    fun parseQr(text: String): PairingParse {
        val root = try {
            json.parseToJsonElement(text.trim()) as? JsonObject
        } catch (_: Exception) {
            null
        } ?: return fail(PairingPayloadError.NOT_A_SECRE_CODE)
        val version = (root["v"] as? JsonPrimitive)?.takeUnless { it.isString }?.intOrNull
        if (version != 1) {
            return fail(if (version == null && root["url"] == null) PairingPayloadError.NOT_A_SECRE_CODE else PairingPayloadError.WRONG_VERSION)
        }
        val url = (root["url"] as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull
        val code = (root["code"] as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull
        return parseManual(url.orEmpty(), code.orEmpty(), allowSchemeless = false)
    }

    /** Manual entry: a URL (the `https://` prefix is optional) and a code such as `abcd-2345`. */
    fun parseManual(url: String, code: String, allowSchemeless: Boolean = true): PairingParse {
        val normalizedUrl = when (val r = normalizeUrl(url, allowSchemeless)) {
            is Result.Err -> return fail(r.error)
            is Result.Value -> r.value
        }
        val normalizedCode = normalizeCode(code) ?: return fail(PairingPayloadError.BAD_CODE)
        return PairingParse.Ok(PairingPayload(normalizedUrl, normalizedCode))
    }

    /** Uppercases and drops dashes/spaces; null unless exactly 8 Crockford base32 characters remain. */
    fun normalizeCode(raw: String): String? {
        val code = raw.uppercase().filterNot { it == '-' || it.isWhitespace() }
        return code.takeIf { it.length == CODE_LENGTH && it.all { c -> c in ALPHABET } }
    }

    /** `https` with a host, no query/fragment/credentials; trailing slash removed. */
    fun normalizeUrl(raw: String, allowSchemeless: Boolean = true): Result<String> {
        var text = raw.trim()
        if (text.isEmpty()) return Result.Err(PairingPayloadError.BAD_URL)
        if (allowSchemeless && !text.contains("://")) text = "https://$text"
        val lower = text.lowercase()
        if (lower.startsWith("http://")) return Result.Err(PairingPayloadError.INSECURE_URL)
        if (!lower.startsWith("https://")) return Result.Err(PairingPayloadError.BAD_URL)
        val url = text.toHttpUrlOrNull() ?: return Result.Err(PairingPayloadError.BAD_URL)
        if (url.encodedQuery != null || url.encodedFragment != null || url.username.isNotEmpty() || url.password.isNotEmpty()) {
            return Result.Err(PairingPayloadError.BAD_URL)
        }
        if (url.host.isEmpty()) return Result.Err(PairingPayloadError.BAD_URL)
        return Result.Value(url.toString().trimEnd('/'))
    }

    sealed interface Result<out T> {
        data class Value<T>(val value: T) : Result<T>
        data class Err(val error: PairingPayloadError) : Result<Nothing>
    }

    private fun fail(e: PairingPayloadError) = PairingParse.Failed(e)
}
