package es.secre.core.api

import es.secre.core.auth.TokenStore
import java.util.concurrent.TimeUnit
import okhttp3.Interceptor
import okhttp3.OkHttpClient
import okhttp3.Response

const val HEALTH_PATH = "/api/health"
const val PAIR_PATH = "/api/v1/auth/pair"

/** Paths that never carry the bearer token. */
fun isPublicPath(encodedPath: String): Boolean = encodedPath == HEALTH_PATH || encodedPath == PAIR_PATH

/** Adds `Authorization: Bearer` from the [TokenStore] (except health/pair) and the `User-Agent`. */
class SecreHeadersInterceptor(private val tokens: TokenStore, private val userAgent: String) : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        val builder = request.newBuilder().header("User-Agent", userAgent)
        if (!isPublicPath(request.url.encodedPath)) {
            tokens.tokenBlocking()?.let { builder.header("Authorization", "Bearer $it") }
        }
        return chain.proceed(builder.build())
    }
}

object SecreHttp {
    const val CONNECT_TIMEOUT_S = 5L
    const val READ_TIMEOUT_S = 10L
    const val VOICE_READ_TIMEOUT_S = 20L
    const val CALL_TIMEOUT_S = 25L

    /** The single client for REST and the WebSocket: 5 s connect, 10 s read, 25 s call, no retries. */
    fun create(tokens: TokenStore, versionName: String): OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(CONNECT_TIMEOUT_S, TimeUnit.SECONDS)
        .readTimeout(READ_TIMEOUT_S, TimeUnit.SECONDS)
        .callTimeout(CALL_TIMEOUT_S, TimeUnit.SECONDS)
        .retryOnConnectionFailure(false)
        .addInterceptor(SecreHeadersInterceptor(tokens, "Secre/$versionName"))
        .build()
}
