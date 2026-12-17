package es.secre.ui.settings

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.PowerManager
import android.provider.Settings
import android.speech.SpeechRecognizer
import androidx.core.content.ContextCompat
import com.google.android.gms.location.LocationServices
import com.google.android.gms.location.Priority
import com.google.android.gms.tasks.CancellationTokenSource
import kotlin.coroutines.resume
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull

const val TAILSCALE_PACKAGE = "com.tailscale.ipn"
const val NTFY_PACKAGE = "io.heckel.ntfy"

fun Context.findActivity(): Activity? {
    var c: Context? = this
    while (c is ContextWrapper) {
        if (c is Activity) return c
        c = c.baseContext
    }
    return null
}

private fun Context.granted(permission: String) =
    ContextCompat.checkSelfPermission(this, permission) == PackageManager.PERMISSION_GRANTED

/** Reads the live system state; called on every resume (the user may have changed it in the system settings). */
fun readPermissionInputs(context: Context, recordPermanentlyDenied: Boolean): PermissionInputs = PermissionInputs(
    fineLocation = context.granted(Manifest.permission.ACCESS_FINE_LOCATION),
    backgroundLocation = context.granted(Manifest.permission.ACCESS_BACKGROUND_LOCATION),
    recordAudio = context.granted(Manifest.permission.RECORD_AUDIO),
    recordPermanentlyDenied = recordPermanentlyDenied,
    batteryExempt = context.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(context.packageName),
    speechOnDevice = SpeechRecognizer.isOnDeviceRecognitionAvailable(context),
    tailscaleInstalled = context.packageManager.getLaunchIntentForPackage(TAILSCALE_PACKAGE) != null,
    ntfyInstalled = context.packageManager.getLaunchIntentForPackage(NTFY_PACKAGE) != null,
)

/** Starts [intent]; false when nothing can handle it. */
fun Context.tryStart(intent: Intent): Boolean = try {
    startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    true
} catch (_: ActivityNotFoundException) {
    false
}

fun Context.openAppSettings(): Boolean =
    tryStart(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null)))

/** The system dialog "Allow Secre to always run in the background?"; falls back to the general battery list. */
@SuppressLint("BatteryLife") // a sideloaded personal app: the exemption is the point (prd5 section 6)
fun Context.requestBatteryExemption(): Boolean =
    tryStart(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName"))) ||
        tryStart(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))

fun Context.openInstalledApp(pkg: String): Boolean =
    packageManager.getLaunchIntentForPackage(pkg)?.let { tryStart(it) } ?: false

fun Context.openStorePage(pkg: String): Boolean =
    tryStart(Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=$pkg"))) ||
        tryStart(Intent(Intent.ACTION_VIEW, Uri.parse("https://play.google.com/store/apps/details?id=$pkg")))

/** `FusedLocationProviderClient.getCurrentLocation`, high accuracy, 10 s; null without FINE permission, a fix or in time. */
class AndroidCurrentLocation(private val context: Context) : CurrentLocation {
    @SuppressLint("MissingPermission") // checked just below
    override suspend fun fix(): LocationFix? {
        if (!context.granted(Manifest.permission.ACCESS_FINE_LOCATION)) return null
        val client = LocationServices.getFusedLocationProviderClient(context)
        val cancel = CancellationTokenSource()
        return try {
            withTimeoutOrNull(TIMEOUT_MS) {
                suspendCancellableCoroutine { cont ->
                    cont.invokeOnCancellation { cancel.cancel() }
                    client.getCurrentLocation(Priority.PRIORITY_HIGH_ACCURACY, cancel.token)
                        .addOnSuccessListener { loc ->
                            if (cont.isActive) cont.resume(loc?.let { LocationFix(it.latitude, it.longitude, it.accuracy) })
                        }
                        .addOnFailureListener { if (cont.isActive) cont.resume(null) }
                }
            }
        } catch (_: SecurityException) {
            null
        }
    }

    private companion object {
        const val TIMEOUT_MS = 10_000L
    }
}
