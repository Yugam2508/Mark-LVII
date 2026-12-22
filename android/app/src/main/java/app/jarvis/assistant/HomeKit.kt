package app.jarvis.assistant

import android.app.Activity
import android.app.AlertDialog
import android.app.StatusBarManager
import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.graphics.drawable.Icon
import android.os.Build
import android.widget.LinearLayout
import android.widget.Toast

/**
 * PROTOCOLS > Home Screen & tiles: puts the widgets and the Quick Settings tiles in place with one tap each, and
 * chooses the widget's buttons.
 */
class HomeKit(private val activity: Activity) : HudPanel(activity) {
    private val slots = LinearLayout(activity).apply { orientation = VERTICAL }

    init {
        addView(Hud.label(activity, "Home Screen & tiles"))
        note("Add Jarvis to your Home Screen, and to the panel you pull down from the top.")
        addView(hrow(activity, button("HUD widget") { pin(HudWidget::class.java) }, gap(), button("Small widget") { pin(JarvisWidget::class.java) }), below(10))
        if (Build.VERSION.SDK_INT >= 33) addView(hrow(activity, button("Add the tiles") { addTile(0) }), below(8))
        else note("Tiles: pull down the panel, tap the pencil and drag the Jarvis ones in.")
        note("The widget's buttons, in order. The second row shows when the widget is tall. Tap one to change it.", 14)
        addView(slots, below(4))
        draw()
    }

    private fun below(top: Int) = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(activity, top) }
    private fun gap() = android.view.View(activity).apply { layoutParams = LayoutParams(Hud.dpi(activity, 8), 1) }
    private fun note(t: String, top: Int = 6) = addView(Hud.text(activity, t, 13f, Hud.SOFT), below(top))
    private fun button(label: String, tap: () -> Unit) = HudButton(activity, label).apply { textSize = 9f; setOnClickListener { tap() } }

    private fun draw() {
        slots.removeAllViews()
        val keys = Deck.layout(Prefs(activity).widgetKeys)
        for (row in 0 until Deck.SLOTS / 4) {
            val r = hrow(activity)
            for (i in row * 4 until row * 4 + 4) {
                val k = Deck.key(keys[i])!!
                r.addView(HudButton(activity, k.label, if (row == 0) Hud.CYAN else Hud.DIM).apply {
                    textSize = 8f; maxLines = 1; val p = Hud.dpi(activity, 4); setPadding(p, p, p, p)
                    contentDescription = "Button ${i + 1}: ${k.label}. Tap to change"
                    setOnClickListener { choose(i) }
                }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f).apply { if (i % 4 > 0) marginStart = Hud.dpi(activity, 6) })
            }
            slots.addView(r, below(6))
        }
    }

    private fun choose(slot: Int) {
        val names = Deck.KEYS.map { "${it.label} · ${it.about}" }.toTypedArray()
        AlertDialog.Builder(activity, android.R.style.Theme_DeviceDefault_Dialog_Alert).setTitle("Button ${slot + 1}")
            .setItems(names) { _, n ->
                val p = Prefs(activity)
                p.widgetKeys = Deck.put(Deck.layout(p.widgetKeys), slot, Deck.KEYS[n].id)
                draw(); HudWidget.refresh(activity)
            }.setNegativeButton("Cancel", null).show()
    }

    private fun pin(widget: Class<*>) {
        val m = AppWidgetManager.getInstance(activity)
        val asked = try { m.isRequestPinAppWidgetSupported && m.requestPinAppWidget(ComponentName(activity, widget), null, null) } catch (e: Exception) { false }
        if (!asked) Toast.makeText(activity, "Touch and hold your Home Screen, choose Widgets, then Jarvis", Toast.LENGTH_LONG).show()
    }

    /** Android asks about one tile at a time: the next question comes after the answer to this one. */
    private fun addTile(n: Int) {
        if (Build.VERSION.SDK_INT < 33 || n >= TILES.size) return
        val (tile, label) = TILES[n]
        try {
            activity.getSystemService(StatusBarManager::class.java)?.requestAddTileService(ComponentName(activity, tile), label,
                Icon.createWithResource(activity, R.drawable.ic_stat_jarvis), activity.mainExecutor) { said ->
                // Already there, added or declined: on to the next. Anything else is an error, and would repeat.
                if (said in 0..2) addTile(n + 1) else Toast.makeText(activity, "Pull down the panel and tap the pencil to add the Jarvis tiles", Toast.LENGTH_LONG).show()
            }
        } catch (e: Exception) { }
    }

    companion object {
        private val TILES = listOf(JarvisTile::class.java to "Jarvis", AskTile::class.java to "Ask Jarvis",
            FocusTile::class.java to "Focus 60", AcTile::class.java to "AC", DeskMicTile::class.java to "Desk mic")
    }
}
