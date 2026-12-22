package app.jarvis.assistant

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.widget.RemoteViews

/**
 * The big HUD widget (4×2, resizable, also allowed on the lock screen where the phone supports it): link and
 * voice state, the PC's Mark and battery, active missions, Jarvis's last reply or the notification digest,
 * and four buttons — TALK, FOCUS 60, MY DAY and AC. It redraws only when what it shows changes.
 */
class HudWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) { last = ""; refresh(context) }
    override fun onAppWidgetOptionsChanged(context: Context, manager: AppWidgetManager, id: Int, options: android.os.Bundle?) { last = ""; refresh(context) }

    companion object {
        @Volatile private var last = ""

        fun refresh(context: Context?) {
            val c = context?.applicationContext ?: return
            val manager = AppWidgetManager.getInstance(c) ?: return
            val ids = try { manager.getAppWidgetIds(ComponentName(c, HudWidget::class.java)) } catch (e: Exception) { return }
            if (ids.isEmpty()) return
            val prefs = Prefs(c)
            val voice = when {
                !LiveAudio.running -> "VOICE OFF"
                LiveAudio.muted -> "MUTED"
                LiveAudio.state == LiveAudio.State.SPEAKING -> "SPEAKING"
                LiveAudio.state == LiveAudio.State.CONNECTING -> "LINKING"
                LiveAudio.wakeMode && LiveAudio.wakeAvailable && !LiveAudio.awake -> "STANDBY · HEY JARVIS"
                LiveAudio.solo && LiveAudio.wakeMode && !LiveAudio.awake -> "STANDBY · TAP TO TALK"
                else -> "LISTENING"
            } + if (prefs.pcSpeakers) " · DESK MIC" else ""
            val pc = Telemetry.pc
            val pcLine = when {
                Solo.active(c) -> "PHONE BRAIN · ${if (Hub.connected) "PC UP" else "PC AWAY"} · PHONE ${phoneBattery(c)}%"
                !Hub.connected -> "PC · LINK DOWN · ${if (prefs.paired) "RETRYING" else "NOT PAIRED"}"
                pc == null -> "PC · ONLINE · AWAITING TELEMETRY"
                else -> "PC · ${pc.mark.ifBlank { "JARVIS" }.uppercase()} · " +
                    (if (pc.battery >= 0) "BAT ${pc.battery}%${if (pc.charging) "+" else ""}" else "MAINS") +
                    " · PHONE ${phoneBattery(c)}%"
            }
            val missions = pc?.missions.orEmpty().take(2).joinToString("\n") { "▸ ${it.uppercase()}" }
            val digest = if (NotifyService.enabled(c)) Digest.headline(DigestNote.summary(c)) else ""
            val reply = Hub.history.lastOrNull { it.speaker == "jarvis" }?.text?.take(200)
                ?: if (digest.isNotEmpty()) "Signal digest: $digest" else "Tap TALK, or a protocol below."
            val ac = if (prefs.acOn) "AC · ON" else "AC · OFF"
            val sig = listOf(voice, pcLine, missions, reply, ac, Hub.connected).joinToString("|")
            if (sig == last) return
            last = sig

            val views = RemoteViews(c.packageName, R.layout.jarvis_hud_widget).apply {
                setTextViewText(R.id.hud_title, "JARVIS · ${Mark.short}")
                setTextViewText(R.id.hud_state, "◂ $voice ▸")
                setTextViewText(R.id.hud_link, if (Solo.active(c)) "◆ SOLO" else if (Hub.connected) "◆ LINK" else "◇ NO LINK")
                setTextColor(R.id.hud_link, if (Hub.connected || Solo.active(c)) Hud.GREEN else Hud.AMBER)
                setTextViewText(R.id.hud_pc, pcLine)
                setTextViewText(R.id.hud_missions, missions)
                setViewVisibility(R.id.hud_missions, if (missions.isEmpty()) android.view.View.GONE else android.view.View.VISIBLE)
                setTextViewText(R.id.hud_reply, reply)
                setTextViewText(R.id.hud_b4, ac)
                setTextColor(R.id.hud_b4, if (prefs.acOn) Hud.AMBER else Hud.ICE)
                setOnClickPendingIntent(R.id.hud_root, PendingIntent.getActivity(c, 5300, Intent(c, MainActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE))
                setOnClickPendingIntent(R.id.hud_b1, Quick.talk(c, 13))
                setOnClickPendingIntent(R.id.hud_b2, Quick.pending(c, 1, "Start a 60 minute focus session", "Focus 60"))
                setOnClickPendingIntent(R.id.hud_b3, Quick.pending(c, 2, "Show me my day", "My day"))
                setOnClickPendingIntent(R.id.hud_b4, Quick.pending(c, 3, "local:ac", "AC"))
                setOnClickPendingIntent(R.id.hud_reply, Quick.pending(c, 4, "local:digest", "Digest"))
            }
            try { manager.updateAppWidget(ids, views) } catch (e: Exception) { }
        }

        private fun phoneBattery(c: Context): Int {
            val b = c.getSystemService(android.os.BatteryManager::class.java) ?: return -1
            return b.getIntProperty(android.os.BatteryManager.BATTERY_PROPERTY_CAPACITY)
        }
    }
}
