package app.jarvis.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PickUpTest {
    @Test fun addressBars() {
        assertEquals("https://example.com/a?b=c", PageRules.address("example.com/a?b=c"))
        assertEquals("http://nas.local:8080", PageRules.address(" http://nas.local:8080 "))
        for (no in listOf("", "best pasta recipe", "Search or type URL", "chrome://settings", "javascript:alert(1)", "localhost", "3.14")) assertNull(no, PageRules.address(no))
        assertEquals("example.com", PageRules.site("https://example.com/a b|c?q={x}".replace(" ", "%20").replace("|", "%7C")))
        for (no in listOf("intent://x#Intent;end", "file:///sdcard/a", "tel:123", "")) assertNull(no, PageRules.site(no))
        assertEquals(listOf("url_bar"), PageRules.bars("com.android.chrome")); assertTrue(PageRules.bars("com.whatsapp").isEmpty())
    }

    private fun hit(t: String) = CommandRules.onPhone(t)?.let { Triple(it.tool, it.args.optString("way"), it.args.optString("what")) }

    @Test fun askedOnThePhone() {
        assertEquals(Triple("pick_up", "from_pc", "any"), hit("Hey Jarvis, open what I had on my PC"))
        assertEquals(Triple("pick_up", "from_pc", "any"), hit("show me what I was reading on my laptop"))
        assertEquals(Triple("pick_up", "from_pc", "document"), hit("Open the document I had open on my computer"))
        assertEquals(Triple("pick_up", "from_pc", "page"), hit("open the page on my PC here"))
        assertEquals(Triple("pick_up", "from_pc", "copied"), hit("get what I copied on my PC"))
        assertEquals(Triple("pick_up", "to_pc", "page"), hit("Open this page on my PC."))
        assertEquals(Triple("pick_up", "to_pc", "copied"), hit("send what I copied to my computer please"))
        assertEquals(Triple("pick_up", "to_pc", "photo"), hit("open the photo I just took on my PC"))
        for (no in listOf("open Chrome on my PC", "send this to my PC", "what did I copy on my PC yesterday", "open what I had on my PC yesterday")) assertNull(no, hit(no))
    }

    @Test fun nothingPersonalOnALockedPhone() = assertTrue(!LockRules.harmlessTool("pick_up", org.json.JSONObject()))
}
