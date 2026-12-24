package app.jarvis.assistant

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LockRulesTest {
    @Test fun aLockedPhoneStillDoesHarmlessThings() {
        for (a in listOf("local:torch", "local:focus", "stop focus", "focus for 50 minutes", "local:music", "local:ac", "local:quiet", "set a timer for ten minutes", "remind me in 20 minutes to check the oven",
            "wake me at 7am", "AC off", "turn off the bedroom light", "volume 30", "mute", "next song", "what time is it", "what's 12 times 9"))
            assertTrue(a, LockRules.harmless(a))
    }

    @Test fun everythingElseWaitsForAnUnlock() {
        for (a in listOf("text mum I'm late", "call Sarah", "send it", "confirm", "Show me my day", "what did mum text me?", "read my last email", "local:digest",
            "local:deskmic", "let Mum through when I focus", "open whatsapp", "close chrome", "lock the pc", "take a screenshot", "turn off the screen",
            "where is my phone", "when's my flight", "what trips are coming up?", "add milk to my shopping list", "set a timer for ten minutes and text mum", "forget everything", "", "local:unknown"))
            assertFalse(a, LockRules.harmless(a))
    }

    @Test fun everyWidgetButtonIsOnOneSide() {
        val open = Deck.KEYS.filter { it.action.isNotEmpty() && LockRules.harmless(it.action) }.map { it.id }.toSet()
        assertTrue(open.toString(), open == setOf("focus", "ac", "torch", "quiet", "music"))
    }
}
