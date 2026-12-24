package app.jarvis.assistant

import android.content.Context
import android.content.Intent
import android.content.pm.ShortcutInfo
import android.content.pm.ShortcutManager
import android.graphics.drawable.Icon

/**
 * Long-press the Jarvis icon: Talk, Ask (type), Look (camera), Focus 60, My day and the notification digest, straight from the launcher
 * (each can also be dragged onto the home screen as its own icon).
 */
object Shortcuts {
    const val EXTRA_RUN = "run"

    private val LIST = listOf(
        Triple("talk", "Talk", ""),
        Triple("type", "Ask", ""),
        Triple("look", "Look", ""),
        Triple("focus", "Focus 60", "Start a 60 minute focus session"),
        Triple("day", "My day", "Show me my day"),
        Triple("digest", "Signal digest", "local:digest"),
    )

    /** The only commands a shortcut may carry. */
    val ACTIONS: Set<String> = LIST.map { it.third }.filter { it.isNotEmpty() }.toSet()

    fun publish(context: Context) {
        val sm = context.getSystemService(ShortcutManager::class.java) ?: return
        val icon = Icon.createWithResource(context, R.drawable.widget_core)
        val list = LIST.mapIndexed { i, (id, label, action) ->
            val intent = if (id == "type") Intent(Intent.ACTION_VIEW).setClass(context, AskActivity::class.java) else if (id == "look") Intent(Intent.ACTION_VIEW).setClass(context, LookActivity::class.java) else (if (action.isEmpty()) Intent(Intent.ACTION_ASSIST) else Intent(Intent.ACTION_VIEW).putExtra(EXTRA_RUN, action))
                .setClass(context, MainActivity::class.java)
            ShortcutInfo.Builder(context, id).setShortLabel(label).setLongLabel(if (action.isEmpty() || action.startsWith("local:")) label else "“$action”")
                .setIcon(icon).setIntent(intent).setRank(i).build()
        }
        try { sm.dynamicShortcuts = list } catch (e: Exception) { }
    }
}
