package app.jarvis.assistant

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.appwidget.AppWidgetProviderInfo
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Build
import android.util.SizeF
import android.view.View
import android.widget.RemoteViews

/** What Jarvis's microphone and voice are doing, in the words both widgets, the tile and the notification share. */
object VoiceState {
    fun line(): String = when {
        !LiveAudio.running -> "VOICE OFF"
        LiveAudio.muted -> "MUTED"
        LiveAudio.state == LiveAudio.State.SPEAKING -> "SPEAKING"
        LiveAudio.state == LiveAudio.State.CONNECTING -> "LINKING"
        LiveAudio.wakeMode && LiveAudio.wakeAvailable && !LiveAudio.awake -> "SAY “HEY JARVIS”"
        LiveAudio.solo && LiveAudio.wakeMode && !LiveAudio.awake -> "TAP TO TALK"
        else -> "LISTENING"
    }
}

/**
 * The big HUD widget (4×2, also allowed on the lock screen where the phone supports it): link and voice state,
 * what's next in the calendar, the PC, active missions, Jarvis's last reply or the notification digest, and your
 * own choice of buttons ([Deck]). It fits itself to the space it is given: one row of buttons when low, two rows and
 * more lines when tall. It redraws only when what it shows changes.
 */
class HudWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) { last = ""; refresh(context) }
    override fun onAppWidgetOptionsChanged(context: Context, manager: AppWidgetManager, id: Int, options: android.os.Bundle?) { last = ""; refresh(context) }

    companion object {
        @Volatile private var last = ""
        private val BUTTONS = intArrayOf(R.id.hud_b1, R.id.hud_b2, R.id.hud_b3, R.id.hud_b4, R.id.hud_b5, R.id.hud_b6, R.id.hud_b7, R.id.hud_b8)

        fun refresh(context: Context?) {
            val c = context?.applicationContext ?: return
            val manager = AppWidgetManager.getInstance(c) ?: return
            val ids = try { manager.getAppWidgetIds(ComponentName(c, HudWidget::class.java)) } catch (e: Exception) { return }
            if (ids.isEmpty()) return
            val look = Look.now(c)
            val sig = look.toString()
            if (sig == last) return
            last = sig
            try {
                val guard = Prefs(c).privateLock
                for ((onLock, group) in ids.groupBy { guard && manager.getAppWidgetOptions(it).getInt(AppWidgetManager.OPTION_APPWIDGET_HOST_CATEGORY) == AppWidgetProviderInfo.WIDGET_CATEGORY_KEYGUARD }) {
                    val shown = if (onLock) look.forAnyone() else look
                    // the launcher picks the one that fits, also while the widget is being resized
                    if (Build.VERSION.SDK_INT >= 31) manager.updateAppWidget(group.toIntArray(), RemoteViews(Fit.HEIGHTS.associate { SizeF(180f, it.toFloat()) to views(c, shown, it) }))
                    else for (id in group) {
                        val h = manager.getAppWidgetOptions(id).getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT, 140)
                        manager.updateAppWidget(id, views(c, shown, h))
                    }
                }
            } catch (e: Exception) { }
        }

        /** Everything the widget shows, so that "has anything changed" is one comparison. */
        data class Look(val voice: String, val link: String, val linked: Boolean, val pc: String, val next: List<String>, val missions: List<String>,
                        val reply: String, val keys: List<String>, val lit: List<Boolean>,
                        val music: String = "", val playing: Boolean = false) {
            /** For a widget on the lock screen: nothing personal. */
            fun forAnyone() = copy(next = emptyList(), missions = emptyList(), reply = "Unlock to see more.")

            companion object {
                fun now(c: Context): Look {
                    val prefs = Prefs(c)
                    val pc = Telemetry.pc
                    val solo = Solo.active(c)
                    val keys = Deck.layout(prefs.widgetKeys)
                    val song = NowPlaying.current
                    val digest = if (NotifyService.enabled(c)) Digest.headline(DigestNote.summary(c)) else ""
                    return Look(
                        voice = VoiceState.line() + if (prefs.pcSpeakers) " · DESK MIC" else "",
                        link = if (solo) "◆ PHONE" else if (Hub.connected) "◆ PC" else "◇ NO LINK",
                        linked = Hub.connected || solo,
                        pc = when {
                            solo && !prefs.paired -> ""
                            !Hub.connected -> if (prefs.paired) "PC away" else "Not linked to a PC"
                            pc == null -> "PC online"
                            else -> "PC ${pc.mark.ifBlank { "online" }}" + if (pc.battery >= 0) " · ${pc.battery}%${if (pc.charging) " charging" else ""}" else ""
                        },
                        next = NextUp.current(c) { refresh(c) },
                        missions = Focus.line(c).let { f -> if (f.isEmpty()) pc?.missions.orEmpty() else listOf(f) + pc?.missions.orEmpty().filter { !it.startsWith("Focus") } }.take(2),
                        reply = Hub.history.lastOrNull { it.speaker == "jarvis" }?.text?.take(300)
                            ?: if (digest.isNotEmpty()) "Notifications: $digest" else "Tap Talk, or type to me.",
                        keys = keys, lit = keys.map { Deck.lit(c, it) },
                        music = song?.words().orEmpty(), playing = song?.playing == true)
                }
            }
        }

        fun views(c: Context, look: Look, height: Int): RemoteViews = RemoteViews(c.packageName, R.layout.jarvis_hud_widget).apply {
            val fit = Fit.at(height, c.resources.configuration.fontScale, look.next.size, look.missions.size, look.pc.isNotEmpty(), look.music.isNotEmpty())
            fun line(id: Int, text: String) {
                setTextViewText(id, text)
                setViewVisibility(id, if (text.isNotEmpty()) View.VISIBLE else View.GONE)
            }
            val d = c.resources.displayMetrics.density
            val side = (10 * d).toInt(); val top = ((if (fit.head) 10 else 5) * d).toInt()
            setViewPadding(R.id.hud_root, side, top, side, top)
            setViewPadding(R.id.hud_row1, 0, if (fit.head) (6 * d).toInt() else 0, 0, 0)
            setTextViewText(R.id.hud_state, look.voice)
            setTextViewText(R.id.hud_link, look.link)
            setTextColor(R.id.hud_link, if (look.linked) Hud.GREEN else Hud.AMBER)
            setViewVisibility(R.id.hud_head, if (fit.head) View.VISIBLE else View.GONE)
            setViewVisibility(R.id.hud_rule, if (fit.head) View.VISIBLE else View.GONE)
            setViewVisibility(R.id.hud_row2, if (fit.row2) View.VISIBLE else View.GONE)
            // without room for a line it stays as empty space, so the buttons keep their place at the bottom
            setViewVisibility(R.id.hud_reply, if (!fit.head) View.GONE else if (fit.reply > 0) View.VISIBLE else View.INVISIBLE)
            line(R.id.hud_next, look.next.take(fit.next).joinToString("\n"))
            line(R.id.hud_missions, look.missions.take(fit.missions).joinToString("\n") { "▸ $it" })
            line(R.id.hud_pc, if (fit.pc) look.pc else "")
            setViewVisibility(R.id.hud_music, if (fit.music) View.VISIBLE else View.GONE)
            setTextViewText(R.id.hud_song, "♪ ${look.music}")
            setTextViewText(R.id.hud_play, if (look.playing) "PAUSE" else "PLAY")
            setContentDescription(R.id.hud_play, if (look.playing) "Pause ${look.music}" else "Play ${look.music}")
            setOnClickPendingIntent(R.id.hud_play, Quick.pending(c, 111, "local:music", "Music"))
            setInt(R.id.hud_reply, "setMaxLines", maxOf(1, fit.reply))
            setTextViewText(R.id.hud_reply, look.reply)
            setContentDescription(R.id.hud_reply, "Jarvis said: ${look.reply}")

            setOnClickPendingIntent(R.id.hud_root, open(c, MainActivity.TAB_CORE))
            setOnClickPendingIntent(R.id.hud_reply, open(c, MainActivity.TAB_COMMS))
            setOnClickPendingIntent(R.id.hud_next, Quick.pending(c, 110, "Show me my day", "My day"))
            look.keys.forEachIndexed { i, id ->
                val key = Deck.key(id) ?: return@forEachIndexed
                val amber = id == Deck.TALK || look.lit[i]
                setTextViewText(BUTTONS[i], key.label.uppercase())
                setTextColor(BUTTONS[i], if (amber) Hud.AMBER else Hud.ICE)
                setInt(BUTTONS[i], "setBackgroundResource", if (amber) R.drawable.widget_btn_amber else R.drawable.widget_btn)
                setContentDescription(BUTTONS[i], key.label + (if (look.lit[i]) ", on" else "") + ". ${key.about}")
                setOnClickPendingIntent(BUTTONS[i], Deck.intent(c, id, i))
            }
        }

        private fun open(c: Context, tab: Int): PendingIntent = PendingIntent.getActivity(c, 5300 + tab, Intent(c, MainActivity::class.java)
            .putExtra(MainActivity.EXTRA_TAB, tab).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }
}
