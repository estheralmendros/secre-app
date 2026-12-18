package es.secre.ui.common

import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import kotlinx.coroutines.CancellationException

/** Why a screen could not load. [Message] carries the server's Spanish `message`; the rest map to string resources. */
sealed interface LoadError {
    data class Message(val text: String) : LoadError
    data object NoNetwork : LoadError
    data object Unreachable : LoadError
    data object Unexpected : LoadError
}

fun ApiError.toLoadError(): LoadError = when (this) {
    ApiError.NoNetwork -> LoadError.NoNetwork
    ApiError.Unreachable -> LoadError.Unreachable
    is ApiError.Unauthorized -> LoadError.Message(message)
    is ApiError.ForbiddenIdentity -> LoadError.Message(message)
    is ApiError.NotFound -> LoadError.Message(message)
    is ApiError.Validation -> LoadError.Message(message)
    is ApiError.Conflict -> LoadError.Message(message)
    is ApiError.RateLimited -> message?.let { LoadError.Message(it) } ?: LoadError.Unexpected
    is ApiError.Busy -> LoadError.Message(message)
    is ApiError.ClientError -> LoadError.Message(message)
    is ApiError.Server -> LoadError.Unexpected
}

/** Runs [block], turning an [ApiException] into a failed [Result]; cancellation and anything else propagate. */
suspend fun <T> attempt(block: suspend () -> T): Result<T> = try {
    Result.success(block())
} catch (e: CancellationException) {
    throw e
} catch (e: ApiException) {
    Result.failure(e)
}

/** What a screen shows for a failure from [attempt]. */
fun Throwable.loadError(): LoadError = (this as? ApiException)?.error?.toLoadError() ?: LoadError.Unexpected
