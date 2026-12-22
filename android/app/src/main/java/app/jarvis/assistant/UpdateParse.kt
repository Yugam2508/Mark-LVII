package app.jarvis.assistant

import org.json.JSONArray

/** One build the app can update to. */
data class Release(val code: Int, val tag: String, val title: String, val notes: String, val apkUrl: String, val size: Long)

/** Reads GitHub's releases listing (kept apart from [Updater] so it runs in plain JVM tests). */
object UpdateParse {
    /** The published Android releases: tag `android-<versionCode>` with an .apk asset; drafts and pre-releases skipped. */
    fun releases(json: String): List<Release> = try {
        val arr = JSONArray(json)
        (0 until arr.length()).mapNotNull { i ->
            val o = arr.getJSONObject(i)
            val tag = o.optString("tag_name")
            val code = tag.removePrefix("android-").toIntOrNull()
            val assets = o.optJSONArray("assets")
            val apk = assets?.let { a -> (0 until a.length()).map { a.getJSONObject(it) }.firstOrNull { it.optString("name").endsWith(".apk") } }
            if (o.optBoolean("draft") || o.optBoolean("prerelease") || !tag.startsWith("android-") || code == null || apk == null) null
            else Release(code, tag, o.optString("name").ifBlank { tag }, o.optString("body").trim(),
                apk.optString("browser_download_url"), apk.optLong("size"))
        }
    } catch (e: Exception) { emptyList() }

    /** Whether to ask GitHub now: every [everyMs], or at once if the last look found a build that still isn't installed. */
    fun due(now: Long, last: Long, everyMs: Long, latestSeen: Int, installed: Int): Boolean =
        latestSeen > installed || now - last >= everyMs || last > now
}
