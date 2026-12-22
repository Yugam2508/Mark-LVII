package app.jarvis.assistant

import android.content.ComponentName
import android.content.Context
import android.media.MediaMetadata
import android.media.session.MediaController
import android.media.session.MediaSessionManager
import android.media.session.PlaybackState
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.CopyOnWriteArraySet

/**
 * What is playing, here and on the PC, and its buttons.
 *
 * Nothing runs unless something shows it: a screen or notification calls [watch] with its own tag while it is
 * visible. Then this phone's players report their changes (Android lets the notification reader see them) and the
 * PC is asked to do the same (core/pc_media.py). [listeners] hear about real changes only, on the main thread.
 */
object NowPlaying {
    const val PC = "pc"
    const val PHONE = "phone"
    val abilities = listOf("now_playing", "media_control")

    /** [position] and [length] in seconds (0 = unknown), as of [at] on the phone's own clock. */
    data class Track(val where: String, val id: String, val app: String, val title: String, val artist: String,
                     val playing: Boolean, val position: Int, val length: Int, val at: Long) {
        fun positionAt(now: Long): Int = (if (playing) position + ((now - at) / 1000).toInt() else position).coerceIn(0, if (length > 0) length else Int.MAX_VALUE)
        /** One line for a widget or a notification: "Title · Artist", or the app when it doesn't say. */
        fun words(): String = listOf(title, artist).filter { it.isNotBlank() }.joinToString(" · ").ifEmpty { app }
        /** The same but for how far along it is. */
        fun sameAs(o: Track) = copy(position = 0, at = 0) == o.copy(position = 0, at = 0)
    }

    private val main by lazy { Handler(Looper.getMainLooper()) }
    val listeners = CopyOnWriteArraySet<() -> Unit>()
    private val watchers = HashSet<String>()
    private var app: Context? = null
    @Volatile private var onPc: List<Track> = emptyList()
    @Volatile private var here: List<Track> = emptyList()

    /** Everything known, what is playing first and this phone's first among equals. */
    val all: List<Track> get() = order(here, onPc)
    val current: Track? get() = all.firstOrNull()

    fun order(phone: List<Track>, pc: List<Track>): List<Track> = (phone + pc).sortedByDescending { it.playing }

    // ── who is looking ───────────────────────────────────────────────────────

    fun watch(context: Context, tag: String, on: Boolean) = main.post {
        app = context.applicationContext
        val was = watchers.isNotEmpty()
        if (on) watchers += tag else watchers -= tag
        val now = watchers.isNotEmpty()
        if (was != now) { ask(now); if (now) listen() else { unlisten(); onPc = emptyList(); here = emptyList() } }
    }

    private fun ask(on: Boolean) { Hub.sendRaw(JSONObject().put("type", "media_watch").put("on", on).toString()) }

    /** The link came up: a new connection has to be asked again. */
    fun linked() { main.post { if (watchers.isNotEmpty()) ask(true) } }
    fun unlinked() { main.post { if (onPc.isNotEmpty()) { onPc = emptyList(); changed() } } }

    fun fromPc(o: JSONObject) { val t = parse(o, SystemClock.elapsedRealtime()); main.post { if (watchers.isNotEmpty()) take(onPc, t) { onPc = it } } }

    private fun take(old: List<Track>, new: List<Track>, set: (List<Track>) -> Unit) {
        set(new)
        // Also when somebody jumped to another place in the song.
        val same = old.size == new.size && old.indices.all { old[it].sameAs(new[it]) && kotlin.math.abs(old[it].positionAt(new[it].at) - new[it].position) < 4 }
        if (!same) changed()
    }

    private fun changed() = listeners.forEach { it() }

    fun parse(o: JSONObject, at: Long): List<Track> {
        val a = o.optJSONArray("tracks") ?: return emptyList()
        return (0 until minOf(a.length(), 5)).mapNotNull { a.optJSONObject(it) }.map {
            Track(PC, it.optString("id"), it.optString("app"), it.optString("title"), it.optString("artist"), it.optBoolean("playing"),
                it.optInt("position").coerceAtLeast(0), it.optInt("length").coerceAtLeast(0), at)
        }
    }

    // ── this phone's players ─────────────────────────────────────────────────

    private fun controllers(c: Context): List<MediaController> {
        if (!NotifyService.enabled(c)) return emptyList()
        return try {
            c.getSystemService(MediaSessionManager::class.java)?.getActiveSessions(ComponentName(c, NotifyService::class.java)).orEmpty()
                .filter { it.packageName != c.packageName }.distinctBy { it.packageName }
        } catch (e: SecurityException) { emptyList() }
    }

    private fun MediaController.isPlaying() = playbackState?.state.let { it == PlaybackState.STATE_PLAYING || it == PlaybackState.STATE_BUFFERING }

    private fun track(c: Context, m: MediaController): Track? {
        val d = m.metadata
        val title = (d?.getText(MediaMetadata.METADATA_KEY_TITLE) ?: d?.getText(MediaMetadata.METADATA_KEY_DISPLAY_TITLE))?.toString().orEmpty()
        val playing = m.isPlaying()
        if (title.isBlank() && !playing) return null
        val s = m.playbackState; val now = SystemClock.elapsedRealtime()
        val pos = (s?.position ?: 0L).coerceAtLeast(0L) + if (s != null && s.state == PlaybackState.STATE_PLAYING && s.lastPositionUpdateTime > 0) ((now - s.lastPositionUpdateTime) * s.playbackSpeed).toLong() else 0L
        val name = try { c.packageManager.getApplicationLabel(c.packageManager.getApplicationInfo(m.packageName, 0)).toString() } catch (e: Exception) { m.packageName }
        return Track(PHONE, m.packageName, name, title.take(200), (d?.getText(MediaMetadata.METADATA_KEY_ARTIST) ?: "").toString().take(200), playing,
            (pos / 1000).toInt(), ((d?.getLong(MediaMetadata.METADATA_KEY_DURATION) ?: 0L).coerceAtLeast(0L) / 1000).toInt(), now)
    }

    fun onPhone(c: Context): List<Track> = controllers(c).mapNotNull { track(c, it) }.sortedByDescending { it.playing }

    private var hooked: List<Pair<MediaController, MediaController.Callback>> = emptyList()
    private val sessions = MediaSessionManager.OnActiveSessionsChangedListener { hook() }

    private fun listen() {
        val c = app ?: return
        if (NotifyService.enabled(c)) try {
            c.getSystemService(MediaSessionManager::class.java)?.addOnActiveSessionsChangedListener(sessions, ComponentName(c, NotifyService::class.java), main)
        } catch (e: SecurityException) { }
        hook()
    }

    private fun unlisten() {
        app?.getSystemService(MediaSessionManager::class.java)?.removeOnActiveSessionsChangedListener(sessions)
        hooked.forEach { (m, cb) -> m.unregisterCallback(cb) }; hooked = emptyList()
    }

    private fun hook() {
        val c = app ?: return
        hooked.forEach { (m, cb) -> m.unregisterCallback(cb) }
        hooked = if (watchers.isEmpty()) emptyList() else controllers(c).map { m ->
            val cb = object : MediaController.Callback() {
                override fun onPlaybackStateChanged(state: PlaybackState?) = again()
                override fun onMetadataChanged(metadata: MediaMetadata?) = again()
            }
            m.registerCallback(cb, main); m to cb
        }
        again()
    }

    private val reread = Runnable { app?.let { c -> if (watchers.isNotEmpty()) take(here, onPhone(c)) { here = it } } }
    /** Players report in bursts: one look a moment later is enough. */
    private fun again() { main.removeCallbacks(reread); main.postDelayed(reread, 120) }

    // ── the buttons ──────────────────────────────────────────────────────────

    /** "play", "pause", "next" or "previous" for [t], wherever it plays. Call from any thread. */
    fun press(context: Context, t: Track, key: String) {
        if (t.where == PC) Hub.sendRaw(JSONObject().put("type", "media_control").put("id", t.id).put("key", key).toString())
        else controllers(context).firstOrNull { it.packageName == t.id }?.let { push(it, key) }
    }

    private fun push(m: MediaController, key: String): Boolean {
        val t = m.transportControls
        when (key) {
            "play" -> t.play(); "pause" -> t.pause(); "next" -> t.skipToNext(); "previous" -> t.skipToPrevious(); "stop" -> t.stop()
            "toggle", "playpause" -> if (m.isPlaying()) t.pause() else t.play()
            else -> return false
        }
        return true
    }

    fun run(c: Context, action: String, a: JSONObject): PhoneActions.Result = when (action) {
        "now_playing" -> list(c)
        else -> control(c, a.optString("key"), a.optString("app"))
    }

    private fun words(t: Track) = "${t.app}: " + listOf(t.title, t.artist).filter { it.isNotBlank() }.joinToString(" by ").ifEmpty { "something" } + if (t.playing) " (playing)" else " (paused)"

    private fun list(c: Context): PhoneActions.Result {
        if (!NotifyService.enabled(c)) return PhoneActions.Result(false, "Notification access is off on the phone, and Android shows what is playing only with it")
        val l = onPhone(c)
        val rows = JSONArray(l.map { JSONObject().put("app", it.app).put("title", it.title).put("artist", it.artist).put("playing", it.playing).put("position", it.position).put("length", it.length) })
        return PhoneActions.Result(true, if (l.isEmpty()) "Nothing is playing" else l.joinToString("; ") { words(it) }, JSONObject().put("tracks", rows))
    }

    /** One player's button, and what it says afterwards. Null when no player can be reached this way. */
    fun controlOrNull(c: Context, key: String, name: String): PhoneActions.Result? {
        val k = key.lowercase()
        val all = controllers(c)
        val tracks = all.associateWith { track(c, it) }
        val want = name.lowercase().filter { !it.isWhitespace() }
        val named = if (want.isEmpty()) all else all.filter { m -> want in (tracks[m]?.app ?: m.packageName).lowercase().filter { !it.isWhitespace() } }
        if (want.isNotEmpty() && named.isEmpty()) return PhoneActions.Result(false, "$name isn't playing anything on the phone")
        val m = named.firstOrNull { it.isPlaying() } ?: named.firstOrNull() ?: return null
        if (k == "pause" && !m.isPlaying()) return PhoneActions.Result(true, "It was already paused")
        if (!push(m, k)) return PhoneActions.Result(false, "play, pause, next or previous")
        val until = SystemClock.elapsedRealtime() + 1500
        val should = when (k) { "play" -> true; "pause", "stop" -> false; else -> null }
        do Thread.sleep(150) while (SystemClock.elapsedRealtime() < until && should != null && m.isPlaying() != should)
        if (should != null && m.isPlaying() != should) return PhoneActions.Result(false, "The player on the phone didn't $k")
        if (should == null) Thread.sleep(400)
        return PhoneActions.Result(true, track(c, m)?.let { words(it) } ?: "Done")
    }

    private fun control(c: Context, key: String, name: String): PhoneActions.Result = controlOrNull(c, key, name)
        ?: PhoneActions.Result(false, if (NotifyService.enabled(c)) "Nothing is open to play on the phone" else "Notification access is off on the phone")
}
