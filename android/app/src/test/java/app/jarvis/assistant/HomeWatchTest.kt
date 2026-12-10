package app.jarvis.assistant

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Test

class HomeWatchTest {
    @Test fun networkEventIsWhatThePcReads() {
        // core/phone_events.py reads type, event, wifi and ip.
        val j = JSONObject(HomeWatch.body(true, "192.168.1.23"))
        assertEquals("phone_event", j.getString("type"))
        assertEquals("network", j.getString("event"))
        assertEquals(true, j.getBoolean("wifi"))
        assertEquals("192.168.1.23", j.getString("ip"))
        val off = JSONObject(HomeWatch.body(false, ""))
        assertEquals(false, off.getBoolean("wifi"))
        assertEquals("", off.getString("ip"))
    }
}
