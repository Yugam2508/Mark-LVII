package app.jarvis.assistant

import android.content.Context
import android.text.InputType
import android.view.Gravity
import android.widget.LinearLayout
import android.widget.ScrollView

/** First run: give this phone its own Gemini key, link it to your Jarvis PC, or both. */
class PairPanel(context: Context, private val autoConnect: Boolean = false, private val onPaired: () -> Unit) : ScrollView(context) {
    init {
        isFillViewport = true
        val col = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        val side = Hud.dpi(context, 22)
        col.setPadding(side, Hud.dpi(context, 8), side, Hud.dpi(context, 18))
        addView(col)

        col.addView(Access.mute(HoloView(context, particles = 700, dial = false)), LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, Hud.dpi(context, 150)))
        col.addView(BrainPanel(context) { onPaired() }, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { bottomMargin = Hud.dpi(context, 22) })
        col.addView(Hud.text(context, "Link to your PC", 26f, Hud.TEXT, Hud.thin).apply { gravity = Gravity.CENTER })
        col.addView(Hud.label(context, "One-time handshake · about a minute", Hud.FAINT, 8f).apply { gravity = Gravity.CENTER; setPadding(0, Hud.dpi(context, 6), 0, Hud.dpi(context, 18)) },
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))

        val steps = HudPanel(context)
        listOf("Turn Tailscale on, on this phone.",
            "Enter your PC's Tailscale address, for example 100.64.0.1:8000.",
            "No key is needed on the same Tailscale account. If asked, press Remote Control in Jarvis on the PC and enter the 8-character key (or paste the whole QR link).")
            .forEachIndexed { i, s ->
                val n = Hud.label(context, "0${i + 1}", Hud.AMBER, 10f)
                val t = Hud.text(context, s, 13.5f, Hud.SOFT)
                val row = hrow(context, n, t)
                n.minWidth = Hud.dpi(context, 30); n.setPadding(0, 0, Hud.dpi(context, 8), 0)
                n.layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT)
                t.layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                row.gravity = Gravity.TOP
                row.setPadding(0, Hud.dpi(context, if (i == 0) 2 else 8), 0, 0)
                steps.addView(row)
            }
        col.addView(steps)

        val address = HudField(context, "PC address, e.g. 100.64.0.1:8000").apply {
            inputType = InputType.TYPE_TEXT_VARIATION_URI or InputType.TYPE_CLASS_TEXT
            setText(Prefs(context).baseUrl)
        }
        val key = HudField(context, "Key (only if asked)").apply { inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS }
        val message = Hud.label(context, "", Hud.AMBER, 9f).apply { accessibilityLiveRegion = ACCESSIBILITY_LIVE_REGION_POLITE; setLineSpacing(0f, 1.4f) }
        val go = HudButton(context, "Connect", Hud.CYAN, filled = true)
        val lp = { top: Int -> LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, top) } }
        col.addView(address, lp(16)); col.addView(key, lp(10))
        col.addView(android.view.View(context), LinearLayout.LayoutParams(1, 0, 1f))
        col.addView(message, lp(10)); col.addView(go, lp(12))

        fun connect() {
            val parsed = Protocol.parseAddress(address.text.toString())
            val k = key.text.toString().trim().ifEmpty { parsed?.key.orEmpty() }
            when {
                parsed == null -> message.text = "THAT DOESN'T LOOK LIKE AN ADDRESS."
                k.isNotEmpty() && !Protocol.isKey(k) -> message.text = "THE KEY IS 8 LETTERS AND NUMBERS."
                else -> {
                    go.isEnabled = false; Hud.decode(message, "HANDSHAKE IN PROGRESS…")
                    Hub.pair(context, parsed.baseUrl, k) { ok, detail ->
                        go.isEnabled = true
                        message.text = if (ok) "" else detail.uppercase()
                        if (ok) onPaired()
                    }
                }
            }
        }
        go.setOnClickListener { connect() }
        // The address is known (built in, or from before): connect by itself, no tapping.
        if (autoConnect) post { connect() }
        // Pasting the QR link fills in both fields.
        address.setOnFocusChangeListener { _, focused ->
            if (!focused) Protocol.parseAddress(address.text.toString())?.let { p ->
                p.key?.let { key.setText(it) }
                address.setText(p.baseUrl)
            }
        }
        listOf(steps, address, key, go).forEachIndexed { i, v -> Hud.bootIn(v, 1 + i, dy = Hud.dp(context, 12f)) }
    }
}
