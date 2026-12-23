package app.jarvis.assistant

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class SyncVaultTest {
    /** Made by core/vault.py seal() with made-up values. */
    private val sealed = """{"v": 1, "kdf": "pbkdf2-sha256-390000", "salt": "MDEyMzQ1Njc4OWFiY2RlZg==", "data": "gAAAAABrKhj4ZHR4ofLmi81Es0Xsy3-LYufiF5WDe_Ce0WhBt9vmdfATbyNe_DQiJjX4A3qX0AW6x-B9BwLiv5VNfYvDd3zkbk-m2GJcYYdGTlMQrP_1-dPs3deobD3b4GNMiBA3mZyjiZ3EuqvPDUmrhWV32g7zWnqJNPCkgdpysylUjIbnPxTLsH4QKTLqL10JrLnyrwqxsx5TKxCI4PKzCP2Q2jgOyFn4C4l3gcInNP9K01OZylIJj_ZW6qCUpOjWjf-U5dl9Fz96_IlCnTBbl1izwCuW_eum-rc7oVTtYvUY_hU08BPamFtEeeP7ZhDLN3EtGenu"}"""

    @Test fun opensWhatThePcSealed() {
        val o = JSONObject(SyncVault.open(sealed, "correct horse battery"))
        assertEquals("é ✓", o.getString("note"))
        val f = SyncVault.pick(JSONObject("""{"[\"user_name\"]":"A","[\"plugin_config\",\"manners\",\"address_as\"]":"Sam"}"""), o)
        assertEquals("test-key-not-real-0123456789abcdefghij", f.geminiKey)
        assertEquals("Orus", f.voice)
        assertEquals("Sam", f.name)
        assertEquals("0000 006D", f.ir.getJSONObject("ac").getString("on"))
    }

    @Test fun refusesTheWrongPassphrase() {
        assertThrows(SyncVault.WrongPassphrase::class.java) { SyncVault.open(sealed, "wrong horse battery") }
    }

    @Test fun settingsMayBeOnlyANote() {
        assertEquals(0, SyncVault.flat("[\"Settings are encrypted in secrets.enc.\"]").length())
        assertEquals(0, SyncVault.flat(null).length())
        assertEquals("Puck", SyncVault.pick(SyncVault.flat("""{"[\"voice_name\"]":"Puck"}""")).voice)
        assertEquals("offered", SyncVault.pick(JSONObject("""{"[\"plugin_config\",\"noticed_private\",\"0123456789ab@1140\"]":"offered"}""")).noticed.getString("0123456789ab@1140"))
    }
}
