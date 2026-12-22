package app.jarvis.assistant

import android.content.Context
import android.view.Gravity
import android.view.inputmethod.EditorInfo
import android.widget.LinearLayout
import android.widget.ScrollView
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * COMMS: the whole conversation as a stream of glass panels. What you said is a quiet line, Jarvis's
 * answers are lit panels with its turning lattice beside the latest one, and everything the PC shows
 * (results, calendars, fares) arrives as a card. Long-press anywhere to copy the conversation.
 */
class CommsPanel(context: Context, private val shell: HudShell? = null) : LinearLayout(context), Hub.Listener {
    private val list = LinearLayout(context).apply { orientation = VERTICAL }
    private val scroll = ScrollView(context)
    private val avatar = Access.mute(LatticeView(context))
    private val input = HudField(context, "Send to Jarvis")
    private val fmt = SimpleDateFormat("HH:mm:ss", Locale.getDefault())
    private var count = 0

    init {
        orientation = VERTICAL
        val side = Hud.dpi(context, 16)
        setPadding(side, Hud.dpi(context, 4), side, Hud.dpi(context, 6))
        val head = hrow(context, avatar, LinearLayout(context).apply {
            orientation = VERTICAL
            layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
            addView(Hud.label(context, "Channel · Jarvis ↔ you"))
            addView(Hud.text(context, "Everything said, and everything the PC showed.", 13f, Hud.SOFT).apply { setPadding(0, Hud.dpi(context, 4), 0, 0) })
        })
        avatar.layoutParams = LayoutParams(Hud.dpi(context, 64), Hud.dpi(context, 64)).apply { marginEnd = Hud.dpi(context, 10) }
        addView(head)
        scroll.isVerticalScrollBarEnabled = false
        scroll.addView(list)
        addView(scroll, LayoutParams(LayoutParams.MATCH_PARENT, 0, 1f).apply { topMargin = Hud.dpi(context, 8) })
        input.imeOptions = EditorInfo.IME_ACTION_SEND
        input.setOnEditorActionListener { _, _, _ -> send(); true }
        val go = HudButton(context, "Send", Hud.CYAN, filled = true).apply { setOnClickListener { send() } }
        val row = hrow(context, input, go)
        input.layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = Hud.dpi(context, 8) }
        addView(row, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, 8) })

        if (Telemetry.feed.isEmpty()) {
            list.addView(Hud.text(context, "No traffic yet. Talk to Jarvis, or type below.", 14f, Hud.FAINT).apply {
                gravity = Gravity.CENTER; setPadding(0, Hud.dpi(context, 40), 0, 0) })
        } else Telemetry.feed.forEach { add(it, animate = false) }
        list.setOnLongClickListener { copy(); true }
        scroll.post { scroll.fullScroll(ScrollView.FOCUS_DOWN) }
    }

    override fun onAttachedToWindow() { super.onAttachedToWindow(); Hub.add(this) }
    override fun onDetachedFromWindow() { Hub.remove(this); super.onDetachedFromWindow() }

    override fun onConnection(connected: Boolean, detail: String) {
        shell?.setLink(connected)
        shell?.setSubtitle("${Telemetry.feed.size} transmissions · ${if (Solo.active(context)) "phone brain" else if (connected) "link nominal" else "link down"}")
    }

    override fun onEvent(event: Protocol.Event) {
        if (event is Protocol.Event.Said || (event is Protocol.Event.Card && event.kind != "confirm" && event.kind != "confirm_done")) {
            if (count == 0) list.removeAllViews()
            add(event, animate = true)
            scroll.post { if (Access.still) scroll.scrollTo(0, list.height) else scroll.smoothScrollTo(0, list.height) }
        }
        if (event is Protocol.Event.Said && event.speaker != "user") avatar.level = 1f
    }

    private fun add(e: Protocol.Event, animate: Boolean) {
        count++
        val gap = Hud.dpi(context, 10)
        val v = when (e) {
            is Protocol.Event.Said -> if (e.speaker == "user") {
                LinearLayout(context).apply {
                    orientation = VERTICAL; gravity = Gravity.END
                    setPadding(Hud.dpi(context, 40), 0, Hud.dpi(context, 4), 0)
                    addView(Hud.label(context, "You · ${fmt.format(Date())}", Hud.FAINT, 8f))
                    addView(Hud.text(context, e.text, 14f, Hud.SOFT).apply { gravity = Gravity.END; setPadding(0, Hud.dpi(context, 3), 0, 0) })
                }
            } else HudPanel(context).apply {
                addView(Hud.label(context, "Jarvis · ${fmt.format(Date())}", Hud.AMBER, 8f))
                val t = Hud.text(context, "", 15.5f, Hud.TEXT)
                addView(t, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, 5) })
                if (animate) Hud.decode(t, e.text) else t.text = e.text
            }
            is Protocol.Event.Card -> HudPanel(context).apply {
                addView(hrow(context, Hud.label(context, e.title.ifBlank { "From your PC" }, Hud.ICE, 9f), spacer(context),
                    Hud.label(context, e.kind.ifBlank { "panel" }, Hud.FAINT, 7f)))
                if (e.text.isNotEmpty()) addView(Hud.text(context, e.text, 13.5f, Hud.SOFT).apply { setTextIsSelectable(true) },
                    LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, 6) })
            }
            else -> return
        }
        list.addView(v, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = gap })
        if (animate) Hud.bootIn(v, 0, dx = Hud.dp(context, if (v is HudPanel) -14f else 14f))
        v.setOnLongClickListener { copy(); true }
    }

    private fun send() {
        val t = input.text.toString().trim()
        if (t.isEmpty()) return
        input.setText("")
        if (!Hub.send(t)) android.widget.Toast.makeText(context, "Not connected to your PC", android.widget.Toast.LENGTH_SHORT).show()
    }

    private fun copy() {
        val text = Telemetry.feed.joinToString("\n\n") {
            when (it) {
                is Protocol.Event.Said -> (if (it.speaker == "user") "YOU   " else "JARVIS   ") + it.text
                is Protocol.Event.Card -> "▣ ${it.title.uppercase()}\n${it.text}"
                else -> ""
            }
        }
        val cm = context.getSystemService(android.content.ClipboardManager::class.java)
        cm?.setPrimaryClip(android.content.ClipData.newPlainText("Jarvis conversation", text.trim()))
        android.widget.Toast.makeText(context, "Conversation copied", android.widget.Toast.LENGTH_SHORT).show()
    }
}
