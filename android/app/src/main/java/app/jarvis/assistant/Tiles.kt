package app.jarvis.assistant

import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService

/**
 * More Quick Settings tiles, next to the Jarvis (listening) tile: Focus 60, AC on/off through the IR blaster,
 * Desk mic, and Ask (type). Add them from the pencil in the pull-down panel. Each says what happened in its subtitle.
 */
abstract class HudTile : TileService() {
    override fun onStartListening() { refresh() }
    protected abstract fun refresh()

    /** Runs [action], after an unlock when a locked phone may not do it ([Locked]). */
    protected fun act(action: String, run: () -> Unit) { if (isLocked && Locked.blocks(this, action)) unlockAndRun(run) else run() }

    protected fun open(p: android.app.PendingIntent, i: android.content.Intent) {
        if (Build.VERSION.SDK_INT >= 34) startActivityAndCollapse(p)
        else @Suppress("DEPRECATION", "StartActivityAndCollapseDeprecated") startActivityAndCollapse(i)
    }

    protected fun show(label: String, active: Boolean, sub: String) {
        val t = qsTile ?: return
        t.label = label
        t.state = if (active) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
        if (Build.VERSION.SDK_INT >= 29) t.subtitle = sub
        t.updateTile()
    }
}

/** Starts an hour of focus time on this phone and a linked PC, or ends the one that runs ([Focus]). */
class FocusTile : HudTile() {
    override fun onClick() = act("local:focus") { Quick.run(this, "local:focus", "Focus 60"); refresh() }
    override fun refresh() {
        val s = Focus.now(this)
        show(if (s == null) "Focus 60" else "Focus", s != null, if (s == null) "Tap to start" else "Until ${Focus.clockAt(s.end)} · tap to stop")
    }
}

/** The AC through the phone's IR blaster (plugins/aircon.py on the PC holds the codes). */
class AcTile : HudTile() {
    override fun onClick() = act("local:ac") { Quick.run(this, "local:ac", "AC"); refresh() }
    override fun refresh() {
        val on = Prefs(this).acOn
        show("AC", on, if (on) "On · tap for off" else "Off · tap for on")
    }
}

/** Desk mic: the phone listens, the PC's speakers answer. */
class DeskMicTile : HudTile() {
    override fun onClick() = act("local:deskmic") { Quick.run(this, "local:deskmic", "Desk mic"); refresh() }
    override fun refresh() {
        val on = Prefs(this).pcSpeakers
        show("Desk mic", on, if (on) "PC speakers answer" else "Phone answers")
    }
}

/** Opens the box to type to Jarvis ([AskActivity]) over whatever is on the screen. */
class AskTile : HudTile() {
    override fun onClick() = unlockAndRun { open(AskActivity.pending(this, 14), AskActivity.intent(this)) }
    override fun refresh() = show("Ask Jarvis", false, "Type a question")
}
