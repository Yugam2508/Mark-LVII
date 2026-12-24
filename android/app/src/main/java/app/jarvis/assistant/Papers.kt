package app.jarvis.assistant

import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.database.Cursor
import android.database.MatrixCursor
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.ImageDecoder
import android.graphics.pdf.PdfRenderer
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.time.LocalDate
import java.util.Base64
import java.util.concurrent.Callable
import java.util.concurrent.ExecutionException
import java.util.concurrent.Executors

/**
 * Sitting a practice paper on the phone alone, on [PaperActivity]: its pages, the clock, handing in, the marks, and going back
 * through old ones. The rules are in [PaperRules]; the PC's half, which does more, is plugins/_paper_sitting.py.
 *
 * Everything stays in the app's private storage: the pages until the paper is marked, then the questions, your answers and the
 * marks until you delete them. A linked PC is told the marks and the topics, as with quizzes ([Study]). Pages go to Gemini to be read.
 */
object Papers {
    const val TOOL = "practice_paper"
    private const val KEEP = 40
    private const val SIDE = 2000                            // pixels: small handwriting must stay legible
    private const val NOTE = 26_000

    enum class Stage { NEW, READY, RUNNING, DONE }
    class Trouble(message: String) : Exception(message)

    /** Swapped by tests. */
    var now: () -> Long = System::currentTimeMillis
    var open: (Context, Uri) -> List<ByteArray> = ::pagesOf

    /** The one that is being prepared, sat or handed in. */
    class Sitting(val id: String) {
        var stage = Stage.NEW
        var name = ""
        var paper: PaperRules.Paper? = null
        var minutes = 0
        var began = 0L; var ended = 0L; var pausedAt = 0L; var paused = 0L
        val told = LinkedHashSet<String>()                   // what the clock has said
        val hints = LinkedHashMap<String, List<String>>()
        val typed = LinkedHashMap<String, String>()

        // Read once, and only again when there are other pages. Not written down.
        var scheme: Map<String, PaperRules.Entry>? = null
        var written: Map<String, List<PaperRules.Line>>? = null
        var worked: Map<String, String>? = null
        val raw = HashMap<String, JSONObject>()

        fun used(at: Long): Long = if (began == 0L) 0 else maxOf(0, (if (ended > 0) ended else if (pausedAt > 0) pausedAt else at) - began - paused)
        fun left(at: Long): Long = minutes * 60_000L - used(at)
        fun unmark() { raw.clear() }

        fun json(): JSONObject = JSONObject().put("id", id).put("stage", stage.name).put("name", name).put("minutes", minutes).put("began", began).put("ended", ended).put("paused_at", pausedAt).put("paused", paused)
            .put("told", JSONArray(told.toList())).put("hints", JSONObject().also { o -> hints.forEach { (k, v) -> o.put(k, JSONArray(v)) } }).put("typed", JSONObject(typed as Map<*, *>)).also { o -> paper?.let { o.put("paper", it.json()) } }

        companion object {
            fun from(o: JSONObject) = Sitting(o.getString("id")).apply {
                stage = Stage.valueOf(o.getString("stage")); name = o.optString("name"); minutes = o.optInt("minutes"); began = o.optLong("began"); ended = o.optLong("ended"); pausedAt = o.optLong("paused_at"); paused = o.optLong("paused")
                with(PaperRules) { told += o.optJSONArray("told").strings(); o.optJSONObject("hints")?.let { h -> h.keys().forEach { hints[it] = h.optJSONArray(it).strings() } } }
                o.optJSONObject("typed")?.let { t -> t.keys().forEach { typed[it] = t.optString(it) } }
                paper = o.optJSONObject("paper")?.let { PaperRules.Paper.from(it) }
            }
        }
    }

    // ── on this phone ────────────────────────────────────────────────────────

    private var sitting: Sitting? = null
    private var looked = false
    /** The clock of one is running, as far as this has been looked at since the app started. */
    val on: Boolean get() = sitting?.stage == Stage.RUNNING
    /** Goes up with every change: the page looks at it. */
    @Volatile var version = 0
        private set
    /** What is being done now, "" when nothing is. */
    @Volatile var busy = ""
        private set
    /** Why the last thing asked for didn't work. */
    @Volatile var trouble = ""
    @Volatile private var turn = 0                           // goes up when a paper is dropped: work on it that is still going is thrown away

    private fun folder(c: Context) = File(c.filesDir, "papers").apply { mkdirs() }
    private fun desk(c: Context) = File(folder(c), "now").apply { mkdirs() }

    @Synchronized fun current(c: Context): Sitting? {
        if (!looked) { looked = true; sitting = try { Sitting.from(JSONObject(File(desk(c), "state.json").readText())) } catch (e: Exception) { null } }
        return sitting
    }

    fun running(c: Context) = current(c)?.stage == Stage.RUNNING

    /** For tests: as after the app was closed. */
    @Synchronized internal fun forget() { sitting = null; looked = false; busy = ""; trouble = ""; turn++ }

    private fun write(f: File, text: String) {
        val tmp = File(f.path + ".tmp"); tmp.writeText(text)
        if (!tmp.renameTo(f)) throw java.io.IOException("the phone's storage refused it")
    }

    @Synchronized private fun keep(c: Context) { sitting?.let { write(File(desk(c), "state.json"), it.json().toString()) }; version++ }

    /** [kind]: paper, scheme or work. */
    fun pages(c: Context, kind: String): List<File> = desk(c).listFiles { f -> f.name.startsWith("$kind-") && f.name.endsWith(".jpg") }?.sortedBy { it.name }.orEmpty()

    /** The pages that may be seen before the paper is handed in. */
    fun shown(c: Context): List<File> = pages(c, "paper").filterIndexed { i, _ -> i + 1 !in current(c)?.paper?.schemePages.orEmpty() }

    /** Puts the paper away unmarked. */
    @Synchronized fun drop(c: Context) {
        turn++; busy = ""; trouble = ""; sitting = null; looked = true
        desk(c).deleteRecursively()
        quiet(c); version++
    }

    // ── pages ────────────────────────────────────────────────────────────────

    private fun jpeg(b: Bitmap): ByteArray = ByteArrayOutputStream().use { b.compress(Bitmap.CompressFormat.JPEG, 82, it); b.recycle(); it.toByteArray() }

    private fun picture(s: ImageDecoder.Source): ByteArray = jpeg(ImageDecoder.decodeBitmap(s) { d, info, _ ->
        val k = SIDE.toDouble() / maxOf(info.size.width, info.size.height)
        if (k < 1) d.setTargetSize((info.size.width * k).toInt().coerceAtLeast(1), (info.size.height * k).toInt().coerceAtLeast(1))
        d.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
    })

    /** Every page of a photo or a PDF. Throws [Trouble]. */
    private fun pagesOf(c: Context, u: Uri): List<ByteArray> {
        if (u.scheme != "content") throw Trouble("That can't be opened.")
        if (u.authority == PaperShot.AUTHORITY) return listOf(picture(ImageDecoder.createSource(PaperShot.file(c))))
        if (u.authority.orEmpty().startsWith(c.packageName)) throw Trouble("That can't be opened.")
        val type = c.contentResolver.getType(u).orEmpty()
        if (type.startsWith("image/")) return listOf(picture(ImageDecoder.createSource(c.contentResolver, u)))
        if (type != "application/pdf") throw Trouble("Only photos and PDFs can be read here. For another kind of file, open it, and share or print it as a PDF.")
        val fd = c.contentResolver.openFileDescriptor(u, "r") ?: throw Trouble("That can't be opened.")
        try {
            PdfRenderer(fd).use { pdf ->
                if (pdf.pageCount > PaperRules.MAX_PAGES) throw Trouble("That file has ${pdf.pageCount} pages, which is a book rather than a paper.")
                return (0 until pdf.pageCount).map { i -> pdf.openPage(i).use { p ->
                    val k = SIDE.toFloat() / maxOf(p.width, p.height)
                    val b = Bitmap.createBitmap((p.width * k).toInt().coerceAtLeast(1), (p.height * k).toInt().coerceAtLeast(1), Bitmap.Config.ARGB_8888).apply { eraseColor(Color.WHITE) }
                    p.render(b, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY); jpeg(b)
                } }
            }
        } catch (e: SecurityException) { throw Trouble("That PDF is protected with a password.") } finally { try { fd.close() } catch (e: Exception) { } }
    }

    private fun work(what: String, body: (Int) -> Unit) {
        val mine = synchronized(this) { if (busy.isNotEmpty()) return; busy = what; trouble = ""; version++; turn }
        Solo.background {
            val why = try { body(mine); "" } catch (e: Trouble) { e.message.orEmpty() } catch (e: TextTalk.Failed) { e.message.orEmpty() }
                catch (e: OutOfMemoryError) { "That was too big for the phone. Try fewer pages." } catch (e: Exception) { "That didn't work. Try again." }
            synchronized(this) { if (mine == turn) { busy = ""; trouble = why; version++ } }
        }
    }

    private fun step(mine: Int, what: String) = synchronized(this) { if (mine != turn) throw Trouble(""); busy = what; version++ }

    /** Adds photos or PDFs. */
    fun add(context: Context, kind: String, uris: List<Uri>) {
        val c = context.applicationContext
        if (uris.isEmpty()) return
        val names = uris.map { nameOf(c, it) }
        work(if (uris.size == 1) "Adding the page" else "Adding the pages") { mine ->
            val got = uris.flatMap { open(c, it) }
            synchronized(this) {
                if (mine != turn) return@synchronized
                val s = current(c) ?: Sitting(java.util.UUID.randomUUID().toString().take(8)).also { sitting = it }
                val have = pages(c, kind)
                if (have.size + got.size > PaperRules.MAX_PAGES) throw Trouble("That is more than ${PaperRules.MAX_PAGES} pages.")
                var n = have.lastOrNull()?.name?.substringAfter('-')?.substringBefore('.')?.toIntOrNull() ?: 0
                got.forEach { File(desk(c), "$kind-%03d.jpg".format(java.util.Locale.ROOT, ++n)).writeBytes(it) }
                if (kind == "paper" && s.name.isEmpty()) s.name = names.firstOrNull { it.isNotEmpty() }.orEmpty()
                changed(s, kind); keep(c)
            }
        }
    }

    private fun changed(s: Sitting, kind: String) { when (kind) { "scheme" -> { s.scheme = null; s.worked = null; s.unmark() }; "work" -> { s.written = null; s.worked = null; s.unmark() } } }

    @Synchronized fun removeLast(c: Context, kind: String) { pages(c, kind).lastOrNull()?.delete(); current(c)?.let { changed(it, kind) }; keep(c) }

    private fun nameOf(c: Context, u: Uri): String = if (u.authority == PaperShot.AUTHORITY) "" else try {
        c.contentResolver.query(u, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null }.orEmpty()
            .let { if (it.endsWith(".pdf", true)) it.dropLast(4).replace('_', ' ').trim() else "" }.take(80)
    } catch (e: Exception) { "" }

    // ── reading it ───────────────────────────────────────────────────────────

    private val pool = Executors.newFixedThreadPool(3) { Thread(it, "jarvis-paper").apply { isDaemon = true } }

    /** [body] for all, a few at the same time, in order. One that Gemini refuses gives null, unless all are refused. */
    private fun <T, R> each(items: List<T>, body: (T) -> R?): List<R?> {
        var last: TextTalk.Failed? = null
        val out = items.map { pool.submit(Callable { body(it) }) }.map { f -> try { f.get() } catch (e: ExecutionException) { last = e.cause as? TextTalk.Failed ?: throw e; null } }
        last?.let { if (out.all { r -> r == null }) throw it }
        return out
    }

    private fun ask(c: Context, prompt: String, pictures: List<File>, key: String): JSONObject? {
        val body = Gemini.pagesBody(prompt, pictures.map { Base64.getEncoder().encodeToString(it.readBytes()) })
        repeat(2) { PaperRules.reply(TextTalk.work(c, body), key)?.let { return it } }
        return null
    }

    /** The replies for all pages, and the numbers of those nobody could read. */
    private fun readPages(c: Context, files: List<File>, overlap: Int, key: String, prompt: (List<Int>) -> String): Pair<List<Pair<List<Int>, JSONObject>>, List<Int>> {
        val runs = PaperRules.runs(files.size, overlap)
        val got = runs.zip(each(runs) { run -> ask(c, prompt(run), run.map { files[it] }, key) }).mapNotNull { (run, r) -> r?.let { run to it } }
        val read = got.flatMap { it.first }.toSet()
        return got to files.indices.filter { it !in read }.map { it + 1 }
    }

    fun read(context: Context) {
        val c = context.applicationContext
        if (current(c)?.stage != Stage.NEW) return
        work("Reading the paper") { mine ->
            val files = pages(c, "paper")
            if (files.isEmpty()) throw Trouble("Add the pages of the paper first.")
            val known = Study.use(c) { b -> b.list().map { it.optString("topic") }.takeLast(40) }
            val (found, unread) = readPages(c, files, 1, "questions") { PaperRules.paperPrompt(it, known) }
            if (found.isEmpty()) throw Trouble("The pages couldn't be read. Try again, or take sharper photos.")
            val paper = PaperRules.paper(found, unread, current(c)?.name.orEmpty()) ?: throw Trouble("I found no questions on that.")
            synchronized(this) {
                val s = sitting?.takeIf { mine == turn } ?: return@synchronized
                s.paper = paper; s.minutes = paper.minutes.takeIf { it > 0 } ?: PaperRules.guess(paper); s.stage = Stage.READY; keep(c)
            }
        }
    }

    // ── the clock ────────────────────────────────────────────────────────────

    @Synchronized fun setMinutes(c: Context, m: Int) { current(c)?.takeIf { it.stage == Stage.READY }?.let { it.minutes = m.coerceIn(5, 300); keep(c) } }

    @Synchronized fun begin(c: Context): Boolean {
        val s = current(c)?.takeIf { it.stage == Stage.READY } ?: return false
        s.stage = Stage.RUNNING; s.began = now(); keep(c); arm(c); showClock(c)
        return true
    }

    @Synchronized fun pause(c: Context, on: Boolean): Boolean {
        val s = current(c)?.takeIf { it.stage == Stage.RUNNING } ?: return false
        if (on && s.pausedAt == 0L) s.pausedAt = now() else if (!on && s.pausedAt > 0) { s.paused += now() - s.pausedAt; s.pausedAt = 0 }
        keep(c); arm(c); showClock(c)
        return true
    }

    /** Stops the clock. What was written can be added now. */
    @Synchronized fun handIn(c: Context): Boolean {
        val s = current(c)?.takeIf { it.stage == Stage.RUNNING || it.stage == Stage.READY } ?: return false
        if (s.stage == Stage.RUNNING) s.ended = if (s.pausedAt > 0) s.pausedAt else now()
        s.stage = Stage.DONE; keep(c); quiet(c)
        return true
    }

    private fun alarm(c: Context) = PendingIntent.getBroadcast(c, NOTE, Intent(c, PaperReceiver::class.java), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    /** Sets the alarm for the next thing the clock has to say. Also after a restart. */
    @Synchronized fun arm(c: Context) {
        val am = c.getSystemService(AlarmManager::class.java) ?: return
        am.cancel(alarm(c))
        val s = current(c)?.takeIf { it.stage == Stage.RUNNING && it.pausedAt == 0L } ?: return
        val next = PaperRules.calls(s.minutes).firstOrNull { it.first !in s.told } ?: return
        val at = now() + maxOf(0, s.left(now()) - next.second)
        try {
            if (TriggerEngine.exactAlarms(c)) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, alarm(c)) else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, alarm(c))
        } catch (e: SecurityException) { am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, alarm(c)) }
    }

    /** After a restart of the phone or an update: the clock went on. */
    fun back(c: Context) { if (running(c)) { arm(c); showClock(c) } }

    @Synchronized fun onAlarm(c: Context) {
        val s = current(c)?.takeIf { it.stage == Stage.RUNNING && it.pausedAt == 0L } ?: return
        val left = s.left(now())
        val due = PaperRules.calls(s.minutes).filter { it.second + 1000 >= left && it.first !in s.told }
        if (due.isNotEmpty()) {
            s.told += due.map { it.first }; keep(c)
            val name = due.last().first; val say = PaperRules.call(name, s.minutes)
            val more = when (name) { "half" -> PaperRules.pace(s.paper!!, s.used(now()).toDouble() / (s.minutes * 60_000L)).let { if (it.isEmpty()) "" else "At an even pace you would be at about $it." }
                "over" -> "Hand in now, or carry on: the extra time is noted."; else -> "" }
            showClock(c, say, more)
            SoloVoice.tell("[SYSTEM] The user is sitting a practice paper. Say only this, in a few words: $say $more Don't talk about its questions.")
        }
        arm(c)
    }

    private fun page(c: Context) = PendingIntent.getActivity(c, NOTE, PaperActivity.intent(c), PendingIntent.FLAG_IMMUTABLE)

    /** The clock among the notifications, running by itself; with [say] it also makes a sound. */
    private fun showClock(c: Context, say: String = "", more: String = "") {
        val s = current(c) ?: return; val nm = c.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannel(NotificationChannel("paper", "Practice paper clock", NotificationManager.IMPORTANCE_LOW))
        nm.createNotificationChannel(NotificationChannel("paper_time", "Practice paper time calls", NotificationManager.IMPORTANCE_HIGH))
        val left = s.left(now())
        fun build(channel: String) = Notification.Builder(c, channel).setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.AMBER).setContentIntent(page(c)).setVisibility(Notification.VISIBILITY_PUBLIC)
        val clock = build("paper").setOngoing(true).setOnlyAlertOnce(true).setContentTitle(if (s.pausedAt > 0) "Practice paper: paused" else "Practice paper")
            .setContentText(if (s.pausedAt > 0) "${PaperRules.clock(left)} left" else if (left > 0) "Tap to see it, or to hand in" else "Over time")
        if (s.pausedAt == 0L) clock.setWhen(now() + left).setShowWhen(true).setUsesChronometer(true).setChronometerCountDown(true) else clock.setShowWhen(false)
        try {
            nm.notify(NOTE, clock.build())
            if (say.isNotEmpty()) nm.notify(NOTE + 1, build("paper_time").setCategory(Notification.CATEGORY_ALARM).setContentTitle(say).setContentText(more).setAutoCancel(true).build())
        } catch (e: SecurityException) { }
    }

    private fun quiet(c: Context) {
        c.getSystemService(AlarmManager::class.java)?.cancel(alarm(c))
        c.getSystemService(NotificationManager::class.java)?.let { it.cancel(NOTE); it.cancel(NOTE + 1) }
    }

    // ── a hint ───────────────────────────────────────────────────────────────

    /** One nudge for question [id]; noted next to its mark. Takes seconds. Throws [Trouble]. */
    fun hint(c: Context, id: String, stuck: String = ""): String {
        val s = current(c)?.takeIf { it.stage == Stage.RUNNING } ?: throw Trouble("No paper is being sat.")
        val q = s.paper?.find(id) ?: throw Trouble("There is no such question.")
        val before = synchronized(this) { s.hints[id].orEmpty() }
        val h = try { PaperRules.hint(TextTalk.quick(c, Gemini.plainBody(PaperRules.hintPrompt(q, before, stuck))), q) } catch (e: TextTalk.Failed) { throw Trouble(e.message.orEmpty()) }
        if (h.isEmpty()) throw Trouble("I found no hint that doesn't give the answer away.")
        synchronized(this) { if (s === sitting) { s.hints[id] = s.hints[id].orEmpty() + h; keep(c) } }
        return h
    }

    // ── marking ──────────────────────────────────────────────────────────────

    @Synchronized fun type(c: Context, answers: Map<String, String>) {
        val s = current(c)?.takeIf { it.stage == Stage.DONE } ?: return
        val now = answers.filterValues { it.isNotBlank() }
        if (now == s.typed.toMap()) return
        s.typed.clear(); s.typed += now; s.worked = null; s.unmark(); keep(c)
    }

    fun mark(context: Context) {
        val c = context.applicationContext
        val s = current(c)?.takeIf { it.stage == Stage.DONE } ?: return
        val paper = s.paper ?: return
        work("Reading what you wrote") { mine ->
            val photos = pages(c, "work"); var missed = 0
            if (photos.isEmpty() && s.typed.isEmpty()) throw Trouble("Add a photo of each page you wrote, or type your answers.")
            val written = s.written ?: readPages(c, photos, 0, "lines") { PaperRules.answersPrompt(it, paper.questions) }.let { (found, unread) ->
                missed = unread.size
                PaperRules.answers(found.map { it.second }, paper.questions).also { if (missed == 0) s.written = it } }
            if (missed > 0) throw Trouble("$missed of your pages couldn't be read. Try again, or take ${if (missed == 1) "it" else "them"} again, sharper.")
            val answers = paper.questions.mapNotNull { q -> (written[q.id].orEmpty() + PaperRules.typed(s.typed[q.id].orEmpty())).takeIf { it.isNotEmpty() }?.let { q.id to it } }.toMap()
            if (answers.isEmpty()) throw Trouble("I found no answers to this paper in that. The question numbers have to be on the pages.")

            val key = if (pages(c, "scheme").isNotEmpty()) pages(c, "scheme") else pages(c, "paper").filterIndexed { i, _ -> i + 1 in paper.schemePages }
            val scheme = s.scheme ?: if (key.isEmpty()) emptyMap() else {
                step(mine, "Reading the mark scheme")
                val (found, unread) = readPages(c, key, 1, "answers") { PaperRules.schemePrompt(it, paper.questions) }
                if (unread.isNotEmpty()) throw Trouble("Part of the mark scheme couldn't be read. Try again, or remove it to be marked without one.")
                PaperRules.scheme(found.map { it.second }, paper.questions)
            }
            s.scheme = scheme

            val worked = s.worked ?: HashMap<String, String>().also { all ->
                val todo = PaperRules.toSolve(paper.questions, scheme, answers).chunked(PaperRules.IN_ONE)
                if (todo.isNotEmpty()) step(mine, "Working out the answers")
                val files = pages(c, "paper")
                val jobs = todo.flatMap { listOf(it to false, it to true) }
                val got = each(jobs) { (some, second) -> ask(c, PaperRules.solvePrompt(some, second), some.filter { it.figure }.map { it.page - 1 }.distinct().mapNotNull { files.getOrNull(it) }, "answers") }
                todo.forEachIndexed { i, some -> all += PaperRules.solved(got[2 * i], got[2 * i + 1], some) }
            }
            s.worked = worked

            step(mine, "Marking")
            val checks = paper.questions.associate { it.id to PaperRules.check(it, answers[it.id].orEmpty(), scheme[it.id], worked[it.id]) }
            val todo = paper.questions.filter { it.id in answers && it.id !in s.raw }.chunked(PaperRules.IN_ONE)
            // A question that got no answer at all is asked once more, by itself or with the others that got none.
            for (some in listOf(todo, null)) each(some ?: paper.questions.filter { it.id in answers && it.id !in s.raw }.chunked(PaperRules.IN_ONE)) { qs ->
                PaperRules.marked(TextTalk.work(c, Gemini.plainBody(PaperRules.markPrompt(qs, answers, scheme, checks))), qs).also { synchronized(s.raw) { s.raw += it } } }
            val results = paper.questions.associate { it.id to PaperRules.settle(it, answers[it.id].orEmpty(), scheme[it.id], checks.getValue(it.id), s.raw[it.id]) }
            if (results.values.none { it.status == "marked" }) throw Trouble("The marking didn't work. Try again in a moment.")
            synchronized(this) {
                if (mine != turn) return@synchronized
                val o = Old(s.id, LocalDate.now().toString(), s.minutes, if (s.began > 0) Math.round(s.used(now()) / 60_000.0).toInt() else -1, scheme.isNotEmpty(), paper,
                    answers.mapValues { (_, l) -> l.map { it.text } }, LinkedHashMap(results), s.hints.mapValues { it.value.size })
                file(c, o); count(c, o, paper.questions.map { it.id })
                last = o.id; drop(c)
            }
            Hub.shareMemory()
        }
    }

    /** The one marked just now, for the page to open. */
    @Volatile var last = ""

    // ── old papers ───────────────────────────────────────────────────────────

    /** A marked paper. [used]: minutes, -1 without a clock. [sent]: the PC has these marks. */
    class Old(val id: String, val date: String, val minutes: Int, val used: Int, val scheme: Boolean, val paper: PaperRules.Paper, val answers: Map<String, List<String>>,
              val results: LinkedHashMap<String, PaperRules.Result>, val hints: Map<String, Int>, var rev: Int = 1, var sent: Boolean = false) {
        val total get() = PaperRules.total(paper, results)

        fun weak(): List<String> { val late = PaperRules.notReached(paper, results); val ids = PaperRules.counted(paper, results)
            return paper.questions.filter { q -> q.id !in late && (q.id in ids || results.getValue(q.id).status != "blank") && PaperRules.verdict(results.getValue(q.id), hints[q.id] ?: 0) in setOf("partly", "wrong") }.map { it.topic }.distinct() }

        fun json(): JSONObject = JSONObject().put("id", id).put("date", date).put("minutes", minutes).put("used", used).put("scheme", scheme).put("paper", paper.json()).put("rev", rev).put("sent", sent)
            .put("answers", JSONObject().also { o -> answers.forEach { (k, v) -> o.put(k, JSONArray(v)) } }).put("results", JSONArray(results.values.map { it.json() })).put("hints", JSONObject(hints))

        /** What the PC is told: marks and topics, no question and no answer. */
        fun row(): JSONObject = total.let { t -> JSONObject().put("id", id).put("rev", rev).put("title", paper.title).put("subject", paper.subject).put("date", date).put("minutes", minutes).put("used", if (used < 0) JSONObject.NULL else used)
            .put("got", t.got).put("low", t.low).put("high", t.high).put("of", t.of).put("with_scheme", scheme)
            .put("questions", JSONArray(paper.questions.map { JSONObject().put("q", it.label).put("topic", it.topic).put("got", results.getValue(it.id).got).put("of", it.marks) })) }

        companion object {
            fun from(o: JSONObject): Old = with(PaperRules) { Old(o.getString("id"), o.getString("date"), o.getInt("minutes"), o.getInt("used"), o.getBoolean("scheme"), PaperRules.Paper.from(o.getJSONObject("paper")),
                o.getJSONObject("answers").let { a -> a.keys().asSequence().associateWith { a.optJSONArray(it).strings() } }, LinkedHashMap(o.getJSONArray("results").objects().map { PaperRules.Result.from(it) }.associateBy { it.id }),
                o.getJSONObject("hints").let { h -> h.keys().asSequence().associateWith { h.getInt(it) } }, o.optInt("rev", 1), o.optBoolean("sent")) }
        }
    }

    private fun name(id: String) = "old-$id.json"
    private fun file(c: Context, o: Old) {
        write(File(folder(c), name(o.id)), o.json().toString()); version++
        olds(c).drop(KEEP).forEach { File(folder(c), name(it.id)).delete() }
    }

    /** Newest first. */
    @Synchronized fun olds(c: Context): List<Old> = folder(c).listFiles { f -> f.name.startsWith("old-") && f.name.endsWith(".json") }.orEmpty().sortedByDescending { it.lastModified() }
        .mapNotNull { try { Old.from(JSONObject(it.readText())) } catch (e: Exception) { null } }.sortedByDescending { it.date }

    @Synchronized fun remove(c: Context, id: String): Boolean = Regex("[0-9a-f]{8}").matches(id) && File(folder(c), name(id)).delete().also { version++ }

    /** You decide what a question gets. */
    @Synchronized fun settle(c: Context, o: Old, id: String, got: Double) {
        val r = o.results[id] ?: return
        o.results[id] = PaperRules.byHand(r, got); o.rev++; o.sent = false
        file(c, o); count(c, o, listOf(id)); Hub.shareMemory()
    }

    /** Counts questions for their topics, beside the quizzes. The file is named as on the PC, so that a plan for the subject finds it. */
    private fun count(c: Context, o: Old, ids: List<String>) {
        val counted = PaperRules.counted(o.paper, o.results); val late = PaperRules.notReached(o.paper, o.results)
        val file = o.paper.subject.replace('/', ' ').trim().let { if (it.isEmpty()) "Problems" else "$it papers" }
        for (q in o.paper.questions) {
            val r = o.results.getValue(q.id); val v = PaperRules.verdict(r, o.hints[q.id] ?: 0)
            if (q.id !in ids || v.isEmpty() || q.id in late || (q.id !in counted && r.status == "blank")) continue
            try { Study.use(c, change = true) { it.mark("${o.id}-${q.id}", file, q.topic, "", v, o.date) } } catch (e: java.io.IOException) { }
        }
    }

    // ── in step with the PC ──────────────────────────────────────────────────

    fun unsent(c: Context): JSONArray = JSONArray(olds(c).filter { !it.sent }.map { it.row() })

    /** The PC has them: pairs of an id and the number of the change it heard of. */
    @Synchronized fun acknowledged(c: Context, a: JSONArray?) {
        val heard = with(PaperRules) { (0 until (a?.length() ?: 0)).mapNotNull { a?.optJSONArray(it) }.associate { it.optString(0) to it.optInt(1) } }
        if (heard.isNotEmpty()) olds(c).filter { !it.sent && heard[it.id] == it.rev }.forEach { it.sent = true; try { val f = File(folder(c), name(it.id)); val at = f.lastModified(); write(f, it.json().toString()); f.setLastModified(at) } catch (e: java.io.IOException) { } }
    }

    // ── the tool ─────────────────────────────────────────────────────────────

    private fun done(s: String) = PhoneActions.Result(true, s)
    private fun failed(s: String) = PhoneActions.Result(false, s)

    fun run(context: Context, a: JSONObject): PhoneActions.Result {
        val c = context.applicationContext; val s = current(c)
        fun screen(say: String) = PhoneActions.showPaper(c).let { if (it.ok) done(say) else it }
        return when (val action = a.optString("action")) {
            "begin" -> if (s?.stage == Stage.READY && begin(c)) done("The clock is running: ${s.minutes} minutes. Say they may begin, nothing more. $RULE")
                else if (s?.stage == Stage.RUNNING) time(s) else screen("No paper is ready yet. The page is open: they add photos or a PDF of the paper there, and press Read it.")
            "time" -> if (s == null || s.began == 0L) failed("No paper is being sat") else time(s)
            "pause", "resume" -> if (pause(c, action == "pause")) done("${if (action == "pause") "Paused" else "Going on"}, ${PaperRules.clock(s!!.left(now()))} left") else failed("No paper is being sat")
            "hint" -> {
                if (s?.stage != Stage.RUNNING) return failed("No paper is being sat")
                val hit = PaperRules.match(a.optString("question"), s.paper!!.questions.map { it.id })
                if (hit.size != 1) return failed("Ask which question: " + (hit.ifEmpty { s.paper!!.questions.map { it.id } }).joinToString(", ") { PaperRules.label(it) })
                Solo.readPrivate()
                try { done("Give this nudge and nothing more: ${hint(c, hit[0], a.optString("stuck"))}") } catch (e: Trouble) { failed(e.message.orEmpty()) }
            }
            "hand_in" -> if (handIn(c)) screen("The clock is stopped. The page is open: they add a photo of each page there, or type, and press Mark it.") else if (s?.stage == Stage.DONE) screen("It was handed in. The page is open to add what they wrote.") else failed("No paper is being sat")
            "results" -> { Solo.readPrivate(); results(c, a.optString("question")) }
            else -> screen("The practice paper page is open.")
        }
    }

    private fun time(s: Sitting): PhoneActions.Result {
        val left = s.left(now()); val m = Math.round(kotlin.math.abs(left) / 60_000.0)
        if (s.ended > 0) return done("It was handed in after ${Math.round(s.used(now()) / 60_000.0)} minutes")
        return done(if (left > 0) "$m minute${if (m == 1L) "" else "s"} left${if (s.pausedAt > 0) ", paused" else ""}" + PaperRules.pace(s.paper!!, s.used(now()).toDouble() / (s.minutes * 60_000L)).let { if (it.isEmpty()) "" else ". At an even pace: $it" } else "Time is up, by $m minute${if (m == 1L) "" else "s"}")
    }

    /** The last marked paper, or one question of it. */
    private fun results(c: Context, which: String): PhoneActions.Result {
        val all = olds(c); val o = all.firstOrNull() ?: return done("No paper has been marked on this phone yet.")
        val t = o.total
        val hit = PaperRules.match(which, o.paper.questions.map { it.id })
        if (hit.isNotEmpty()) return done(hit.take(4).joinToString("\n\n") { id -> val q = o.paper.find(id)!!; val r = o.results.getValue(id)
            "Question ${q.label}: ${q.text}\nThey wrote: ${o.answers[id].orEmpty().joinToString(" | ").ifEmpty { "nothing" }}\nMarks: ${PaperRules.n(r.got)} of ${PaperRules.n(r.marks)}. " + r.points.joinToString("; ") { "${if (it.earned) "got" else "missed"} ${PaperRules.n(it.marks)} for ${it.what}" } +
                (if (r.answer.isEmpty()) "" else "\nAnswer: ${r.answer}") + r.doubts().joinToString("") { "\nNot sure: $it" } } + "\nExplain in a few sentences where it went wrong. The marks can be changed on the page.")
        return done("${o.paper.title}, ${o.date}: ${PaperRules.n(t.got)} of ${PaperRules.n(t.of)}" + (if (t.span.isEmpty()) "" else ", somewhere from ${t.span}") + (if (o.scheme) ", marked with the mark scheme" else ", your own marking without a mark scheme: say so") +
            o.weak().take(5).let { if (it.isEmpty()) "" else "\nTo go over again: " + it.joinToString(", ") } + all.drop(1).take(4).joinToString("") { p -> "\nBefore that: ${p.paper.title}, ${p.date}, ${PaperRules.n(p.total.got)} of ${PaperRules.n(p.total.of)}" })
    }

    private const val RULE = "Until it is handed in, help with none of its questions, except for a hint they ask for (practice_paper action=hint)."

    /** For the instructions of a conversation while a paper is being sat. */
    fun note(c: Context): String = if (!running(c)) "" else "\n[PRACTICE PAPER] The user is sitting a practice paper on this phone. $RULE Also not by looking at a photo or through the camera.\n"
}

class PaperReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) = Papers.onAlarm(context.applicationContext)
}

/** Where the phone's camera app puts the page it takes for [PaperActivity]: one file, that only the app it is handed to may write. */
class PaperShot : ContentProvider() {
    override fun onCreate() = true
    override fun getType(uri: Uri) = "image/jpeg"
    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor? = ParcelFileDescriptor.open(file(context!!), ParcelFileDescriptor.parseMode(mode))
    override fun query(uri: Uri, p: Array<String>?, s: String?, a: Array<String>?, o: String?): Cursor =
        MatrixCursor(arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE)).apply { addRow(arrayOf<Any>("page.jpg", file(context!!).length())) }
    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, s: String?, a: Array<String>?) = 0
    override fun update(uri: Uri, values: ContentValues?, s: String?, a: Array<String>?) = 0

    companion object {
        const val AUTHORITY = "app.jarvis.assistant.paper"
        val uri: Uri get() = Uri.parse("content://$AUTHORITY/page.jpg")
        fun file(c: Context) = File(c.cacheDir, "paper-shot.jpg")
    }
}
