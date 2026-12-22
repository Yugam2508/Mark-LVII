package app.jarvis.assistant

import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.view.View
import android.widget.RemoteViews

/**
 * The small home-screen widget: what Jarvis is doing right now, one tap to talk, and beside it a button to type,
 * or to stop listening while the microphone is open.
 */
class JarvisWidget : AppWidgetProvider() {
    // A widget that was just placed, or a launcher that restarted, has nothing yet: draw even if the state is the same.
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) { last = ""; refresh(context) }

    companion object {
        @Volatile private var last = ""

        fun refresh(context: Context?) {
            val c = context?.applicationContext ?: return
            HudWidget.refresh(c)                          // the big HUD widget and the lock-screen controls follow too
            LinkService.refresh(c)
            val on = LiveAudio.running
            val state = if (on) VoiceState.line() else "TAP TO TALK"
            if ("$on|$state" == last) return              // only when something changed
            val manager = AppWidgetManager.getInstance(c) ?: return
            val ids = try { manager.getAppWidgetIds(ComponentName(c, JarvisWidget::class.java)) } catch (e: Exception) { return }
            if (ids.isEmpty()) return
            last = "$on|$state"
            try { manager.updateAppWidget(ids, views(c, on, state)) } catch (e: Exception) { }
        }

        fun views(c: Context, on: Boolean, state: String): RemoteViews = RemoteViews(c.packageName, R.layout.jarvis_widget).apply {
            setTextViewText(R.id.widget_state, state)
            setOnClickPendingIntent(R.id.widget_root, Quick.talk(c, 15))
            setContentDescription(R.id.widget_root, "Jarvis, ${state.lowercase()}. Tap to talk")
            setViewVisibility(R.id.widget_stop, if (on) View.VISIBLE else View.GONE)
            setViewVisibility(R.id.widget_type, if (on) View.GONE else View.VISIBLE)
            setOnClickPendingIntent(R.id.widget_stop, LinkService.stopListening(c))
            setOnClickPendingIntent(R.id.widget_type, AskActivity.pending(c, 14))
        }
    }
}
