package app.jarvis.assistant

import android.content.Context
import android.os.Bundle
import android.view.View
import android.service.voice.VoiceInteractionSession

/** The overlay that appears over whatever you are doing when you invoke the assistant: the CORE screen, without the tabs. */
class JarvisSession(context: Context) : VoiceInteractionSession(context) {
    private var panel: ConversationPanel? = null

    override fun onCreateContentView(): View {
        if (Locked.guarded(context)) return View(context)          // nothing of the conversation on a locked phone
        Hud.load(context)
        val shell = HudShell(context, withNav = false)
        shell.setScreen("CORE // ${if (Hub.connected || Solo.active(context)) "ONLINE" else "STANDBY"}", "Voice channel", 0)
        val p = ConversationPanel(context, listenOnShow = true, shell = shell)
        shell.content.addView(p, android.widget.FrameLayout.LayoutParams(-1, -1))
        panel = p
        return shell
    }

    override fun onShow(args: Bundle?, showFlags: Int) {
        super.onShow(args, showFlags)
        if (Locked.guarded(context)) {
            startAssistantActivity(android.content.Intent(context, UnlockActivity::class.java))
            finish(); return
        }
        panel?.startListening()
    }

    override fun onHide() {
        panel?.stopAll()
        super.onHide()
    }
}
