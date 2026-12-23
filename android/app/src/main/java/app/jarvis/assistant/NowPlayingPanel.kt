package app.jarvis.assistant

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.os.SystemClock
import android.text.TextUtils
import android.view.View
import android.widget.LinearLayout
import android.widget.Toast

/** What is playing here and on the PC with its buttons, and the two things you do between them: send files, carry on there. */
class NowPlayingPanel(context: Context) : HudPanel(context) {
    private val rows = LinearLayout(context).apply { orientation = VERTICAL }
    private val changed: () -> Unit = { fill() }
    private val bars = ArrayList<Bar>()

    init {
        addView(hrow(context, Hud.label(context, "Now playing"), spacer(context), Hud.label(context, "PC · phone", Hud.FAINT, 8f)))
        addView(rows, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, 6) })
        val files = small("Send files to PC") {
            if (Prefs(context).paired) ShareActivity.pick(context) else say("Connect to your PC first")
        }
        val move = small("Carry on at PC") { say(LinkActions.carryOnPc(context)) }
        addView(hrow(context, files, View(context).apply { layoutParams = LayoutParams(Hud.dpi(context, 8), 1) }, move),
            LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, 10) })
        fill()
    }

    private fun say(s: String) = Toast.makeText(context, s, Toast.LENGTH_SHORT).show()

    private fun small(label: String, about: String = label, act: () -> Unit) = HudButton(context, label).apply {
        textSize = 8.5f; setPadding(Hud.dpi(context, 10), Hud.dpi(context, 9), Hud.dpi(context, 10), Hud.dpi(context, 9))
        contentDescription = about; setOnClickListener { act() }
    }

    override fun onAttachedToWindow() { super.onAttachedToWindow(); NowPlaying.listeners += changed; look(windowVisibility == VISIBLE) }
    override fun onDetachedFromWindow() { NowPlaying.listeners -= changed; look(false); super.onDetachedFromWindow() }
    /** The app went behind another one or the screen went off: stop looking, on both sides. */
    override fun onWindowVisibilityChanged(visibility: Int) { super.onWindowVisibilityChanged(visibility); look(visibility == VISIBLE && isAttachedToWindow) }

    private var looking = false
    private fun look(on: Boolean) {
        if (on == looking) return
        looking = on
        NowPlaying.watch(context, "panel", on)
        if (on) tick()
    }

    private fun tick() { if (looking) { bars.forEach { it.invalidate() }; postDelayed({ tick() }, 1000) } }

    private fun fill() {
        rows.removeAllViews(); bars.clear()
        val tracks = NowPlaying.all.take(3)
        if (tracks.isEmpty()) {
            rows.addView(Hud.text(context, if (NotifyService.enabled(context)) "Nothing is playing." else "Nothing on the PC. For this phone's players, allow \"Read notifications\" in PROTOCOLS.", 13f, Hud.FAINT))
            return
        }
        val lines = if (Access.scale(context) > 1.2f) 3 else 1
        tracks.forEachIndexed { i, t ->
            val title = Hud.text(context, t.title.ifBlank { t.app }, 14.5f).apply { maxLines = lines; ellipsize = TextUtils.TruncateAt.END }
            val sub = Hud.label(context, listOf(if (t.where == NowPlaying.PC) "PC" else "Phone", t.app, t.artist).filter { it.isNotBlank() }.joinToString(" · "),
                if (t.playing) Hud.GREEN else Hud.DIM, 8f).apply { maxLines = lines; ellipsize = TextUtils.TruncateAt.END; letterSpacing = 0.08f }
            val words = LinearLayout(context).apply { orientation = VERTICAL; addView(title); addView(sub.apply { setPadding(0, Hud.dpi(context, 4), 0, 0) }) }
            words.layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = Hud.dpi(context, 8) }
            val name = t.title.ifBlank { t.app }
            val row = hrow(context, words, small("|<", "Previous, $name") { press(t, "previous") },
                small(if (t.playing) "||" else ">", if (t.playing) "Pause $name" else "Play $name") { press(t, if (t.playing) "pause" else "play") },
                small(">|", "Next, $name") { press(t, "next") })
            rows.addView(row, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { if (i > 0) topMargin = Hud.dpi(context, 10) })
            if (t.length > 0) rows.addView(Bar(context, t).also { bars += it }, LayoutParams(LayoutParams.MATCH_PARENT, Hud.dpi(context, 3)).apply { topMargin = Hud.dpi(context, 6) })
        }
    }

    private fun press(t: NowPlaying.Track, key: String) = NowPlaying.press(context, t, key)

    private class Bar(context: Context, private val t: NowPlaying.Track) : View(context) {
        init { Access.mute(this) }
        private val p = Paint(Paint.ANTI_ALIAS_FLAG)
        override fun onDraw(c: Canvas) {
            p.color = Hud.alpha(Hud.CYAN, 0.15f); c.drawRect(0f, 0f, width.toFloat(), height.toFloat(), p)
            p.color = if (t.playing) Hud.CYAN else Hud.DIM
            c.drawRect(0f, 0f, width * t.positionAt(SystemClock.elapsedRealtime()) / t.length.toFloat(), height.toFloat(), p)
        }
    }
}
