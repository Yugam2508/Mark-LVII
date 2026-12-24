package app.jarvis.assistant

import android.content.Context
import java.text.Normalizer
import java.util.zip.CRC32

/**
 * Names and words the user taught Jarvis: how they are said and what they were taken for. The phone's half of the PC's
 * core/names.py: the same line under the same key in memory, so what is taught on one device is known on the others.
 * Both sides are checked against core/names_cases.json. All but [taught] and [learn] is free of Android types.
 */
object Names {
    class Taught(val word: String, val say: String = "", val heard: List<String> = emptyList())

    const val PREFIX = "word_"
    private const val MAX_HEARD = 5
    private val NEVER = ("a an and i me my you your he him his she her they them we us our it its the this that yes yeah yep no nope ok " +
        "okay stop wait cancel confirm sure please everyone everybody someone jarvis back home hey").split(" ").toSet()
    private const val LEAD = "call|ring|phone|text|message|tell|ask|email|mail|whatsapp|invite|meet|visit|with|from|(?:directions|navigate|reply|message|write) to"
    private val QUOTED = Regex("\"([^\"]*)\"")

    private fun clean(s: String, limit: Int = 40) = s.replace(Regex("[\":;\\[\\]{}<>\\n\\r]"), " ").trim().replace(Regex("\\s+"), " ").trim(' ', '.', ',', '!', '?').take(limit).trim()

    fun key(word: String): String {
        val plain = Normalizer.normalize(word.lowercase(), Normalizer.Form.NFKD).replace(Regex("\\p{M}+"), "")
        val slug = plain.replace(Regex("[^a-z0-9]+"), "_").trim('_').take(50)
        return PREFIX + slug.ifEmpty { "%08x".format(CRC32().apply { update(Normalizer.normalize(word.lowercase(), Normalizer.Form.NFC).toByteArray()) }.value) }
    }

    fun isWord(category: String, key: String) = category == "notes" && key.startsWith(PREFIX)

    fun write(t: Taught): String = t.word + ": " + listOfNotNull(t.say.takeIf { it.isNotEmpty() }?.let { "say \"$it\"" },
        t.heard.takeIf { it.isNotEmpty() }?.let { l -> "heard as " + l.joinToString(", ") { "\"$it\"" } }).joinToString("; ").ifEmpty { "spelled like this" }

    fun read(line: String): Taught? {
        if (": " !in line) return null
        val word = clean(line.substringBefore(": ")).ifEmpty { return null }
        val rest = line.substringAfter(": ")
        return Taught(word, QUOTED.find(rest.substringBefore("heard as "))?.let { clean(it.groupValues[1], 60) }.orEmpty(),
            QUOTED.findAll(rest.substringAfter("heard as ", "")).map { clean(it.groupValues[1]) }.filter { it.isNotEmpty() }.take(MAX_HEARD).toList())
    }

    /** The newest first. */
    fun of(b: MemoryBook): List<Taught> = b.all().filter { isWord(it.category, it.key) }.sortedWith(compareByDescending<MemoryBook.Entry> { it.updated }.thenByDescending { it.at }).mapNotNull { read(it.value) }

    /** What [word] is once this is known too; null when it isn't a name or word to learn. */
    fun merged(known: List<Taught>, word: String, say: String, heard: List<String>): Taught? {
        val w = clean(word)
        if (w.isEmpty() || w.lowercase() in NEVER) return null
        val old = known.firstOrNull { it.word.equals(w, true) }
        val fresh = heard.map { clean(it) }.filter { it.length > 1 && it.lowercase() !in NEVER && !it.equals(w, true) }
        return Taught(if (old != null && w == w.lowercase()) old.word else w, clean(say, 60).ifEmpty { old?.say.orEmpty() },
            (fresh + old?.heard.orEmpty()).distinctBy { it.lowercase() }.take(MAX_HEARD))
    }

    /** What was heard with the taught names in it, only where a name stands: "call shovel", but not "buy a shovel". */
    fun fix(text: String, taught: List<Taught>): String {
        val forms = HashMap<String, String>()
        taught.asReversed().forEach { t -> (t.heard + t.word).forEach { if (it.lowercase() !in NEVER) forms[it.lowercase()] = t.word } }
        if (text.isEmpty() || forms.isEmpty()) return text
        val alt = forms.keys.sortedByDescending { it.length }.joinToString("|") { Regex.escape(it) }
        return Regex("(?<![\\p{L}\\p{M}\\p{N}_'-])(?:$alt)(?![\\p{L}\\p{M}\\p{N}_-])", RegexOption.IGNORE_CASE).replace(text) { m ->
            val before = text.substring(0, m.range.first)
            val named = m.value[0].isUpperCase() && Regex("[^\\s.!?…][\\s\"'(]*$").containsMatchIn(before)
            val led = Regex("(?:^|\\W)(?:$LEAD)\\s+$", RegexOption.IGNORE_CASE).containsMatchIn(before)
            if (named || led) forms[m.value.lowercase()] ?: m.value else m.value
        }
    }

    /** [text] respelled for the phone's built-in voice, which reads English. */
    fun spoken(text: String, taught: List<Taught>): String {
        val say = hashMapOf("Yugam" to "Yoo-gum")                            // as on the PC (providers/speech_text.py)
        taught.forEach { if (it.say.isNotEmpty()) say[it.word] = it.say }
        val alt = say.keys.sortedByDescending { it.length }.joinToString("|") { Regex.escape(it) }
        return Regex("(?<![\\p{L}\\p{M}\\p{N}_-])(?:$alt)(?![\\p{L}\\p{M}\\p{N}_-])").replace(text) { say[it.value] ?: it.value }
    }

    /** For the instructions of a conversation. */
    fun block(taught: List<Taught>): String = "[NAMES AND WORDS] When the user says how a name or word is pronounced, or corrects one you said or heard wrongly " +
        "(\"it's pronounced...\", \"no, I said...\"), save it at once with learn_word, then say the name once, correctly. If you can't tell the spelling, ask them to spell it.\n" +
        (if (taught.isEmpty()) "" else "The user taught you these. Say them this way, write them as spelled here, and never read the respelling out:\n" +
            taught.take(60).joinToString("") { t -> "- " + t.word + (if (t.say.isEmpty()) "" else ": say \"${t.say}\"") + (if (t.heard.isEmpty()) "" else " (may reach you as ${t.heard.joinToString(", ")})") + "\n" })

    // ── on the phone ─────────────────────────────────────────────────────────

    fun taught(c: Context): List<Taught> = PhoneMemory.use(c) { of(it) }

    /** The names a recogniser should listen for. */
    fun vocabulary(c: Context): List<String> = (listOf("Jarvis", PhoneMemory.userName(c)) + taught(c).map { it.word }).filter { it.isNotBlank() }.distinct().take(100)

    fun learn(c: Context, word: String, say: String, heard: String): Taught? {
        val t = merged(taught(c), word, say, listOf(heard).filter { it.isNotBlank() }) ?: return null
        PhoneMemory.remember(c, "notes", key(t.word), write(t))
        return t
    }
}
