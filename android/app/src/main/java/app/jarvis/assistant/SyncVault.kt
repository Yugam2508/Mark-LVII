package app.jarvis.assistant

import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener
import java.security.MessageDigest
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.IvParameterSpec
import javax.crypto.spec.PBEKeySpec
import javax.crypto.spec.SecretKeySpec

/**
 * Opens what the PCs put in the shared sync copy: the same envelope as core/vault.py (PBKDF2-SHA256, 390 000
 * rounds, then Fernet: AES-128-CBC with an HMAC-SHA256). Reading only. Plain JVM code, tested against a file
 * made by the Python side.
 */
object SyncVault {
    private const val KDF = "pbkdf2-sha256-390000"
    private const val ITERATIONS = 390_000

    class WrongPassphrase : Exception("The sync passphrase doesn't match the one on your PC")

    private var cached: Triple<String, String, ByteArray>? = null

    private fun derive(passphrase: String, salt: String): ByteArray {
        cached?.let { if (it.first == passphrase && it.second == salt) return it.third }
        val spec = PBEKeySpec(passphrase.toCharArray(), Base64.getDecoder().decode(salt), ITERATIONS, 256)
        return SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).encoded.also { cached = Triple(passphrase, salt, it) }
    }

    /** The text inside an envelope. Throws [WrongPassphrase]. */
    fun open(envelope: String, passphrase: String): String {
        val o = JSONObject(envelope)
        require(o.optString("kdf") == KDF) { "unknown envelope" }
        val key = derive(passphrase, o.getString("salt"))
        val token = Base64.getUrlDecoder().decode(o.getString("data"))
        if (token.size < 57 || token[0] != 0x80.toByte()) throw WrongPassphrase()
        val signed = token.copyOf(token.size - 32)
        val mac = Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(key, 0, 16, "HmacSHA256")) }.doFinal(signed)
        if (!MessageDigest.isEqual(mac, token.copyOfRange(token.size - 32, token.size))) throw WrongPassphrase()
        val c = Cipher.getInstance("AES/CBC/PKCS5Padding")
        c.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, 16, 16, "AES"), IvParameterSpec(token, 9, 16))
        return String(c.doFinal(token, 25, token.size - 57), Charsets.UTF_8)
    }

    /** What the phone uses out of the PC's settings and secrets. */
    class Found(var geminiKey: String = "", var voice: String = "", var name: String = "", var city: String = "", val ir: JSONObject = JSONObject(), val noticed: JSONObject = JSONObject(), val style: JSONObject = JSONObject())

    /** settings.json as written by an older Jarvis. Since Mark XCVII it is only a note that the settings are in secrets.enc. */
    fun flat(text: String?): JSONObject = try { text?.let { JSONObject(it) } } catch (e: org.json.JSONException) { null } ?: JSONObject()

    /**
     * Settings and secrets are flat: each key is a JSON path such as ["plugin_config","aircon","codes","on"].
     * IR codes come out as {"ac": {"on": code}, "tv": {"power": code}}.
     */
    fun pick(vararg flats: JSONObject): Found {
        val f = Found()
        for (flat in flats) for (k in flat.keys()) {
            val path = try { (JSONTokener(k).nextValue() as? JSONArray)?.let { a -> (0 until a.length()).map { a.optString(it) } } } catch (e: Exception) { null } ?: continue
            val v = flat.opt(k)
            when {
                path == listOf("gemini_api_key") -> f.geminiKey = (v as? String).orEmpty()
                path == listOf("voice_name") -> f.voice = (v as? String).orEmpty()
                path == listOf("user_name") && f.name.isEmpty() -> f.name = (v as? String).orEmpty()
                path == listOf("plugin_config", "manners", "address_as") -> (v as? String)?.takeIf { it.isNotBlank() }?.let { f.name = it }
                path == listOf("plugin_config", "manners", "verbosity") -> f.style.put("length", v)
                path == listOf("plugin_config", "voicectl", "fit") -> f.style.put("fit", v)
                path == listOf("plugin_config", "voicectl", "quiet_start") -> f.style.put("quiet_from", v)
                path == listOf("plugin_config", "voicectl", "quiet_end") -> f.style.put("quiet_to", v)
                path == listOf("plugin_config", "conversation", "home_city") -> (v as? String)?.takeIf { it.isNotBlank() }?.let { f.city = it }
                path == listOf("plugin_config", "daily_briefing", "city") && f.city.isEmpty() -> f.city = (v as? String).orEmpty()
                path.size == 3 && path.take(2) == listOf("plugin_config", "noticed_private") -> f.noticed.put(path[2], v)
                path.size == 4 && path.take(3) == listOf("plugin_config", "aircon", "codes") -> putCode(f.ir, "ac", path[3], v)
                path.size == 5 && path.take(3) == listOf("plugin_config", "ir_remote", "devices") -> putCode(f.ir, path[3], path[4], v)
            }
        }
        return f
    }

    /** The last lines a device left for the others (core/handoff.py). */
    class Turns(val device: String, val at: Double, val lines: List<String>)

    fun turns(text: String, passphrase: String): Turns? {
        val o = JSONObject(text)
        val a = o.optJSONArray("turns") ?: o.opt("sealed")?.let { JSONArray(open(it.toString(), passphrase)) } ?: return null
        return Turns(o.optString("device"), o.optDouble("at", 0.0), (0 until a.length()).map { a.optString(it) }.filter { it.isNotBlank() })
    }

    /** The newest of [all] that is under half an hour old and wasn't said on a phone, in words. [now] in seconds. */
    fun latest(all: List<Turns>, now: Long): String? = all.filter { it.device != "phone" && it.lines.isNotEmpty() && now - it.at < 30 * 60 }.maxByOrNull { it.at }
        ?.let { t -> "On ${t.device}, ${((now - t.at) / 60).toInt().coerceAtLeast(0)} minutes ago:\n" + t.lines.joinToString("\n") }

    private fun putCode(ir: JSONObject, device: String, button: String, v: Any?) {
        if (v !is String || v.isBlank()) return
        (ir.optJSONObject(device) ?: JSONObject().also { ir.put(device, it) }).put(button, v)
    }
}
