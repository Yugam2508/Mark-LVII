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

/** Starts a 60-minute focus session on the PC (phone Do Not Disturb, strict minimise; see focus_guard). */
class FocusTile : HudTile() {
    private var said = ""
    override fun onClick() = "Start a 60 minute focus session".let { act(it) { said = Quick.run(this, it, "Focus 60"); refresh() } }
    override fun onStopListening() { said = "" }           // next time the panel opens it says how things are
    override fun refresh() {
        val focusing = Telemetry.pc?.missions.orEmpty().any { it.contains("focus", ignoreCase = true) }
        show("Focus 60", focusing, said.ifEmpty { if (focusing) "Engaged" else if (Hub.connected) "Tap to engage" else "PC offline · queues" })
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
