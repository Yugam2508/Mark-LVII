package app.jarvis.assistant

import android.content.Context
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

/** Typed conversation and web search with plain Gemini requests: no microphone or open socket needed. */
object TextTalk {
    class Failed(val why: Gemini.Trouble) : Exception(Gemini.say(why))

    private val http by lazy { okhttp3.OkHttpClient.Builder().connectTimeout(8, TimeUnit.SECONDS).readTimeout(40, TimeUnit.SECONDS).callTimeout(45, TimeUnit.SECONDS).build() }
    private const val MAX_ROUNDS = 8
    private val resting = HashMap<String, Long>()
    private var restingFor = ""                       // what one key may not use, another may

    /** Swapped by tests. */
    var urlFor: (String) -> String = Gemini::textUrl

    @Volatile private var seen = 0

    /** Answers the user's message number [n], using tools as needed. The answer is published, not returned. */
    fun answer(c: Context, n: Int): Unit = answer(c, n, retry = true)

    private fun answer(c: Context, n: Int, retry: Boolean) {
        if (n <= seen) return                          // two messages in a row: the first answer covered both
        val last = Solo.asked.get()
        val key = SecretStore(c).get(SecretStore.GEMINI)
        PhoneMemory.refreshIfStale(c)
        try {
            val lines = Solo.lines(24).map { it.first to it.second.take(1500) }
            val text = converse(key, Solo.instructions(c, spoken = false), Gemini.contents(lines), PhoneTools.declarations) { Noticed.run(c, it.name, it.args) }
            seen = last
            Solo.said("jarvis", text)
        } catch (e: Failed) {
            if (retry && e.why == Gemini.Trouble.KEY && PhoneMemory.newerKey(c)) return answer(c, n, retry = false)
            Solo.said("jarvis", e.message.orEmpty())
        } catch (e: Exception) {
            Solo.said("jarvis", Gemini.say(Gemini.Trouble.OTHER))       // an answer that makes no sense must not end the app
        }
    }

    /** A trigger's command, by itself: what was said before has nothing to do with it. Returns the answer. */
    fun once(c: Context, text: String): String = try {
        PhoneMemory.refreshIfStale(c)
        converse(SecretStore(c).get(SecretStore.GEMINI), Solo.instructions(c, spoken = false), Gemini.contents(listOf("user" to text)), PhoneTools.declarations) { PhoneTools.run(c, it.name, it.args) }
    } catch (e: Failed) { e.message.orEmpty() } catch (e: Exception) { Gemini.say(Gemini.Trouble.OTHER) }

    /** The loop: ask, run the tools it calls, hand back the results, until it answers in words. */
    fun converse(key: String, system: String, contents: JSONArray, tools: JSONArray, run: (Gemini.Live.Call) -> JSONObject): String {
        val did = ArrayList<String>()
        repeat(MAX_ROUNDS) { round ->
            val r = try { ask(key, Gemini.TEXT_MODELS, Gemini.textBody(system, contents, tools)) } catch (e: Failed) {
                // Gemini went away after something was done: say what, or it would be asked for (and done) twice.
                if (did.isEmpty()) throw e
                return did.distinct().joinToString("\n") + "\nThen I lost Gemini: " + e.message
            }
            if (r.calls.isEmpty()) return r.text.ifBlank { if (round > 0) "Done." else "I got no answer to that. Try saying it another way." }
            contents.put(r.content)
            val results = r.calls.map { it to run(it) }
            // Text somebody else wrote must not end up in the conversation as something Jarvis said.
            results.forEach { (call, o) -> did += if (call.name in Solo.Guard.READS) "I looked at ${call.name.replace('_', ' ')}, but couldn't tell you about it." else when (o.optString("status")) {
                "waiting" -> "Waiting for your OK: ${call.name.replace('_', ' ')}."
                "failed" -> "${call.name.replace('_', ' ').replaceFirstChar { it.uppercase() }} didn't work. ${o.optString("text")}".trim()
                else -> o.optString("text").take(600).ifBlank { "Done: ${call.name.replace('_', ' ')}." }
            } }
            contents.put(Gemini.answers(results))
        }
        return "That took too many steps, so I stopped."
    }

    fun search(c: Context, query: String): JSONObject = if (query.isBlank()) JSONObject().put("status", "failed").put("text", "What should I look for?")
        else once(c, Gemini.searchBody(query), "Nothing found")

    /** Answers [question] about a picture. */
    fun look(c: Context, question: String, jpeg: String): JSONObject = once(c, Gemini.lookBody(question, jpeg), "Nothing could be made out")

    private fun once(c: Context, body: String, empty: String): JSONObject = try {
        val r = ask(SecretStore(c).get(SecretStore.GEMINI), Gemini.SEARCH_MODELS, body)
        JSONObject().put("status", if (r.text.isBlank()) "failed" else "done").put("text", r.text.ifBlank { empty }).apply { if (r.sources.isNotEmpty()) put("sources", JSONArray(r.sources)) }
    } catch (e: Failed) {
        JSONObject().put("status", "failed").put("text", e.message)
    }

    /** One long piece of work: [body] to the first model that takes it, with minutes to answer. */
    fun work(c: Context, body: String): String = ask(SecretStore(c).get(SecretStore.GEMINI), Gemini.SEARCH_MODELS, body, patient).text

    /** One short piece of work for a quick model. */
    fun quick(c: Context, body: String): String = ask(SecretStore(c).get(SecretStore.GEMINI), Gemini.TEXT_MODELS, body).text

    private val patient by lazy { http.newBuilder().readTimeout(4, TimeUnit.MINUTES).writeTimeout(3, TimeUnit.MINUTES).callTimeout(6, TimeUnit.MINUTES).build() }

    /** Down the list of models until one answers; a model that is out of quota or missing rests a while. */
    private fun ask(key: String, models: List<String>, body: String, by: okhttp3.OkHttpClient = http): Gemini.Reply {
        var last = Gemini.Trouble.OTHER
        val now = System.currentTimeMillis()
        synchronized(resting) { if (restingFor != key) { resting.clear(); restingFor = key } }
        val awake = models.filter { (synchronized(resting) { resting[it] } ?: 0L) < now }.ifEmpty { models }
        for (m in awake) {
            val (code, text) = post(urlFor(m), key, body, by)
            if (code == 200) return Gemini.parseReply(text)
            last = Gemini.trouble(code, text)
            val rest = when (last) { Gemini.Trouble.QUOTA -> 5; Gemini.Trouble.BUSY -> 2; Gemini.Trouble.MODEL -> 360; Gemini.Trouble.OTHER -> 0; else -> throw Failed(last) }
            synchronized(resting) { resting[m] = now + rest * 60_000L }
        }
        throw Failed(last)
    }

    private fun post(url: String, key: String, body: String, by: okhttp3.OkHttpClient): Pair<Int, String> = try {
        by.newCall(Request.Builder().url(url).header(Gemini.KEY_HEADER, key).post(body.toRequestBody("application/json".toMediaType())).build())
            .execute().use { it.code to it.body?.string().orEmpty() }
    } catch (e: IOException) {
        0 to ""
    }

    /** Is this key good, and may it use the voice model? A line for the setup screen; null when all is well. */
    fun check(key: String): String? {
        val (code, text) = try {
            http.newCall(Request.Builder().url("${Gemini.HOST}/v1beta/models/${Gemini.LIVE_MODELS[0]}").header(Gemini.KEY_HEADER, key).build())
                .execute().use { it.code to it.body?.string().orEmpty() }
        } catch (e: IOException) { 0 to "" }
        if (code == 200) return null
        val t = Gemini.trouble(code, text)
        return when {
            code == 404 -> null                                            // an older voice model may still work: let it try
            t == Gemini.Trouble.MODEL -> "Google says this key may not use the Gemini API. Make a new one with Get a key."
            else -> Gemini.say(t)
        }
    }
}
