package app.jarvis.assistant

import android.Manifest
import android.app.Application
import android.location.LocationManager
import android.content.Intent
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

/** What a linked PC can do with places (plugins/_phone_places.py), and moving the old ones here. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class PlaceActionsTest {
    private val c: Application get() = RuntimeEnvironment.getApplication()
    private fun ask(action: String, vararg a: Pair<String, Any>) = PlaceActions.run(c, action, JSONObject().apply { a.forEach { put(it.first, it.second) } })
    private fun milk() = ask("place_remind", "when" to "leave work", "what" to "buy milk")

    @Before @After fun clean() {
        shadowOf(c).grantPermissions(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_BACKGROUND_LOCATION)
        TriggerEngine.all(c).forEach { TriggerEngine.remove(c, it.id) }
        PlaceStore.all(c).keys.forEach { PlaceStore.drop(c, it) }
        PhoneMemory.use(c, change = true) { b -> b.all().forEach { b.forget(it) } }
    }

    @Test fun askedTwiceIsOneReminder() {
        val first = milk(); val again = milk()
        assertTrue(first.text, first.ok)
        assertTrue(again.text, again.ok && again.text.startsWith("That reminder is set already"))
        assertEquals(first.data!!.getString("id"), again.data!!.getString("id"))
        assertEquals(1, TriggerEngine.reminders(c).size)
        // Every time, arriving, or other words are another reminder.
        ask("place_remind", "when" to "leave work", "what" to "buy milk", "each" to true)
        ask("place_remind", "when" to "arrive at work", "what" to "buy milk")
        ask("place_remind", "when" to "leave work", "what" to "buy bread")
        assertEquals(4, TriggerEngine.reminders(c).size)
        assertFalse(ask("place_unremind", "what" to "milk").ok)
        assertTrue(ask("place_unremind", "id" to first.data!!.getString("id")).ok)
        assertTrue(ask("place_unremind", "what" to "bread").ok)
        assertEquals(2, TriggerEngine.reminders(c).size)
    }

    @Test fun aPlaceFromThePcArmsWhatWasWaiting() {
        milk()
        assertFalse(TriggerEngine.reminders(c).single().placed)
        val r = ask("place_import", "places" to JSONArray().put(JSONObject().put("name", "work").put("lat", 1.3).put("lon", 103.8).put("at", 1000L))
            .put(JSONObject().put("name", "nowhere").put("lat", 200).put("lon", 0)))
        assertEquals("""["work"]""", r.data!!.getJSONArray("saved").toString())
        assertFalse(r.text.contains("103"))
        val rule = TriggerEngine.reminders(c).single()
        assertTrue(rule.placed)
        // Whether you are there is not known, so the first sign of being outside doesn't set it off.
        TriggerEngine.fire(c, Intent().putExtra("id", rule.id).putExtra(LocationManager.KEY_PROXIMITY_ENTERING, true))
        assertEquals(1, TriggerEngine.reminders(c).size)
        TriggerEngine.fire(c, Intent().putExtra("id", rule.id).putExtra(LocationManager.KEY_PROXIMITY_ENTERING, false))
        assertEquals(0, TriggerEngine.reminders(c).size)
    }

    @Test fun aNewerSpotIsKept() {
        PlaceStore.save(c, "gym", 1.0, 103.0)
        ask("place_import", "places" to JSONArray().put(JSONObject().put("name", "gym").put("lat", 2.0).put("lon", 104.0).put("at", 1000L)))
        assertEquals(1.0, PlaceStore.get(c, "gym")!!.lat, 0.0)
    }

    @Test fun oldPlacesLeaveTheMemory() {
        PhoneMemory.use(c, change = true) {
            it.remember("notes", "place_car", "car was left at https://maps.google.com/?q=1.29,103.85", "2026-12-01")
            it.remember("notes", "cafe", "Mina's cafe is at https://maps.google.com/?q=1.3,103.8", "2026-12-01")
        }
        assertEquals(listOf("car"), PlaceActions.old(PhoneMemory.use(c) { it.all() }).map { it.place.name })
        val r = PlaceActions.move(c)
        assertTrue(r.text, r.ok && !r.text.contains("103"))
        assertNotNull(PlaceStore.get(c, "car"))
        assertEquals(listOf("cafe"), PhoneMemory.use(c) { it.all() }.map { it.key })
        // The PC hears that it is to be forgotten, conversations included.
        val told = PhoneMemory.use(c) { b -> b.outbox.getJSONObject(b.outbox.length() - 1) }
        assertEquals("del", told.getString("op")); assertTrue(told.getBoolean("lines"))
        assertNull(PlaceStore.get(c, "cafe"))
    }

    @Test fun theOfferIsMadeOnceAndWaitsForAYes() {
        assertEquals("", PlaceActions.offer(c))
        PhoneMemory.use(c, change = true) { it.remember("notes", "place_car", "car was left at https://maps.google.com/?q=1.29,103.85", "2026-12-01") }
        val said = PlaceActions.offer(c)
        assertTrue(said, "car" in said && "103" !in said)
        val asked = Solo.approvals.waiting()!!
        assertFalse(asked.detail.contains("103"))
        assertNull(PlaceStore.get(c, "car"))
        assertTrue(Solo.approvals.take(asked.title)!!.run().ok)
        assertNotNull(PlaceStore.get(c, "car"))
        assertEquals("", PlaceActions.offer(c))
    }
}
