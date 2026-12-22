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

    /** Swapped by tests. */
    var urlFor: (String) -> String = Gemini::textUrl

    @Volatile private var seenAt = 0L

    /** Answers what the user said (at [saidAt]), using tools as needed. The answer is published, not returned. */
    fun answer(c: Context, saidAt: Long) {
        if (saidAt < seenAt) return                    // two messages in a row: the first answer covered both
        val began = System.currentTimeMillis()
        val key = SecretStore(c).get(SecretStore.GEMINI)
        PhoneMemory.refreshIfStale(c)
        try {
            val lines = Hub.recent(24).map { it.speaker to it.text.take(1500) }
            val text = converse(key, Solo.instructions(c, spoken = false), Gemini.contents(lines), PhoneTools.declarations) { PhoneTools.run(c, it.name, it.args) }
            seenAt = began
            Solo.said("jarvis", text)
        } catch (e: Failed) {
            Solo.said("jarvis", e.message.orEmpty())
        }
    }

    /** The loop: ask, run the tools it calls, hand back the results, until it answers in words. */
    fun converse(key: String, system: String, contents: JSONArray, tools: JSONArray, run: (Gemini.Live.Call) -> JSONObject): String {
        repeat(MAX_ROUNDS) { round ->
            val r = ask(key, Gemini.TEXT_MODELS, Gemini.textBody(system, contents, tools))
            if (r.calls.isEmpty()) return r.text.ifBlank { if (round > 0) "Done." else "I got no answer to that. Try saying it another way." }
            contents.put(r.content)
            contents.put(Gemini.answers(r.calls.map { it to run(it) }))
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

    /** Down the list of models until one answers; a model that is out of quota or missing rests a while. */
    private fun ask(key: String, models: List<String>, body: String): Gemini.Reply {
        var last = Gemini.Trouble.OTHER
        val now = System.currentTimeMillis()
        val awake = models.filter { (synchronized(resting) { resting[it] } ?: 0L) < now }.ifEmpty { models }
        for (m in awake) {
            val (code, text) = post(urlFor(m), key, body)
            if (code == 200) return Gemini.parseReply(text)
            last = Gemini.trouble(code, text)
            val rest = when (last) { Gemini.Trouble.QUOTA -> 5; Gemini.Trouble.BUSY -> 2; Gemini.Trouble.MODEL -> 360; Gemini.Trouble.OTHER -> 0; else -> throw Failed(last) }
            synchronized(resting) { resting[m] = now + rest * 60_000L }
        }
        throw Failed(last)
    }

    private fun post(url: String, key: String, body: String): Pair<Int, String> = try {
        http.newCall(Request.Builder().url(url).header(Gemini.KEY_HEADER, key).post(body.toRequestBody("application/json".toMediaType())).build())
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
