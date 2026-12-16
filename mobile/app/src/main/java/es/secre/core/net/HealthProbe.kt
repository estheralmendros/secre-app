package es.secre.core.net

import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlinx.coroutines.suspendCancellableCoroutine
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response

/**
 * One `GET /api/health` (no bearer, 5 s) classified by [classifyHealth]. It bypasses `ApiClient` on purpose:
 * the classification needs the raw status and body (a 502 from `tailscale serve` is not a health document), and
 * a probe must not feed `ApiClient.outcomes` (that would loop into `RequestFailed`).
 */
class HealthProbe(http: OkHttpClient, private val baseUrl: () -> HttpUrl?) {
    private val client = http.newBuilder().callTimeout(TIMEOUT_S, TimeUnit.SECONDS).build()

    suspend fun probe(): HealthResult {
        val base = baseUrl() ?: return HealthResult.Failed("not paired")
        val request = Request.Builder().url(base.newBuilder().encodedPath("/api/health").query(null).build()).get().build()
        return try {
            val (code, body) = await(client.newCall(request))
            classifyHealth(code, body)
        } catch (e: IOException) {
            HealthResult.Failed(e.javaClass.simpleName)
        }
    }

    private suspend fun await(call: Call): Pair<Int, String> = suspendCancellableCoroutine { cont ->
        cont.invokeOnCancellation { call.cancel() }
        call.enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                if (cont.isActive) cont.resumeWithException(e)
            }

            override fun onResponse(call: Call, response: Response) {
                response.use { r ->
                    try {
                        cont.resume(r.code to r.body?.string().orEmpty())
                    } catch (e: IOException) {
                        if (cont.isActive) cont.resumeWithException(e)
                    }
                }
            }
        })
    }

    companion object {
        const val TIMEOUT_S = 5L
    }
}
