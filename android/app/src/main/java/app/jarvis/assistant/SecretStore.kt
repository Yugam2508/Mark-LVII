package app.jarvis.assistant

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import java.util.concurrent.ConcurrentHashMap
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * The Gemini key and the sync passphrase, typed in once on this phone. They are encrypted with a key that
 * lives in the phone's hardware-backed Keystore and can't be read out of it, are never part of the code, the
 * build or a backup (allowBackup is off), and are never written to a log.
 */
class SecretStore(context: Context) {
    private val sp = context.applicationContext.getSharedPreferences("vault", Context.MODE_PRIVATE)

    fun has(name: String): Boolean = sp.contains(name)

    fun get(name: String): String {
        cache[name]?.let { return it }
        val stored = sp.getString(name, null) ?: return ""
        return try {
            val (iv, body) = stored.split(":").map { Base64.decode(it, Base64.NO_WRAP) }
            val c = Cipher.getInstance(CIPHER).apply { init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, iv)) }
            String(c.doFinal(body), Charsets.UTF_8).also { cache[name] = it }
        } catch (e: Exception) {
            ""                          // the Keystore lost its key (a restored phone): it must be typed again
        }
    }

    /** Saves [value]; empty removes it. False when the phone's Keystore refused. */
    fun set(name: String, value: String): Boolean {
        cache.remove(name)
        if (value.isEmpty()) { sp.edit().remove(name).apply(); return true }
        return try {
            val c = Cipher.getInstance(CIPHER).apply { init(Cipher.ENCRYPT_MODE, key()) }
            val body = c.doFinal(value.toByteArray(Charsets.UTF_8))
            sp.edit().putString(name, Base64.encodeToString(c.iv, Base64.NO_WRAP) + ":" + Base64.encodeToString(body, Base64.NO_WRAP)).commit()
            cache[name] = value
            true
        } catch (e: Exception) {
            false
        }
    }

    private fun key(): SecretKey = synchronized(cache) {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getKey(ALIAS, null) as? SecretKey) ?: KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256).build())
            generateKey()
        }
    }

    companion object {
        const val GEMINI = "gemini"
        const val SYNC = "sync"
        private const val ALIAS = "jarvis_secrets"
        private const val CIPHER = "AES/GCM/NoPadding"
        private val cache = ConcurrentHashMap<String, String>()
    }
}
