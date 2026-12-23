package app.jarvis.assistant

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * A question that waits for a yes, as a phone notification with CONFIRM and CANCEL — so a text you asked for from
 * the phone can be approved from the lock screen, without the app open. The PC's and the phone's own have one each.
 */
object ConfirmNote {
    private const val PC = 77
    private const val PHONE = 79
    private const val CHANNEL = "confirm"

    fun update(context: Context?, card: Protocol.Event.Card) {
        val c = context ?: return
        val nm = c.getSystemService(NotificationManager::class.java) ?: return
        val id = if (card.own) PHONE else PC
        if (card.kind == "confirm_done") { nm.cancel(id); return }
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Confirmations", NotificationManager.IMPORTANCE_HIGH))
        fun answer(ok: Boolean, code: Int) = PendingIntent.getBroadcast(c, code + if (card.own) 10 else 0,
            Intent(c, ConfirmReceiver::class.java).putExtra("title", card.title).putExtra("text", card.text).putExtra("own", card.own).putExtra("ok", ok).putExtra(Quick.EXTRA_UNLOCKS, android.os.Build.VERSION.SDK_INT >= 31),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = Notification.Builder(c, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.AMBER)
            .setContentTitle("Jarvis needs your OK")
            .setContentText(card.title)
            .setStyle(Notification.BigTextStyle().bigText("${card.title}\n${card.text}"))
            .setAutoCancel(true)
            .addAction(Notification.Action.Builder(null, "CANCEL", answer(false, 81)).build())
            .addAction(Notification.Action.Builder(null, "CONFIRM", answer(true, 82)).locked(c).build())
            .build()
        try { nm.notify(id, n) } catch (e: SecurityException) { }
    }
}

class ConfirmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val title = intent.getStringExtra("title") ?: return
        val ok = intent.getBooleanExtra("ok", false)
        if (ok && !intent.getBooleanExtra(Quick.EXTRA_UNLOCKS, false) && Locked.guarded(context)) {      // Android 11 and older
            android.widget.Toast.makeText(context, "Unlock your phone first", android.widget.Toast.LENGTH_SHORT).show(); return
        }
        val card = Protocol.Event.Card(title, intent.getStringExtra("text").orEmpty(), "confirm", intent.getBooleanExtra("own", false))
        // The second tap of a double tap would land on the question that has just come up in this one's place.
        if (ok && card.own && Solo.approvals.waiting()?.let { Solo.approvals.unread(it) } == true) return
        Hub.confirm(card, ok)
    }
}
