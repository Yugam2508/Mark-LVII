package app.jarvis.assistant

import android.content.Context
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.LocalDate

/**
 * Jarvis's memory on the phone (app-private storage), kept in step with the PC two ways:
 *  - over the link, whenever the PC is reachable: the phone sends what it learned and the last lines said to it,
 *    the PC answers with its memory (core/phone_events.py);
 *  - without the PC, by reading the encrypted sync copy on GitHub, if you give the phone the sync passphrase.
 *    That copy also holds the Gemini key, so the passphrase alone can set the phone up. The phone only reads it.
 */
object PhoneMemory {
    private var book: MemoryBook? = null
    private val lock = Any()
    /** Goes up with every change, from here or from a PC: an open memory page looks at it. */
    @Volatile var version = 0
        private set
    @Volatile var syncNote = ""
        private set

    private fun file(c: Context) = File(c.filesDir, "memory.json")

    private fun load(c: Context): MemoryBook = book ?: (try { MemoryBook.fromJson(file(c).readText()) } catch (e: Exception) { MemoryBook() }).also { book = it }

    private fun save(c: Context, b: MemoryBook) {
        val tmp = File(c.filesDir, "memory.json.tmp")
        tmp.writeText(b.toJson())
        if (!tmp.renameTo(file(c))) throw java.io.IOException("couldn't save the memory file")
        version++
    }

    fun <T> use(c: Context, change: Boolean = false, body: (MemoryBook) -> T): T = synchronized(lock) {
        val b = load(c)
        body(b).also { if (change) save(c, b) }
    }

    fun userName(c: Context): String = Prefs(c).userName.ifBlank { use(c) { it.userName } }

    // ── over the link ────────────────────────────────────────────────────────

    /** For the PC, each time the link comes up and when something new is learned while it is up. */
    fun message(c: Context): String = use(c) { b ->
        val turns = JSONArray()
        val fresh = Solo.unsentTurns()
        val now = System.currentTimeMillis()
        fresh.forEach { turns.put(JSONObject().put("who", it.who).put("text", it.toShare().take(500)).put("ago", (now - it.at).coerceAtLeast(0) / 1000)) }
        JSONObject().put("type", "phone_memory").put("changes", b.outbox).put("last", b.nextId - 1).put("turns", turns).put("ran", Routines.report(c)).put("noticed", Noticed.settled(c)).put("notes", PhoneNotes.forPc(c))
            .also { o -> PhoneLists.use(c) { l -> o.put("list_changes", l.outbox).put("list_last", l.nextId - 1) } }
            .also { o -> People.use(c) { p -> o.put("people_changes", p.outbox).put("people_last", p.nextId - 1) } }
            .also { o -> o.put("study", Study.message(c)) }.toString()
    }

    /** The PC's answer: its memory now, and how far it has heard ours. */
    fun onPc(c: Context, o: JSONObject) {
        val memory = o.optJSONObject("memory") ?: return
        use(c, change = true) { it.acknowledged(o.optInt("ack", 0)); it.replace(memory) }
        Solo.turnsSent(o.optInt("turns", 0))
        val p = Prefs(c)
        o.optString("voice").takeIf { it in Gemini.VOICES }?.let { p.voice = it }
        o.optJSONObject("ir")?.let { mergeIr(p, it) }
        // A PC from before Mark CVII says nothing about lists: the changes wait here until one does.
        o.optJSONObject("lists")?.let { l -> PhoneLists.use(c, change = true) { it.acknowledged(o.optInt("list_ack", 0)); it.replace(l) } }
        // The same for people: a PC that isn't updated yet, or a hub that only does the home, doesn't mention them.
        o.optJSONObject("people")?.let { l -> People.use(c, change = true) { it.acknowledged(o.optInt("people_ack", 0)); it.replace(l) } }
        Study.onPc(c, o)
        Routines.onPc(c, o.optJSONObject("timed"))
        PhoneNotes.onPc(c, o)
        Noticed.share(c, o.optJSONObject("noticed"))
        o.optJSONArray("reminders")?.let { Reminders.fromPc(c, it, o.optString("pc")) }
        o.optJSONArray("trips")?.let { Trips.fromPc(c, it) }
        o.optString("city").takeIf { it.isNotBlank() }?.let { p.homeCity = it }
        p.memorySyncedAt = System.currentTimeMillis()
        p.pcHeardAt = p.memorySyncedAt
        syncNote = "from the PC"
    }

    private fun mergeIr(p: Prefs, fresh: JSONObject) {
        val ir = p.irCodes
        fresh.keys().forEach { d -> val dst = ir.optJSONObject(d) ?: JSONObject().also { ir.put(d, it) }
            fresh.optJSONObject(d)?.let { src -> src.keys().forEach { b -> dst.put(b, src.optString(b)) } } }
        p.irCodes = ir
    }

    // ── from the encrypted sync copy ─────────────────────────────────────────

    class Pulled(val ok: Boolean, val said: String)

    private fun raw(name: String): String? {
        val url = "https://raw.githubusercontent.com/${BuildConfig.UPDATE_REPO}/jarvis-data/$name"
        Hub.client.newCall(Request.Builder().url(url).header("Cache-Control", "no-cache").build()).execute().use { r ->
            if (r.code == 404) return null
            if (!r.isSuccessful) throw java.io.IOException("GitHub answered ${r.code}")
            return r.body?.string()
        }
    }

    private fun api(path: String): String? = Hub.client.newCall(Request.Builder().url("https://api.github.com/repos/${BuildConfig.UPDATE_REPO}/$path").build())
        .execute().use { if (it.isSuccessful) it.body?.string() else null }

    /** When [name] last changed in the sync copy (epoch ms), or null when GitHub won't say. */
    private fun changedAt(name: String): Long? = try {
        api("commits?sha=jarvis-data&path=$name&per_page=1")?.let { java.time.Instant.parse(JSONArray(it).getJSONObject(0).getJSONObject("commit").getJSONObject("committer").getString("date")).toEpochMilli() }
    } catch (e: Exception) { null }

    /** What was said on another device in the last half hour, for "where were we?" while the PC is off. */
    fun pcConversation(c: Context): PhoneActions.Result {
        val pass = SecretStore(c).get(SecretStore.SYNC)
        if (pass.isEmpty()) return PhoneActions.Result(false, "The phone can only read that with the sync passphrase: PROTOCOLS, Phone brain.")
        return try {
            val names = JSONArray(api("contents/?ref=jarvis-data") ?: throw java.io.IOException("GitHub"))
                .let { a -> (0 until a.length()).map { a.getJSONObject(it).optString("name") } }.filter { it.startsWith("handoff_") && it.endsWith(".json") }
            val found = names.mapNotNull { n -> try { raw(n)?.let { SyncVault.turns(it, pass) } } catch (e: org.json.JSONException) { null } }
            SyncVault.latest(found, System.currentTimeMillis() / 1000)?.let { PhoneActions.Result(true, it) }
                ?: PhoneActions.Result(false, "No conversation from the PC in the last half hour.")
        } catch (e: SyncVault.WrongPassphrase) { PhoneActions.Result(false, "The sync passphrase doesn't open it.")
        } catch (e: java.io.IOException) { PhoneActions.Result(false, "Couldn't reach GitHub for the sync copy.") }
    }

    /**
     * Reads the sync copy with [passphrase] and says what came of it. With [useKey], a Gemini key found in it goes into
     * this phone's secure storage. Call off the main thread.
     */
    fun pull(c: Context, passphrase: String, useKey: Boolean): Pulled {
        val got = ArrayList<String>()
        try {
            val secrets = raw("secrets.enc")?.let { JSONObject(SyncVault.open(it, passphrase)) }
                ?: return Pulled(false, "No encrypted keys in the sync copy yet. Your PC has to sync with a passphrase first.")
            val settings = SyncVault.flat(raw("settings.json"))
            val f = SyncVault.pick(settings, secrets)
            val p = Prefs(c)
            if (useKey && Gemini.looksLikeKey(f.geminiKey) && SecretStore(c).set(SecretStore.GEMINI, f.geminiKey.trim())) got += "Gemini key"
            if (f.voice in Gemini.VOICES) p.voice = f.voice
            if (f.name.isNotBlank() && p.userName.isBlank()) p.userName = f.name.trim()
            if (f.ir.length() > 0) { mergeIr(p, f.ir); got += "IR codes" }
            if (f.city.isNotBlank()) p.homeCity = f.city.trim()
            Noticed.share(c, f.noticed)
            // A copy from before the last talk with the PC has nothing the phone doesn't know already.
            val old = p.pcHeardAt > 0 && (changedAt("long_term.enc") ?: Long.MAX_VALUE) < p.pcHeardAt
            if (old) p.memorySyncedAt = System.currentTimeMillis()
            val mem = if (old) null else raw("long_term.enc")?.let { SyncVault.open(it, passphrase) } ?: if (old) null else raw("long_term.json")
            val facts = try { mem?.let { JSONObject(it) } } catch (e: org.json.JSONException) { null }   // a stub, not memory
            if (facts != null) { use(c, change = true) { it.replaceFromCopy(facts) }; People.use(c, change = true) { it.replaceFromCopy(facts) }; got += "memory"; p.memorySyncedAt = System.currentTimeMillis() }
        } catch (e: SyncVault.WrongPassphrase) {
            return Pulled(false, "That passphrase doesn't open the sync copy.")
        } catch (e: java.io.IOException) {
            return Pulled(false, "Couldn't reach GitHub for the sync copy.")
        } catch (e: Exception) {
            return Pulled(false, "The sync copy couldn't be read right now.")
        }
        syncNote = "from the sync copy"
        return Pulled(true, if (got.isEmpty()) "Nothing new in the sync copy." else "Got: ${got.joinToString(", ")}.")
    }

    /**
     * Gemini refused the key: perhaps it was replaced on the PC. True when the sync copy had a different one, which is
     * now this phone's. Call off the main thread.
     */
    fun newerKey(c: Context): Boolean {
        val store = SecretStore(c)
        val pass = store.get(SecretStore.SYNC); val refused = store.get(SecretStore.GEMINI)
        synchronized(lock) {
            if (pass.isEmpty() || refused == keyTried) return false
            keyTried = refused
        }
        pull(c, pass, useKey = true)
        return store.get(SecretStore.GEMINI).let { it.isNotEmpty() && it != refused }
    }
    private var keyTried = ""                                // looked up once for each key that was refused

    /** A quiet refresh before a conversation when the PC hasn't been around for an hour. */
    fun refreshIfStale(c: Context) {
        if (Hub.connected || System.currentTimeMillis() - Prefs(c).memorySyncedAt < 60 * 60 * 1000L) return
        val pass = SecretStore(c).get(SecretStore.SYNC)
        if (pass.isEmpty() || System.currentTimeMillis() - triedAt < 10 * 60 * 1000L) return
        triedAt = System.currentTimeMillis()
        Solo.background { pull(c, pass, useKey = false) }
    }
    @Volatile private var triedAt = 0L

    fun remember(c: Context, category: String, key: String, value: String): String =
        use(c, change = true) { it.remember(category, key, value, LocalDate.now().toString()) }.also { Hub.shareMemory() }

    fun forget(c: Context, what: String): List<String> = use(c, change = true) { it.forget(what) }.also { if (it.isNotEmpty()) Hub.shareMemory() }
}
