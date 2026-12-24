package app.jarvis.assistant

import android.content.Context
import android.text.TextUtils
import android.view.View
import android.widget.LinearLayout
import android.widget.Toast

/** The big screen's remote on SYSTEMS: what is up on the PC, back, stop, next, and what to put there. */
class BigRemotePanel(context: Context) : HudPanel(context) {
    private val head = Hud.label(context, "PC", Hud.FAINT, 8f)
    private val words = Hud.text(context, "", 14.5f).apply { ellipsize = TextUtils.TruncateAt.END; maxLines = if (Access.scale(context) > 1.2f) 4 else 2 }
    private val back = small("|<", "Back on the big screen") { press("back") }
    private val stop = small("Stop") { press("stop") }
    private val next = small(">|", "Next on the big screen") { press("next") }
    private val open = small("Open") { press(if (BigRemote.state?.up == true) "close" else "open") }
    private val room = small("Room view") { press(if (BigRemote.state?.view == "room") "open" else "room") }
    private val photo = small("Put a photo up") { ShareActivity.pickForScreen(context) }
    private val changed: () -> Unit = { fill() }

    init {
        addView(hrow(context, Hud.label(context, "Big screen"), spacer(context), head))
        addView(words, row(6))
        addView(hrow(context, back, gap(), stop, gap(), next), row(10))
        addView(hrow(context, open, gap(), room), row(8))
        addView(hrow(context, photo), row(8))
        fill()
    }

    private fun row(top: Int) = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, top) }
    private fun gap() = View(context).apply { layoutParams = LayoutParams(Hud.dpi(context, 8), 1) }
    private fun small(label: String, about: String = label, act: () -> Unit) = HudButton(context, label).apply {
        textSize = 8.5f; setPadding(Hud.dpi(context, 12), Hud.dpi(context, 9), Hud.dpi(context, 12), Hud.dpi(context, 9))
        contentDescription = about; setOnClickListener { act() }
    }

    private fun press(key: String) {
        if (!BigRemote.press(key)) Toast.makeText(context, "Your PC can't be reached", Toast.LENGTH_SHORT).show()
    }

    private fun HudButton.can(on: Boolean) { isEnabled = on; alpha = if (on) 1f else 0.45f }

    private fun fill() {
        val s = BigRemote.state
        words.text = s?.words() ?: if (Hub.pc) "Your PC hasn't said what is on it. If this stays, update Jarvis there." else "Not linked to a PC."
        words.setTextColor(if (s?.up == true) Hud.TEXT else Hud.DIM)
        head.text = if (s?.speaking == true) "SPEAKING" else "PC"
        back.can(s?.canTurn == true && s.index > 0); next.can(s?.canTurn == true && s.index < s.count - 1); stop.can(s?.canStop == true)
        open.can(s != null); room.can(s != null); photo.can(s != null)
        open.text = if (s?.up == true) "CLOSE" else "OPEN"; open.contentDescription = if (s?.up == true) "Close the big screen" else "Open the big screen"
        room.text = if (s?.view == "room") "FULL VIEW" else "ROOM VIEW"; room.contentDescription = room.text.toString().lowercase()
    }

    override fun onAttachedToWindow() { super.onAttachedToWindow(); BigRemote.listeners += changed; look(windowVisibility == VISIBLE) }
    override fun onDetachedFromWindow() { BigRemote.listeners -= changed; look(false); super.onDetachedFromWindow() }
    override fun onWindowVisibilityChanged(visibility: Int) { super.onWindowVisibilityChanged(visibility); look(visibility == VISIBLE && isAttachedToWindow) }

    private var looking = false
    private fun look(on: Boolean) {
        if (on == looking) return
        looking = on
        BigRemote.watch("panel", on)
        if (on) fill()
    }
}
