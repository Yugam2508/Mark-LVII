package app.jarvis.assistant

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.widget.Toast
import org.json.JSONObject

/**
 * "Share → Jarvis" from any app. Text and links go to your PC, where Jarvis puts them on the clipboard and opens
 * links in the browser; photos, documents and any other files land in its uploads folder ([FileDrop]). Nothing is
 * shown here but a short note. Opened from inside the app with [ACTION_PICK] it asks which files to send.
 * "Jarvis (big screen)" in the share menu, and [pickForScreen], put one picture up on the PC instead ([BigRemote]).
 */
class ShareActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!Prefs(this).paired) { bye("Open Jarvis and connect to your PC first"); return }
        if (intent?.action == ACTION_PICK) {
            val type = if (forScreen) "image/*" else "*/*"
            if (savedInstanceState == null) try {
                startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).setType(type).addCategory(Intent.CATEGORY_OPENABLE)
                    .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, !forScreen), 1)
            } catch (e: Exception) { bye("This phone has no file picker") }
            return
        }
        val files = shared(intent)
        if (files.isNotEmpty()) { send(files); return }
        val text = if (intent?.action == Intent.ACTION_SEND) listOfNotNull(intent.getStringExtra(Intent.EXTRA_SUBJECT), intent.getStringExtra(Intent.EXTRA_TEXT))
            .filter { it.isNotBlank() }.distinct().joinToString("\n") else ""
        if (text.isBlank()) { bye("There was nothing in that to send"); return }
        val sent = Hub.sendRaw(JSONObject().put("type", "share").put("text", text.take(20000)).toString(), queue = true)
        if (!sent) reach()
        bye(if (sent) "Sent to your PC" else "Sending when your PC is reachable")
    }

    private val forScreen: Boolean get() = intent?.getBooleanExtra(FOR_SCREEN, false) == true || intent?.component?.className.orEmpty().endsWith(".ShareToScreen")

    @Suppress("DEPRECATION")
    private fun shared(i: Intent?): List<Uri> = when (i?.action) {
        Intent.ACTION_SEND -> listOfNotNull(i.getParcelableExtra<Uri>(Intent.EXTRA_STREAM))
        Intent.ACTION_SEND_MULTIPLE -> i.getParcelableArrayListExtra<Uri>(Intent.EXTRA_STREAM).orEmpty().filterNotNull()
        else -> emptyList()
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        val clip = data?.clipData
        val uris = if (clip != null) (0 until clip.itemCount).mapNotNull { clip.getItemAt(it).uri } else listOfNotNull(data?.data)
        if (resultCode != RESULT_OK || uris.isEmpty()) finish() else send(uris)
    }

    /** Opens them here, while this screen may read them, and leaves the copying and sending to [FileDrop]. */
    private fun send(uris: List<Uri>) = Thread {
        if (forScreen) { val say = BigRemote.put(this, uris[0]); runOnUiThread { bye(say) }; return@Thread }
        val files = FileDrop.open(this, uris)
        FileDrop.send(this, files)
        runOnUiThread {
            if (files.isEmpty()) { bye("That couldn't be read"); return@runOnUiThread }
            val what = if (files.size == 1) files[0].name else "${files.size} files"
            val up = Hub.files
            if (!up) reach()
            bye(if (up) "Sending $what to your PC" else "$what will go when your PC is reachable")
        }
    }.start()

    private fun reach() { Hub.connect(this); try { LinkService.start(this) } catch (e: Exception) { } }

    private fun bye(say: String) { Toast.makeText(this, say, Toast.LENGTH_SHORT).show(); finish() }

    companion object {
        const val ACTION_PICK = "app.jarvis.assistant.PICK_FILES"
        private const val FOR_SCREEN = "for_screen"
        fun pickForScreen(c: android.content.Context) = c.startActivity(Intent(c, ShareActivity::class.java).setAction(ACTION_PICK).putExtra(FOR_SCREEN, true)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        fun pick(c: android.content.Context) = c.startActivity(Intent(c, ShareActivity::class.java).setAction(ACTION_PICK).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}
