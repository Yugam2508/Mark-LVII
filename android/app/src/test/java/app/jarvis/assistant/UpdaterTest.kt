package app.jarvis.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class UpdaterTest {
    private val listing = """
    [
      {"tag_name":"android-63012","name":"Jarvis for Android · build 63012","body":"- New HUD","draft":false,"prerelease":false,
       "assets":[{"name":"jarvis-63012.apk","size":5242880,"browser_download_url":"https://example.invalid/jarvis-63012.apk"}]},
      {"tag_name":"v2.0","name":"PC release","draft":false,"prerelease":false,"assets":[]},
      {"tag_name":"android-63013","name":"draft","draft":true,"prerelease":false,
       "assets":[{"name":"jarvis-63013.apk","size":1,"browser_download_url":"https://example.invalid/x.apk"}]},
      {"tag_name":"android-63010","name":"no apk","draft":false,"prerelease":false,"assets":[{"name":"notes.txt"}]},
      {"tag_name":"android-63009","name":"old","draft":false,"prerelease":false,
       "assets":[{"name":"jarvis-63009.apk","size":10,"browser_download_url":"https://example.invalid/jarvis-63009.apk"}]}
    ]"""

    @Test fun keepsOnlyPublishedAndroidReleasesWithAnApk() {
        val r = UpdateParse.releases(listing)
        assertEquals(listOf(63012, 63009), r.map { it.code })
        assertEquals("https://example.invalid/jarvis-63012.apk", r[0].apkUrl)
        assertEquals(5242880L, r[0].size)
        assertEquals("- New HUD", r[0].notes)
    }

    @Test fun badJsonIsNoReleases() {
        assertTrue(UpdateParse.releases("not json").isEmpty())
        assertTrue(UpdateParse.releases("{\"message\":\"API rate limit exceeded\"}").isEmpty())
    }

    @Test fun checksWhenDueOrWhenAFoundBuildIsStillNotInstalled() {
        val six = 6 * 60 * 60 * 1000L; val now = 100 * six
        assertTrue(UpdateParse.due(now, 0L, six, 0, 87020))                 // never checked
        assertFalse(UpdateParse.due(now, now - 1000, six, 87020, 87020))    // just checked, up to date
        assertTrue(UpdateParse.due(now, now - six, six, 87020, 87020))      // six hours later
        assertTrue(UpdateParse.due(now, now - 1000, six, 87024, 87020))     // restarted with an update waiting
        assertTrue(UpdateParse.due(now, now + six, six, 87020, 87020))      // the clock was set back
    }
}
