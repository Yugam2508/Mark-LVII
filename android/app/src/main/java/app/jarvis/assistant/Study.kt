package app.jarvis.assistant

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.LocalDate
import java.time.OffsetDateTime
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * "Quiz me on the last lecture", on the phone alone: aloud, in the chat, or on [QuizActivity]. The questions come from
 * lectures recorded here ([Lecture]) and from chapters the PC put on this phone when you asked for it (plugins/_study_phone.py).
 * Those come over the link and stay in the app's private storage. Questions and answers are never written down; what they were
 * about is kept with when it is due again ([StudyRules.Book]), in step with the PC's study coach over the link.
 */
object Study {
    const val TOOL = "quiz"
    /** What the PC calls to hand over a chapter. */
    const val ABILITY = "study_material"
    private const val MAX_BYTES = 6L * 1024 * 1024
    private const val MAX_SOURCES = 60

    /** How long a question may take before a conversation is told that it is coming. Changed by tests. */
    var wait = 5000L
    /** Is a spoken conversation going on? Changed by tests. */
    var aloud: () -> Boolean = { SoloVoice.talking }
    private const val MARK_WAIT = 12L

    @Volatile var quiz: StudyRules.Quiz? = null
        private set
    /** On [QuizActivity] now, so Jarvis doesn't ask as well. */
    @Volatile var onScreen = false
    @Volatile private var turn = 0                         // goes up with every quiz asked for and every stop: a late one is dropped
    private val asked = ArrayDeque<String>()               // so that a second quiz on a chapter isn't the same one

    // ── kept on this phone ───────────────────────────────────────────────────

    private fun folder(c: Context) = File(c.filesDir, "study").apply { mkdirs() }
    private var book: StudyRules.Book? = null

    @Synchronized fun <T> use(c: Context, change: Boolean = false, body: (StudyRules.Book) -> T): T {
        val f = File(folder(c), "topics.json")
        val b = book ?: (try { StudyRules.Book.fromJson(f.readText()) } catch (e: Exception) { null } ?: StudyRules.Book()).also { book = it }
        if (b.from.isEmpty()) b.from = java.util.UUID.randomUUID().toString().take(12)
        return body(b).also { if (change) write(f, b.toJson()) }
    }

    /** For tests: as after the app was closed. */
    @Synchronized internal fun forget() { book = null; quiz = null; turn++; synchronized(asked) { asked.clear() }; onScreen = false }

    private fun write(f: File, text: String) {
        val tmp = File(f.path + ".tmp"); tmp.writeText(text)
        if (!tmp.renameTo(f)) throw java.io.IOException("the phone's storage refused it")
    }

    private val opened = HashMap<String, Pair<Long, StudyRules.Source>>()      // a textbook takes a while to read

    private fun part(f: File): StudyRules.Source? = synchronized(opened) {
        val at = f.lastModified()
        opened[f.path]?.takeIf { it.first == at }?.second ?: read(f)?.also { opened[f.path] = at to it }
    }

    private fun material(c: Context): List<File> = folder(c).listFiles { f -> f.name.startsWith("part-") && f.name.endsWith(".json") }.orEmpty().toList()

    private fun read(f: File): StudyRules.Source? = try {
        val o = JSONObject(f.readText()); val a = o.getJSONArray("passages")
        StudyRules.Source(o.getString("id"), o.getString("title"), o.getString("file"), o.optLong("at") * 1000, (0 until a.length()).map { i ->
            a.getJSONObject(i).let { StudyRules.Passage(it.getString("file"), it.optString("where"), it.getString("text")) } })
    } catch (e: Exception) { null }

    /** Everything to ask from, newest first. */
    fun sources(c: Context): List<StudyRules.Source> {
        val lectures = Lecture.jobs(c).filter { it.state != "recording" && (it.notes.exists() || it.words.exists()) }.mapNotNull { j ->
            val name = StudyRules.lectureFile(j.started, j.o.optString("title"), j.kind)
            fun text(f: File) = if (f.exists()) f.readText() else ""
            StudyRules.lecture(name, text(j.notes), text(j.words)).takeIf { it.isNotEmpty() }
                ?.let { StudyRules.Source("lecture-" + j.dir.name, "${j.title}, ${LectureRules.span(j.started, 0).substringBefore(',')}", name, j.started, it, lecture = true) }
        }
        return (lectures + material(c).mapNotNull { part(it) }).sortedByDescending { it.at }
    }

    /** Takes a chapter off the phone. The PC keeps its file, and the topics stay. */
    fun remove(c: Context, id: String): Boolean = Regex("[0-9a-f]{8,64}").matches(id) && File(folder(c), "part-$id.json").delete()

    /** The PC offers a chapter: fetched and on disk before this answers. */
    fun receive(context: Context, a: JSONObject): PhoneActions.Result {
        val c = context.applicationContext
        if (a.optLong("size", -1) !in 1..MAX_BYTES) return PhoneActions.Result(false, "it is too much for the phone")
        return try {
            val o = JSONObject(FileDrop.text(c, a.optString("id"), a.optLong("size")))
            val id = o.getString("id"); val file = File(folder(c), "part-$id.json")
            if (!Regex("[0-9a-f]{8,64}").matches(id) || o.getString("title").isBlank() || o.getJSONArray("passages").length() == 0) return PhoneActions.Result(false, "the phone couldn't read it")
            if (!file.exists() && material(c).size >= MAX_SOURCES) return PhoneActions.Result(false, "the phone holds $MAX_SOURCES chapters already; remove some there first")
            write(file, o.toString())
            synchronized(opened) { opened.remove(file.path) }
            if (read(file) == null) { file.delete(); return PhoneActions.Result(false, "the phone couldn't read it") }
            PhoneActions.Result(true, "It is on the phone")
        } catch (e: java.io.IOException) { PhoneActions.Result(false, "the phone couldn't fetch it: ${e.message}")
        } catch (e: org.json.JSONException) { PhoneActions.Result(false, "the phone couldn't read it") }
    }

    // ── in step with the PC ──────────────────────────────────────────────────

    fun message(c: Context): JSONObject = use(c) { JSONObject(it.message().toString()) }.put("papers", Papers.unsent(c))

    /** An older PC, or a hub without a study coach, says nothing: the marks wait here for one that does. */
    fun onPc(c: Context, o: JSONObject) {
        val fresh = o.optJSONObject("study") ?: return
        Papers.acknowledged(c, o.optJSONArray("paper_ack"))
        use(c, change = true) { it.acknowledged(o.optInt("study_ack", 0)); it.replace(fresh, System.currentTimeMillis()) }
    }

    fun lines(c: Context): List<String> = use(c) { it.lines(OffsetDateTime.now()) }

    /** For "my day": what to go over again today. */
    fun dueToday(c: Context): String = use(c) { b -> b.due(LocalDate.now()).map { it.optString("topic") }.distinct() }
        .let { if (it.isEmpty()) "" else "Study topics to go over again: " + it.take(3).joinToString(", ") + if (it.size > 3) " and ${it.size - 3} more" else "" }

    // ── a quiz ───────────────────────────────────────────────────────────────

    class Trouble(message: String) : Exception(message)

    /** Writes the questions and opens the quiz; null when another one was asked for meanwhile. Takes many seconds. Throws [Trouble]. */
    fun begin(context: Context, part: StudyRules.Found, count: Int): StudyRules.Quiz? {
        val c = context.applicationContext
        val mine = synchronized(this) { quiz = null; ++turn }
        val files = part.passages.map { it.file.lowercase() }.toSet()
        val known = use(c) { b -> b.list().filter { it.optString("file").lowercase() in files }.map { it.optString("topic") }.takeLast(30) }
        fun write(avoid: List<String>) = StudyRules.write(part.passages, count.coerceIn(1, StudyRules.MAX_QUESTIONS), avoid, known) { TextTalk.work(c, Gemini.plainBody(it)) }
        val before = synchronized(asked) { asked.toList() }
        val questions = try {
            write(before).ifEmpty { if (before.isEmpty()) emptyList() else write(emptyList()) }        // a short lecture has been asked in full: start again
        } catch (e: TextTalk.Failed) { throw Trouble(e.message.orEmpty()) }
        if (questions.isEmpty()) throw Trouble("No good questions could be written from that part just now. Try again, or another part.")
        return synchronized(this) {
            if (mine != turn) return null
            synchronized(asked) { questions.forEach { asked.addLast(it.question) }; while (asked.size > 60) asked.removeFirst() }
            StudyRules.Quiz(part.title, questions) { q, verdict, day -> save(c, q, verdict, day) }.also { quiz = it }
        }
    }

    private fun save(c: Context, q: StudyRules.Question, verdict: String, day: String) {
        try { use(c, change = true) { it.mark(q.id, q.file, q.topic, q.place, verdict, day) } } catch (e: java.io.IOException) { return }   // the quiz goes on
        Hub.shareMemory()
    }

    /** "right", "partly" or "wrong", or "" when it takes a person to say. Asks Gemini when the answer isn't plain. Takes seconds. */
    fun judge(c: Context, q: StudyRules.Question, said: String): String {
        StudyRules.clear(q.answer, said)?.let { return if (it) "right" else "wrong" }
        val over = CountDownLatch(1); var v = ""
        Solo.background { try { v = StudyRules.verdict(StudyRules.json(TextTalk.quick(c, Gemini.plainBody(StudyRules.markPrompt(q, said))))?.optString("verdict").orEmpty()) } catch (e: Exception) { } finally { over.countDown() } }
        return if (over.await(MARK_WAIT, TimeUnit.SECONDS)) v else ""
    }

    fun stop(): StudyRules.Quiz? = synchronized(this) { turn++; quiz.also { quiz = null } }

    // ── the tool ─────────────────────────────────────────────────────────────

    private fun done(s: String) = PhoneActions.Result(true, s)
    private fun failed(s: String) = PhoneActions.Result(false, s)

    private const val ASK = "Ask ONLY the question, in your own voice, then stop and wait; give no hint. When they answer, call quiz action=answer with said (their words), and, judging it against the answer and the passage, " +
        "verdict (right, partly or wrong) and id."

    private fun next(q: StudyRules.Question, left: Int) = "QUESTION TO ASK (id ${q.id}): ${q.question}\nFOR MARKING ONLY, don't say it before they answer:\nAnswer: ${q.answer}\n" +
        "A full answer has: ${q.points.joinToString("; ")}\nFrom ${q.where}: ${q.passage}\nQuestions left with this one: $left"

    private fun over(z: StudyRules.Quiz): String {
        val again = z.again().joinToString("\n") { "${it.verdict}: ${it.question.topic} (${it.question.where})" }
        synchronized(this) { if (quiz === z && z.answered == 0) quiz = null }
        if (z.answered == 0) return "The quiz is over. Nothing was answered."
        Hub.publish(Protocol.Event.Card("QUIZ RESULT", "${z.title}\n${z.score()}" + if (again.isEmpty()) "" else "\n\nWORTH READING AGAIN\n$again", "panel"))
        return "The quiz is over: ${z.score()}. Say how it went in a sentence or two, with what is worth reading again; those topics come back in a few days.\n$again".trim()
    }

    fun run(context: Context, a: JSONObject): PhoneActions.Result {
        val c = context.applicationContext
        return when (a.optString("action")) {
            "start" -> start(c, a.optString("about").trim(), a.optInt("count", 5).let { if (it < 1) 5 else it })
            "answer" -> { Solo.readPrivate(); answer(c, a) }
            "skip" -> { Solo.readPrivate(); val z = quiz ?: return failed("No quiz is running"); done(z.skip()?.let { ASK + "\n" + next(it, z.left().size) } ?: over(z)) }
            "stop" -> stop()?.let { done(over(it)) } ?: done("Stopped. No quiz was running.")
            "screen" -> QuizActivity.start(c).let { if (it.ok) done(if (quiz?.current() != null) "The quiz is on the phone's screen now, so don't ask it aloud." else "The quiz page is open.") else it }
            "remove" -> takeOff(c, a.optString("about"))
            else -> { Solo.readPrivate(); overview(c) }
        }
    }

    private fun takeOff(c: Context, about: String): PhoneActions.Result {
        val f = StudyRules.find(about, sources(c).filter { !it.lecture })
        val s = sources(c).filter { !it.lecture && (it.title == f.title && it.passages.firstOrNull()?.text == f.passages.firstOrNull()?.text) }
        return if (s.size == 1 && remove(c, s[0].id)) done("${s[0].title} is off the phone. The file on the PC is still there.")
            else failed("That isn't clear. Chapters on the phone: " + sources(c).filter { !it.lecture }.joinToString("; ") { "${it.title} (${it.file})" }.ifEmpty { "none" })
    }

    private fun overview(c: Context): PhoneActions.Result {
        val s = sources(c)
        return done((lines(c) + if (s.isEmpty()) "Nothing to ask from is on this phone yet: record a lecture here, or ask on the PC to put a chapter on the phone."
            else "On this phone to be quizzed on: " + s.take(12).joinToString("; ") { it.title } + if (s.size > 12) " and ${s.size - 12} more" else "").joinToString("\n"))
    }

    private val WEAK = Regex("(?:(?:my|the) )?(?:weak|weakest)(?: (?:topics?|spots?|areas?|points?|ones))?|(?:topics )?due(?: again| topics)?|.*\\bi(?:'m|’m| am|'ve|’ve| have)? .*\\b(?:weak|bad at|struggl\\w*|wrong)\\b.*", RegexOption.IGNORE_CASE)
    private val REVISION = Regex("(?:my |the |today'?s |next )*revision(?: session)?(?: today)?", RegexOption.IGNORE_CASE)

    /** The topics that are due again, else the weakest. */
    fun weak(c: Context): StudyRules.Found = StudyRules.forTopics(use(c) { b -> b.due(LocalDate.now()).ifEmpty { b.weakest(8) } }, sources(c))

    private fun revision(c: Context): StudyRules.Found {
        val s = use(c) { it.next(OffsetDateTime.now()) } ?: return StudyRules.Found()
        val t = s.optJSONArray("topics") ?: JSONArray()
        return StudyRules.forTopics((0 until t.length()).map { JSONObject().put("topic", t.optString(it)) }, sources(c)).let { StudyRules.Found(s.optString("title"), it.passages) }
    }

    private fun start(c: Context, about: String, count: Int): PhoneActions.Result {
        val all = sources(c)
        val part = when {
            about.isEmpty() || WEAK.matches(about) -> weak(c)
            REVISION.matches(about) -> revision(c)
            else -> StudyRules.find(about, all)
        }
        if (part.choices.isNotEmpty()) return failed("Not started. Ask which one they mean, then call again with its name: " + part.choices.joinToString("; ") { "${it.title} (${it.file})" })
        if (part.passages.isEmpty()) return failed((if (about.isEmpty()) "Ask what to quiz them on. " else "Nothing about that is on this phone. ") + when {
            all.isEmpty() -> "There is nothing to ask from here yet: a lecture recorded on this phone, or a chapter put on the phone from the PC."
            else -> "On this phone: " + all.take(8).joinToString("; ") { it.title } + ". Other chapters: ask on the PC to put one on the phone."
        } + if (about.isEmpty()) "" else " You may offer a quiz from general knowledge, saying that it isn't from their notes.")
        val talking = aloud()                          // aloud, silence needs a word; a chat can wait
        val over = CountDownLatch(1); var text = ""; var good = true; var late = false
        val lock = Any()
        Solo.background {
            var z: StudyRules.Quiz? = null
            val said = try { z = begin(c, part, count); z?.current()?.let { "The quiz is on ${z.title}. Say so in a few words, then: $ASK\n" + next(it, z.questions.size) }.orEmpty()
            } catch (e: Trouble) { good = false; e.message.orEmpty() } catch (e: Exception) { good = false; "The questions couldn't be written." }
            val tell = synchronized(lock) { text = said; over.countDown(); late }
            if (tell && said.isNotEmpty()) deliver(z, said)
        }
        if (!over.await(if (talking) wait else 120_000L, TimeUnit.MILLISECONDS)) {
            val coming = synchronized(lock) { if (over.count > 0) { late = true; true } else false }
            if (coming) return done("The questions on ${part.title} are being written. Say so in a few words. The first one comes to you by itself; don't make one up.")
        }
        if (text.isEmpty()) return failed("Another quiz was asked for meanwhile.")
        Solo.readPrivate()
        return PhoneActions.Result(good, text)
    }

    /** The first question, after the conversation was told to wait for it. */
    private fun deliver(z: StudyRules.Quiz?, said: String) {
        if (onScreen || (z != null && quiz !== z)) return
        Solo.readPrivate()
        if (!SoloVoice.inTheDark && SoloVoice.tell("[SYSTEM] " + (if (z == null) "The quiz the user asked for could not be made: $said Tell them." else said))) return
        val q = z?.current()
        Solo.said("jarvis", if (q == null) said else "Your quiz on ${z.title} is ready. ${q.question}")
    }

    private fun answer(c: Context, a: JSONObject): PhoneActions.Result {
        val z = quiz ?: return failed("No quiz is running. Offer to start one.")
        val said = a.optString("said").trim(); val id = a.optString("id").trim()
        val q = (if (id.isEmpty()) z.meant(said) else z.find(id)) ?: return if (id.isEmpty()) done(over(z)) else failed("There is no such question in this quiz.")
        val told = StudyRules.verdict(a.optString("verdict"))
        // The model's own word counts for a question it can name: then it has the answer in front of it.
        val words = said.ifEmpty { z.said(q) }
        val v = when { StudyRules.blank(words) -> "wrong"; id.isNotEmpty() && told.isNotEmpty() -> told; else -> judge(c, q, words).ifEmpty { told } }
        if (v.isEmpty()) return failed("That answer couldn't be marked. Judge it yourself and call answer again with id and verdict.\n" + next(q, z.left().size))
        if (quiz !== z) return failed("The quiz was stopped.")
        z.mark(q, said, v, LocalDate.now().toString())
        val then = z.current()
        return done("Marked: $v. Say if it was right and, when it wasn't, what was missing and where it is, in one or two sentences.\nTheir answer was to: ${q.question}\n" +
            "The answer: ${q.answer}\nFrom ${q.where}\n\n" + if (then != null) "Then: $ASK\n" + next(then, z.left().size) else over(z))
    }

    /** For the instructions of a conversation that starts, or goes on, while a quiz is running. */
    fun note(): String {
        val q = quiz?.current()?.takeIf { !onScreen } ?: return ""
        return "\n[QUIZ] A quiz is running. You asked: “${q.question}” If what they say answers it, call quiz action=answer with said: their words, and never mark it from memory. " +
            "\"Skip\", \"stop the quiz\" and \"no, I was right\" (answer with the id and verdict you were given) go to quiz too.\n"
    }
}
