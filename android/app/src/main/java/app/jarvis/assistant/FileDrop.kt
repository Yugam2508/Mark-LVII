package app.jarvis.assistant

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Environment
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.webkit.MimeTypeMap
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.asRequestBody
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Files between this phone and the PC, both ways, over the link's own address and sign-in.
 *
 * To the PC: what you share to Jarvis (or pick in the app) is copied into the app's private outbox first and
 * uploaded from there, so it survives a dead link, the other app closing or a restart; it is deleted here once
 * the PC says it has it. From the PC: the PC offers a file ("receive_file") and it is saved in Download/Jarvis.
 * Nothing that arrives is opened by itself. The PC's half is core/phone_files.py.
 */
object FileDrop {
    val abilities = listOf("receive_file", "photo_files")
    const val MAX_BYTES = 500L * 1024 * 1024                       // what the PC accepts in one file
    private const val KEEP_FREE = 200L * 1024 * 1024
    private const val CHANNEL = "files"
    private const val NOTE_OUT = 90

    private val copier = Executors.newSingleThreadExecutor { Thread(it, "jarvis-files-copy").apply { isDaemon = true } }
    private val sender = Executors.newSingleThreadExecutor { Thread(it, "jarvis-files-up").apply { isDaemon = true } }
    private val getter = Executors.newFixedThreadPool(2) { Thread(it, "jarvis-files-down").apply { isDaemon = true } }
    private val http: OkHttpClient by lazy {
        Hub.client.newBuilder().readTimeout(3, TimeUnit.MINUTES).writeTimeout(1, TimeUnit.MINUTES).build()
    }

    // ── to the PC ────────────────────────────────────────────────────────────

    /** Something to send, already open: the right to read it can end with the screen it was shared from. */
    class Opened(val name: String, val stream: InputStream)

    /** Opens what was shared. Only content addresses: a file path could point into this app's own storage. */
    fun open(c: Context, uris: List<Uri>): List<Opened> = uris.take(100).mapNotNull { u ->
        if (u.scheme != "content" || u.authority.orEmpty().startsWith(c.packageName)) return@mapNotNull null
        try { c.contentResolver.openInputStream(u)?.let { Opened(nameOf(c, u), it) } } catch (e: Exception) { null }
    }

    private fun nameOf(c: Context, u: Uri): String {
        val shown = try {
            c.contentResolver.query(u, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null }
        } catch (e: Exception) { null }
        val name = FileNames.safe(shown ?: u.lastPathSegment ?: "file")
        if (name.contains('.')) return name
        val ext = MimeTypeMap.getSingleton().getExtensionFromMimeType(c.contentResolver.getType(u)) ?: return name
        return "$name.$ext"
    }

    private fun outbox(c: Context) = File(c.filesDir, "to_pc").apply { mkdirs() }

    /** Copies into the outbox and sends as soon as the PC is there. Returns at once. [pc]: the one that asked, when the
     *  hub passed its question on; the hub gives it the files. */
    fun send(context: Context, files: List<Opened>, pc: String = "") {
        val c = context.applicationContext
        files.forEach { f -> copier.execute {
            val part = File(outbox(c), "new-${System.nanoTime()}.part")
            try {
                f.stream.use { from -> part.outputStream().use { to -> copy(from, to, MAX_BYTES) { outbox(c).usableSpace > KEEP_FREE } } }
                if (!part.renameTo(File(outbox(c), FileNames.queued(System.currentTimeMillis(), f.name, pc)))) throw IOException("the phone's storage refused it")
                flush(c)
            } catch (e: Exception) {
                part.delete()
                note(c, f.name.hashCode(), "Couldn't send ${f.name}", e.message ?: "It couldn't be read")
            }
        } }
    }

    private fun copy(from: InputStream, to: java.io.OutputStream, max: Long, room: () -> Boolean): Long {
        val buf = ByteArray(128 * 1024); var n = 0L; var turn = 0
        while (true) {
            val r = from.read(buf)
            if (r < 0) return n
            n += r
            if (n > max) throw IOException("It is larger than ${max / 1024 / 1024} MB")
            if (turn++ % 64 == 0 && !room()) throw IOException("There isn't enough free space on the phone")
            to.write(buf, 0, r)
        }
    }

    fun waiting(c: Context): List<File> = outbox(c).listFiles { f -> !f.name.endsWith(".part") }?.sortedBy { it.name }.orEmpty()

    @Volatile private var flushQueued = false
    private var failedInRow = 0

    /** Sends what is waiting. Called when something is added and each time the link comes up. */
    fun flush(context: Context) {
        val c = context.applicationContext
        if (flushQueued) return
        // Half a copy, left when Android ended the app in the middle of one.
        outbox(c).listFiles { f -> f.name.endsWith(".part") && System.currentTimeMillis() - f.lastModified() > 3_600_000 }?.forEach { it.delete() }
        flushQueued = true
        sender.execute { flushQueued = false; try { sendWaiting(c) } catch (e: Exception) { } }
    }

    private fun sendWaiting(c: Context) {
        if (waiting(c).isEmpty() || !Hub.connected || !Prefs(c).let { it.hubTalks || it.hubFiles }) return
        val token = token(c) ?: return
        val sent = ArrayList<String>(); var held = false            // held: at the hub, until the PC is on
        for (f in waiting(c)) {
            val name = FileNames.shown(f.name)
            progress(c, name, waiting(c).size)
            val (code, passed) = upload(c, f, name, token)
            when {
                code == 200 -> { f.delete(); sent += name; failedInRow = 0; held = held || passed == "waiting" }
                code == 413 -> { f.delete(); note(c, f.name.hashCode(), "Couldn't send $name", "It is larger than the PC takes") }
                else -> {
                    // It stays in the outbox. While the link looks alive, a few more tries; after that, the next link.
                    if (Hub.connected && failedInRow++ < 4) android.os.Handler(android.os.Looper.getMainLooper()).postDelayed({ flush(c) }, 15_000L * failedInRow)
                    break
                }
            }
        }
        val left = waiting(c).size
        when {
            sent.isNotEmpty() -> {
                note(c, NOTE_OUT, if (held) "At the hub, waiting for your PC" else "On your PC", FileNames.list(sent) + if (left > 0) " · $left still to go" else "")
                Telemetry.note("FILES", "${sent.size} sent to PC")
            }
            left > 0 -> note(c, NOTE_OUT, "Waiting for your PC", "$left file${if (left == 1) "" else "s"} will go when the link is back")
            else -> manager(c)?.cancel(NOTE_OUT)
        }
    }

    private fun upload(c: Context, f: File, name: String, token: String): Pair<Int, String> = try {
        val body = MultipartBody.Builder().setType(MultipartBody.FORM)
            .addFormDataPart("file", name, f.asRequestBody("application/octet-stream".toMediaType())).build()
        http.newCall(Request.Builder().url("${Prefs(c).baseUrl}/api/upload").header("Authorization", "Bearer $token")
            .header("X-File-Id", FileNames.id(f.name)).post(body).build()).execute().use {
            it.code to (try { JSONObject(it.body?.string().orEmpty()).optString("passed") } catch (e: org.json.JSONException) { "" }) }
    } catch (e: IOException) { 0 to "" }

    private fun token(c: Context): String? {
        val got = CountDownLatch(1); var token: String? = null
        Hub.freshToken(c) { token = it; got.countDown() }
        got.await(20, TimeUnit.SECONDS)
        return token
    }

    // ── from the PC ──────────────────────────────────────────────────────────

    fun run(c: Context, action: String, a: JSONObject): PhoneActions.Result = when (action) {
        "receive_file" -> receive(c, a)
        "photo_files" -> photos(c, a.optString("kind"), a.optInt("count", 1), a.optString("for"))
        else -> PhoneActions.Result(false, "Unknown")
    }

    /** Fetches what the PC offers. A small file is there before this answers; a big one carries on by itself. */
    private fun receive(context: Context, a: JSONObject): PhoneActions.Result {
        val c = context.applicationContext
        val id = a.optString("id"); val size = a.optLong("size", -1); val name = FileNames.safe(a.optString("name"))
        if (!FileNames.isOffer(id) || size < 0) return PhoneActions.Result(false, "That isn't a file offer")
        if (size > Environment.getDataDirectory().usableSpace - KEEP_FREE) return PhoneActions.Result(false, "There isn't enough free space on the phone")
        val over = CountDownLatch(1); var why: String? = null
        getter.execute {
            why = try { fetch(c, id, name, size); null } catch (e: Exception) { e.message ?: "the link broke off" }
            over.countDown()
            if (why != null) note(c, id.hashCode(), "Couldn't fetch $name", why.orEmpty())
        }
        val inTime = over.await(6, TimeUnit.SECONDS)
        return when {
            !inTime -> PhoneActions.Result(true, "Downloading $name", JSONObject().put("saved", false))
            why != null -> PhoneActions.Result(false, "The phone couldn't fetch it: $why")
            else -> PhoneActions.Result(true, "Saved in Download/Jarvis", JSONObject().put("saved", true))
        }
    }

    private fun fetch(c: Context, id: String, name: String, size: Long) {
        var last: Exception? = null
        repeat(3) { n ->
            if (n > 0) Thread.sleep(3000L * n)
            try { fetchOnce(c, id, name, size); return } catch (e: Gone) { throw e } catch (e: IOException) { last = e }
        }
        throw last ?: IOException("the link broke off")
    }

    /** A small text the PC offers, for the app itself ([Study]); nothing is saved. Waits for it. */
    internal fun text(c: Context, id: String, size: Long): String {
        if (!FileNames.isOffer(id)) throw IOException("that isn't an offer")
        val token = token(c) ?: throw IOException("the PC can't be reached")
        http.newCall(Request.Builder().url("${Prefs(c).baseUrl}/api/drop/$id").header("Authorization", "Bearer $token").build()).execute().use { r ->
            val body = r.body
            if (r.code == 404) throw Gone()
            if (!r.isSuccessful || body == null) throw IOException("the PC answered ${r.code}")
            val out = java.io.ByteArrayOutputStream()
            if (copy(body.byteStream(), out, size) { true } != size) throw IOException("it came incomplete")
            return out.toString("UTF-8")
        }
    }

    private class Gone : IOException("the PC no longer offers it")

    private fun fetchOnce(c: Context, id: String, name: String, size: Long) {
        val token = token(c) ?: throw IOException("the PC can't be reached")
        http.newCall(Request.Builder().url("${Prefs(c).baseUrl}/api/drop/$id").header("Authorization", "Bearer $token").build()).execute().use { r ->
            if (r.code == 404) throw Gone()
            val body = r.body
            if (!r.isSuccessful || body == null) throw IOException("the PC answered ${r.code}")
            val mime = mime(name); val cr = c.contentResolver
            val row = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, name); put(MediaStore.Downloads.MIME_TYPE, mime)
                put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/Jarvis"); put(MediaStore.Downloads.IS_PENDING, 1)
            }
            val uri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, row) ?: throw IOException("the phone's storage refused it")
            try {
                val got = (cr.openOutputStream(uri) ?: throw IOException("the phone's storage refused it")).use { to ->
                    copy(body.byteStream(), to, size) { Environment.getDataDirectory().usableSpace > KEEP_FREE / 4 } }
                if (got != size) throw IOException("the file came incomplete")
                cr.update(uri, ContentValues().apply { put(MediaStore.Downloads.IS_PENDING, 0) }, null, null)
            } catch (e: Exception) {
                try { cr.delete(uri, null, null) } catch (_: Exception) { }
                throw if (e is IOException) e else IOException(e.message)
            }
            val view = Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
            note(c, id.hashCode(), "From your PC: $name", "Saved in Download/Jarvis. Tap to open", view, loud = true)
            Telemetry.note("FILES", "received ${name.lowercase()}")
        }
    }

    private fun mime(name: String) = MimeTypeMap.getSingleton()
        .getMimeTypeFromExtension(name.substringAfterLast('.', "").lowercase()) ?: "application/octet-stream"

    /** The latest photos as they are (not scaled down), through the same outbox. */
    fun photos(c: Context, kind: String, count: Int, pc: String = ""): PhoneActions.Result {
        if (!PhoneVitals.photosAllowed(c)) return PhoneActions.Result(false, "Allow Photos for Jarvis on the phone first: app menu, PROTOCOLS, \"Photos\"")
        val files = open(c, PhoneVitals.latestUris(c, kind, count.coerceIn(1, 20)))
        if (files.isEmpty()) return PhoneActions.Result(false, "No photos like that on the phone")
        send(c, files, pc)
        return PhoneActions.Result(true, if (files.size == 1) "1 photo is on its way" else "${files.size} photos are on their way", JSONObject().put("count", files.size))
    }

    // ── notifications ────────────────────────────────────────────────────────

    private fun manager(c: Context) = c.getSystemService(NotificationManager::class.java)

    private fun builder(c: Context, title: String, text: String, loud: Boolean = false): Notification.Builder {
        val ch = if (loud) "from_pc" else CHANNEL
        manager(c)?.createNotificationChannel(if (loud) NotificationChannel(ch, "From your PC", NotificationManager.IMPORTANCE_HIGH)
            else NotificationChannel(ch, "Files to your PC", NotificationManager.IMPORTANCE_LOW))
        return Notification.Builder(c, ch).setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.CYAN).setContentTitle(title).setContentText(text)
    }

    private fun post(c: Context, id: Int, n: Notification) { try { manager(c)?.notify("files", id, n) } catch (e: SecurityException) { } }

    private fun note(c: Context, id: Int, title: String, text: String, tap: Intent? = null, loud: Boolean = false) {
        val open = PendingIntent.getActivity(c, id, tap ?: Intent(c, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        post(c, id, builder(c, title, text, loud).setContentIntent(open).setAutoCancel(true).build())
    }

    private fun progress(c: Context, name: String, left: Int) =
        post(c, NOTE_OUT, builder(c, "Sending to your PC", name + if (left > 1) " · ${left - 1} more" else "").setProgress(0, 0, true).setOngoing(true).build())
}

/** File names on their way in or out, free of Android so it can be unit-tested. */
object FileNames {
    /** A plain file name: no folders, nothing a file system or a notification trips over. */
    fun safe(raw: String): String {
        val base = raw.replace('\\', '/').substringAfterLast('/')
            .filter { it >= ' ' && it != '\u007f' && it !in "<>:\"|?*" && Character.getType(it) != Character.FORMAT.toInt() }.trim().trimStart('.').trimEnd('.', ' ')
        if (base.length <= 120) return base.ifEmpty { "file" }
        val ext = base.substringAfterLast('.', "").takeIf { it.length in 1..12 }
        return if (ext == null) base.take(120) else base.dropLast(ext.length + 1).take(119 - ext.length) + "." + ext
    }

    private val count = java.util.concurrent.atomic.AtomicInteger()

    /** In the outbox: when it was added, a number, "@" and the PC it is for if that is known, then its own name.
     *  The part before the name is the upload's id. */
    fun queued(at: Long, name: String, pc: String = "") = "%013d-%04d-%04d%s~%s".format(java.util.Locale.ROOT, at, count.getAndIncrement() % 10000,
        kotlin.random.Random.nextInt(10000), if (Regex("[a-z0-9-]{1,40}").matches(pc)) "@$pc" else "", safe(name))
    fun id(queued: String) = queued.substringBefore('~')
    fun shown(queued: String) = queued.substringAfter('~')

    fun isOffer(id: String) = Regex("[A-Za-z0-9_-]{16,64}").matches(id)

    fun list(names: List<String>) = if (names.size <= 3) names.joinToString(", ") else names.take(2).joinToString(", ") + " and ${names.size - 2} more"
}
