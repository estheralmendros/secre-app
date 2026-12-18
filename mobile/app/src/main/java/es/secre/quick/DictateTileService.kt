package es.secre.quick

import android.app.PendingIntent
import android.graphics.drawable.Icon
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import es.secre.R

/** Action tile "Dictar": opens the voice sheet listening (prd5 section 7). */
class DictateTileService : TileService() {
    override fun onStartListening() {
        qsTile?.apply {
            label = getString(R.string.tile_dictate_label)
            icon = Icon.createWithResource(this@DictateTileService, R.drawable.ic_mic)
            state = Tile.STATE_INACTIVE // an action tile never stays "on"
            updateTile()
        }
    }

    override fun onClick() {
        val open = {
            // Android 14 requires the PendingIntent overload.
            val pending = PendingIntent.getActivity(
                this, 0, dictateIntent(this), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
            startActivityAndCollapse(pending)
        }
        if (isLocked) unlockAndRun(open) else open()
    }
}
