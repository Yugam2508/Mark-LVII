package app.jarvis.assistant

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * Restores the link to the PC after the phone restarts, and after Jarvis has updated itself; re-arms the
 * automation triggers and reminders (Android forgets alarms and proximity alerts then, and an alarm doesn't
 * move along when the clock or the time zone changes) and the launcher shortcuts.
 */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val started = intent.action == Intent.ACTION_BOOT_COMPLETED || intent.action == Intent.ACTION_MY_PACKAGE_REPLACED
        val clock = intent.action in setOf("android.app.action.SCHEDULE_EXACT_ALARM_PERMISSION_STATE_CHANGED",
            Intent.ACTION_TIMEZONE_CHANGED, Intent.ACTION_TIME_CHANGED)
        if (!started && !clock) return
        try { if (intent.action == Intent.ACTION_TIMEZONE_CHANGED) TravelNote.onZoneChanged(context) else TravelNote.attach(context) } catch (e: Exception) { }
        try { TriggerEngine.armAll(context, places = false) } catch (e: Exception) { }
        try { Reminders.armAll(context) } catch (e: Exception) { }
        try { Focus.restore(context) } catch (e: Exception) { }
        try { Routines.arm(context) } catch (e: Exception) { }
        try { Papers.back(context.applicationContext) } catch (e: Exception) { }
        if (!started) return
        // Finding out where the phone is takes a few seconds, longer than a receiver may block.
        val busy = goAsync()
        Solo.background { try { TriggerEngine.resync(context.applicationContext) } finally { busy.finish() } }
        Shortcuts.publish(context)
        try { LinkService.start(context) } catch (e: Exception) { }
        HudWidget.refresh(context)
    }
}
