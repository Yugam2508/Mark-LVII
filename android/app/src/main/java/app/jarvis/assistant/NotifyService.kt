package app.jarvis.assistant

import android.app.Notification
import android.app.RemoteInput
import android.content.Context
import android.content.Intent
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import org.json.JSONArray
import org.json.JSONObject

/**
 * Lets Jarvis read the phone's notifications (WhatsApp, texts, anything) and answer the ones that have a
 * "Reply" button, the same way you would from the shade. It is switched on by the user in
 * Settings > Notifications > Device & app notifications. Notifications are kept only in memory (the latest
 * 60) and shown to the PC on request or when a message arrives; nothing is written to disk. One-time codes and
 * bank messages ([Private]) are neither kept nor sent, only counted.
 */
class NotifyService : NotificationListenerService() {
    override fun onListenerConnected() {
        instance = this
        // What was already there when Jarvis started. It isn't news, so the PC isn't told.
        try { activeNotifications?.sortedBy { it.postTime }?.forEach { take(it, news = false) } } catch (e: Exception) { }
    }
    override fun onListenerDisconnected() { if (instance === this) instance = null }

    override fun onNotificationPosted(sbn: StatusBarNotification) = take(sbn, news = true)

    /** Read, answered or swiped away: no longer missed. It stays readable for "what did Sarah say?". */
    override fun onNotificationRemoved(sbn: StatusBarNotification) = gone(sbn.key)

    /** The phone shows it without a sound or a pop-up. */
    private fun quiet(key: String): Boolean = try {
        val r = Ranking()
        currentRanking.getRanking(key, r) && r.importance <= android.app.NotificationManager.IMPORTANCE_LOW
    } catch (e: Exception) { false }

    private fun take(sbn: StatusBarNotification, news: Boolean) {
        if (sbn.packageName == packageName) return
        val n = sbn.notification
        val isCall = n.category == Notification.CATEGORY_CALL
        // Ongoing notifications are music players, downloads, navigation… — except a ringing call.
        if ((n.flags and Notification.FLAG_ONGOING_EVENT != 0 && !isCall) || n.flags and Notification.FLAG_GROUP_SUMMARY != 0) return
        val extras = n.extras
        var title = extras.getCharSequence(Notification.EXTRA_TITLE)?.toString().orEmpty()
        var text = (extras.getCharSequence(Notification.EXTRA_BIG_TEXT) ?: extras.getCharSequence(Notification.EXTRA_TEXT))?.toString().orEmpty()
        // Chat apps (WhatsApp, Telegram, Messages) keep the conversation in MessagingStyle: the last
        // message there is the new one, where EXTRA_TEXT may only say "3 new messages".
        @Suppress("DEPRECATION")
        val msgs = extras.getParcelableArray(Notification.EXTRA_MESSAGES)
        val last = msgs?.lastOrNull() as? android.os.Bundle
        if (last != null) {
            val body = last.getCharSequence("text")?.toString().orEmpty()
            val sender = last.getCharSequence("sender")?.toString().orEmpty()
            // A message without a sender is your own: the app shows your answer in the same notification.
            if (last.getCharSequence("sender") == null && last.get("sender_person") == null && body.isNotBlank()) { gone(sbn.key); return }
            val convo = extras.getCharSequence(Notification.EXTRA_CONVERSATION_TITLE)?.toString().orEmpty()
            if (body.isNotBlank()) {
                text = body
                title = when {
                    convo.isNotBlank() && sender.isNotBlank() -> "$sender in $convo"
                    sender.isNotBlank() -> sender
                    else -> title
                }
            }
        }
        if (title.isBlank() && text.isBlank()) return
        val reply = n.actions?.firstOrNull { a -> a.remoteInputs?.isNotEmpty() == true }
        val app = try {
            packageManager.getApplicationLabel(packageManager.getApplicationInfo(sbn.packageName, 0)).toString()
        } catch (e: Exception) { sbn.packageName }
        val hidden = if (isCall) null else Private.kind(app, sbn.packageName, title, text)
        val entry = if (hidden != null) Entry(sbn.key, sbn.packageName, app, "", "", sbn.postTime, null, hidden = hidden)
            else Entry(sbn.key, sbn.packageName, app, title.take(120), text.take(600), sbn.postTime, reply,
                n.category ?: "", n.actions?.toList() ?: emptyList(), (msgs?.size ?: 1).coerceIn(1, 99), quiet(sbn.key))
        synchronized(recent) {
            // Chat apps post every open conversation again when one of them gets a message: the others aren't new.
            recent.firstOrNull { it.key == entry.key }?.let { if (!isCall && !it.gone && it.title == entry.title && it.text == entry.text && it.hidden == null) entry.time = it.time }
            recent.removeAll { it.key == entry.key }
            recent.add(entry)
            while (recent.size > 60) recent.removeAt(0)
        }
        if (news) GoMode.onNote(this, entry.note())
        if (news && hidden == null) Focus.onNote(this, entry.note(), entry.pkg)
        if (news && hidden == null) Hub.sendRaw(JSONObject().put("type", "notification").put("key", entry.key).put("pkg", entry.pkg)
            .put("app", entry.app).put("title", entry.title).put("text", entry.text)
            .put("category", entry.category).put("can_reply", reply != null).toString())
    }

    class Entry(val key: String, val pkg: String, val app: String, val title: String, val text: String,
                @Volatile var time: Long, val reply: Notification.Action?, val category: String = "",
                val actions: List<Notification.Action> = emptyList(), val count: Int = 1, val quiet: Boolean = false,
                val hidden: Private.Kind? = null) {
        @Volatile var gone = false
        fun note() = Missed.Note(key, app, title, text, time, category, count, reply != null, quiet, hidden)
    }

    companion object {
        @Volatile var instance: NotifyService? = null
        private val recent = ArrayList<Entry>()

        fun enabled(context: Context): Boolean =
            android.provider.Settings.Secure.getString(context.contentResolver, "enabled_notification_listeners")
                ?.contains(context.packageName) == true

        private fun gone(key: String) = synchronized(recent) { recent.forEach { if (it.key == key) it.gone = true } }

        /** Those still waiting on the phone; with [all] also the ones that were read or cleared (see [Missed]). */
        fun notes(all: Boolean = false): List<Missed.Note> = synchronized(recent) { recent.filter { all || !it.gone }.map { it.note() } }

        /** What the digest folds up (see [Digest]). */
        fun snapshot(): List<Digest.Item> = synchronized(recent) {
            recent.filter { !it.gone && it.hidden == null }.map { Digest.Item(it.app, it.title, it.text, it.time, it.category, it.count, it.reply != null) }
        }

        fun list(app: String, limit: Int): JSONArray {
            val out = JSONArray()
            val want = app.trim().lowercase()
            synchronized(recent) {
                for (e in recent.asReversed()) {
                    if (e.hidden != null) continue
                    if (want.isNotEmpty() && !e.app.lowercase().contains(want) && !e.pkg.lowercase().contains(want)) continue
                    out.put(JSONObject().put("key", e.key).put("app", e.app).put("title", e.title).put("text", e.text)
                        .put("age_s", (System.currentTimeMillis() - e.time) / 1000).put("can_reply", e.reply != null))
                    if (out.length() >= limit) break
                }
            }
            return out
        }

        /** Find by key, or the newest from [from] (a name in the title) in [app]. */
        fun find(key: String, app: String, from: String): Entry? = synchronized(recent) {
            if (key.isNotBlank()) return recent.firstOrNull { it.key == key }
            recent.asReversed().firstOrNull {
                (app.isBlank() || it.app.lowercase().contains(app.lowercase())) &&
                    (from.isBlank() || it.title.lowercase().contains(from.lowercase()))
            }
        }

        fun reply(context: Context, e: Entry, text: String): Boolean {
            val action = e.reply ?: return false
            val input = action.remoteInputs?.firstOrNull() ?: return false
            val intent = Intent()
            val bundle = android.os.Bundle().also { it.putCharSequence(input.resultKey, text) }
            RemoteInput.addResultsToIntent(action.remoteInputs, intent, bundle)
            action.actionIntent.send(context, 0, intent)
            return true
        }

        /** The ringing call's own Answer / Decline button (from the phone app's notification). */
        fun callButton(answer: Boolean): Notification.Action? {
            val words = if (answer) Regex("(?i)answer|accept|pick up|receive") else Regex("(?i)decline|reject|hang ?up|dismiss|end")
            val call = synchronized(recent) {
                recent.asReversed().firstOrNull { it.category == Notification.CATEGORY_CALL && System.currentTimeMillis() - it.time < 120_000 }
            } ?: return null
            return call.actions.firstOrNull { words.containsMatchIn(it.title?.toString() ?: "") }
        }

        fun dismiss(e: Entry): Boolean {
            val s = instance ?: return false
            s.cancelNotification(e.key)
            return true
        }
    }
}
