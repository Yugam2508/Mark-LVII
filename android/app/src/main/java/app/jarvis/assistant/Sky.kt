package app.jarvis.assistant

import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.time.LocalDate
import java.time.LocalDateTime

/** The weather, from Open-Meteo (free, no key, no account), in the same words as the PC (core/weather.py). */
object Sky {
    class Place(val name: String, val lat: Double, val lon: Double)

    private val WMO = mapOf(0 to "clear", 1 to "mostly clear", 2 to "partly cloudy", 3 to "overcast", 45 to "fog", 48 to "freezing fog", 51 to "light drizzle", 53 to "drizzle",
        55 to "heavy drizzle", 56 to "freezing drizzle", 57 to "freezing drizzle", 61 to "light rain", 63 to "rain", 65 to "heavy rain", 66 to "freezing rain", 67 to "freezing rain",
        71 to "light snow", 73 to "snow", 75 to "heavy snow", 77 to "snow grains", 80 to "light showers", 81 to "showers", 82 to "heavy showers", 85 to "snow showers",
        86 to "heavy snow showers", 95 to "thunderstorms", 96 to "thunderstorms with hail", 99 to "thunderstorms with hail")

    /** Swapped by tests. */
    var geo = "https://geocoding-api.open-meteo.com/v1/search"
    var api = "https://api.open-meteo.com/v1/forecast"

    private fun get(http: OkHttpClient, base: String, vararg q: Pair<String, String>): JSONObject {
        val url = base.toHttpUrl().newBuilder().apply { q.forEach { addQueryParameter(it.first, it.second) } }.build()
        return http.newCall(Request.Builder().url(url).build()).execute().use { r ->
            if (!r.isSuccessful) throw IOException("the weather service answered ${r.code}")
            JSONObject(r.body?.string().orEmpty())
        }
    }

    fun find(http: OkHttpClient, city: String): Place? = get(http, geo, "name" to city, "count" to "1", "language" to "en", "format" to "json")
        .optJSONArray("results")?.optJSONObject(0)?.let { Place(listOf(it.optString("name"), it.optString("country")).filter { s -> s.isNotBlank() }.joinToString(", "), it.getDouble("latitude"), it.getDouble("longitude")) }

    /** The position is rounded to about a kilometre before it leaves the phone. */
    fun forecast(http: OkHttpClient, p: Place): JSONObject = get(http, api, "latitude" to near(p.lat), "longitude" to near(p.lon), "timezone" to "auto", "forecast_days" to "7",
        "current" to "temperature_2m,apparent_temperature,weather_code,wind_speed_10m", "hourly" to "precipitation_probability",
        "daily" to "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max")

    private fun near(x: Double) = String.format(java.util.Locale.ROOT, "%.2f", x)
    private fun word(code: Int) = WMO[code] ?: "mixed"
    private fun JSONArray.round(i: Int) = Math.round(optDouble(i, 0.0))

    /** "rain likely from 15:00 until about 18:00" on [day] ([after] = from this hour on), or "". */
    fun rain(d: JSONObject, after: String, before: String): String {
        val h = d.optJSONObject("hourly") ?: return ""
        val t = h.optJSONArray("time") ?: return ""; val p = h.optJSONArray("precipitation_probability") ?: return ""
        val wet = (0 until t.length()).filter { t.getString(it) >= after && t.getString(it) < before && p.optInt(it) >= 50 }
        if (wet.isEmpty()) return ""
        fun at(i: Int, add: Long) = Days.clock(LocalDateTime.parse(t.getString(i)).plusHours(add).toLocalTime())
        return "rain likely from ${at(wet.first(), 0)} until about ${at(wet.last(), 1)} (up to ${wet.maxOf { p.optInt(it) }}%)"
    }

    /** One day in a line or two; null when the forecast doesn't reach that far. */
    fun say(d: JSONObject, day: LocalDate): String? {
        val x = d.getJSONObject("daily"); val times = x.getJSONArray("time"); val today = LocalDate.parse(times.getString(0))
        val i = (0 until times.length()).firstOrNull { times.getString(it) == day.toString() } ?: return null
        val out = StringBuilder()
        val now = d.optJSONObject("current")
        if (day == today && now != null) out.append("Now ${word(now.optInt("weather_code", -1))}, ${Math.round(now.optDouble("temperature_2m"))}°C, feels like ${Math.round(now.optDouble("apparent_temperature"))}°C. ")
        out.append("${Days.day(day, today).replaceFirstChar { it.uppercase() }}: ${word(x.getJSONArray("weather_code").optInt(i, -1))}, ${x.getJSONArray("temperature_2m_min").round(i)} to ${x.getJSONArray("temperature_2m_max").round(i)}°C")
        val from = if (day == today && now != null) now.optString("time").take(13) + ":00" else "${day}T06:00"
        val wet = rain(d, from, "${day.plusDays(1)}T00:00")
        val chance = x.getJSONArray("precipitation_probability_max").optInt(i)
        out.append(if (wet.isNotEmpty()) ", $wet." else if (chance >= 50) ", rain chance $chance%." else ", no rain expected.")
        return out.toString()
    }
}
