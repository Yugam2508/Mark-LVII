package app.jarvis.assistant

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * Restores the link to the PC after the phone restarts, and after Jarvis has updated itself; re-arms the
 * automation triggers (Android forgets alarms and proximity alerts then) and the launcher shortcuts.
 */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED || intent.action == Intent.ACTION_MY_PACKAGE_REPLACED ||
            intent.action == "android.app.action.SCHEDULE_EXACT_ALARM_PERMISSION_STATE_CHANGED") {
            try { TriggerEngine.armAll(context) } catch (e: Exception) { }
            if (intent.action == "android.app.action.SCHEDULE_EXACT_ALARM_PERMISSION_STATE_CHANGED") return
            Shortcuts.publish(context)
            try { LinkService.start(context) } catch (e: Exception) { }
            HudWidget.refresh(context)
        }
    }
}
