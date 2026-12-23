package app.jarvis.assistant

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.view.Menu
import android.view.MenuItem
import android.view.View

/**
 * The app's own screen: the MK HUD with four tabs (CORE, COMMS, SYSTEMS, PROTOCOLS). Also answers the
 * system's ASSIST intent, so it opens from long-press power even before it is chosen as the assistant.
 */
class MainActivity : Activity() {
    private var shell: HudShell? = null
    private var triedAuto = false
    private var tab = TAB_CORE
    private var setup: SetupPanel? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Hud.load(this)
        TravelNote.attach(this)
        window.statusBarColor = Hud.BG
        window.navigationBarColor = Hud.BG
        // Everything Jarvis may be asked to do on this phone, asked for once up front. The location waits until something needs it ([PlaceAccess]).
        val wanted = mutableListOf(Manifest.permission.RECORD_AUDIO, Manifest.permission.READ_CONTACTS,
            Manifest.permission.CALL_PHONE, Manifest.permission.SEND_SMS,
            Manifest.permission.READ_CALL_LOG, Manifest.permission.READ_SMS)
        if (android.os.Build.VERSION.SDK_INT >= 33) wanted += Manifest.permission.POST_NOTIFICATIONS
        val missing = wanted.filter { checkSelfPermission(it) != android.content.pm.PackageManager.PERMISSION_GRANTED }
        if (missing.isNotEmpty()) requestPermissions(missing.toTypedArray(), 1)
        PhoneActions.stopRinging()
        tab = intent?.getIntExtra(EXTRA_TAB, TAB_CORE) ?: TAB_CORE
        show()
        Shortcuts.publish(this)
        if (savedInstanceState == null) runShortcut(intent)
    }

    /** A launcher shortcut (Focus 60, My day, digest) asked for something: do it, and stay on CORE to see the answer. */
    private fun runShortcut(i: Intent?) {
        val action = i?.getStringExtra(Shortcuts.EXTRA_RUN) ?: return
        i.removeExtra(Shortcuts.EXTRA_RUN)
        // This screen can be opened by any app on the phone, so only the app's own shortcuts are run from here.
        if (!Prefs(this).usable || action !in Shortcuts.ACTIONS) return
        android.widget.Toast.makeText(this, Quick.run(this, action, "shortcut"), android.widget.Toast.LENGTH_SHORT).show()
    }

    override fun onResume() {
        super.onResume()
        visible = true
        Updater.check(this)                       // here, not in onCreate: the app often stays open for days
        setup?.refresh()                          // back from a settings page: show what changed
    }

    override fun onPause() {
        visible = false
        super.onPause()
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (Prefs(this).usable && tab != TAB_CORE) { tab = TAB_CORE; show() } else @Suppress("DEPRECATION") super.onBackPressed()
    }

    /** Builds the frame once and swaps what's inside it. */
    private fun show() {
        setup = null
        val paired = Prefs(this).usable
        val s = HudShell(this, withNav = paired) { i -> if (i != tab) { tab = i; show() } }
        shell = s
        setContentView(s)
        val view: View = if (!paired) {
            s.setScreen("LINK // HANDSHAKE", "Link a PC, or run on this phone", 0)
            PairPanel(this, autoConnect = Prefs(this).canAutoConnect && !triedAuto) { show() }.also { triedAuto = true }
        } else {
            LinkService.start(this)
            when (tab) {
                TAB_COMMS -> { s.setScreen("COMMS // CHANNEL", "${Telemetry.feed.size} transmissions", 2); CommsPanel(this, s) }
                TAB_SYSTEMS -> { s.setScreen("SYSTEMS // NODES", "Polling telemetry", 3); SystemsPanel(this, s) }
                TAB_PROTOCOLS -> { s.setScreen("PROTOCOLS", "Running diagnostics", 4); SetupPanel(this, s, onLook = { show() }) { show() }.also { setup = it } }
                else -> {
                    s.setScreen("CORE // ${if (Hub.connected || Solo.active(this)) "ONLINE" else "STANDBY"}", "Voice channel", 1)
                    ConversationPanel(this, listenOnShow = intent?.action == Intent.ACTION_ASSIST, onUnpaired = { show() },
                        onOpenComms = { tab = TAB_COMMS; show() }, shell = s)
                }
            }
        }
        s.content.addView(view, android.widget.FrameLayout.LayoutParams(-1, -1))
    }

    /** The "Permissions & setup" screen, kept for anything that still opens it by name. */
    fun showSetup() { tab = TAB_PROTOCOLS; show() }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (setup != null) setup?.refresh()       // asked from Protocols: stay there, show the new state
        else show()                               // the microphone may just have been allowed: start listening
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        if (intent.hasExtra(EXTRA_TAB)) tab = intent.getIntExtra(EXTRA_TAB, TAB_CORE)
        else if (intent.action == Intent.ACTION_ASSIST || intent.hasExtra(Shortcuts.EXTRA_RUN)) tab = TAB_CORE
        show()
        runShortcut(intent)
    }

    // Phones with a menu key get the Protocols screen from it.
    override fun onCreateOptionsMenu(menu: Menu): Boolean {
        menu.add(0, 1, 0, "Protocols")
        return true
    }

    override fun onOptionsItemSelected(item: MenuItem): Boolean {
        if (item.itemId == 1 && Prefs(this).usable) showSetup()
        return true
    }

    override fun onKeyUp(keyCode: Int, event: android.view.KeyEvent?): Boolean {
        if (keyCode == android.view.KeyEvent.KEYCODE_MENU) { openOptionsMenu(); return true }
        return super.onKeyUp(keyCode, event)
    }

    companion object {
        /** On screen right now: Android lets an app open other apps and pages while it is visible. */
        @Volatile var visible = false
        const val EXTRA_TAB = "tab"
        const val TAB_CORE = 0
        const val TAB_COMMS = 1
        const val TAB_SYSTEMS = 2
        const val TAB_PROTOCOLS = 3
    }
}
