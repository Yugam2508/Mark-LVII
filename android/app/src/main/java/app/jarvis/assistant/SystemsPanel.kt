package app.jarvis.assistant

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.os.BatteryManager
import android.view.View
import android.widget.LinearLayout
import android.widget.ScrollView
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin

/**
 * SYSTEMS: everything Jarvis runs on, live. The workstation's gauges and CPU history, the link from this
 * phone through Tailscale to the PC with packets moving along it, this phone's own state, the way into the
 * home dashboard ([HomePage]), and the running event log.
 */
class SystemsPanel(context: Context, private val shell: HudShell? = null) : ScrollView(context), Hub.Listener {
    private val col = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
    private val pcTitle = Hud.label(context, "Workstation")
    private val pcState = Hud.label(context, "", Hud.GREEN)
    private val gauges = Gauges(context)
    private val bars = CpuBars(context)
    private val topo = Topology(context)
    private val cells = BatteryCells(context)
    private val phoneState = Hud.label(context, "", Hud.DIM, 8f).apply { setLineSpacing(0f, 1.7f) }
    private val missions = Hud.label(context, "", Hud.AMBER_SOFT, 9f).apply { setLineSpacing(0f, 1.6f) }
    private val intercepts = Hud.label(context, "", Hud.SOFT, 8.5f).apply { setLineSpacing(0f, 1.6f) }
    private val interceptHead = Hud.label(context, "", Hud.AMBER_DIM, 8f)
    private val vitals = Hud.label(context, "", Hud.SOFT, 8.5f).apply { setLineSpacing(0f, 1.6f) }
    private val vitalsHead = Hud.label(context, "", Hud.GREEN, 8f)
    private var vitalsAt = 0L
    private val log = Hud.label(context, "", Hud.DIM, 8.5f).apply { letterSpacing = 0.04f; setLineSpacing(0f, 1.55f) }
    private val fmt = SimpleDateFormat("HH:mm:ss", Locale.getDefault())

    init {
        isVerticalScrollBarEnabled = false
        val side = Hud.dpi(context, 16)
        col.setPadding(side, Hud.dpi(context, 4), side, Hud.dpi(context, 12))
        addView(col)
        val lp = { top: Int -> LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, top) } }

        val pc = HudPanel(context)
        pc.addView(hrow(context, pcTitle, spacer(context), pcState))
        pc.addView(gauges, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, Hud.dpi(context, 112)).apply { topMargin = Hud.dpi(context, 6) })
        pc.addView(Hud.label(context, "CPU · last minutes", Hud.FAINT, 7f))
        pc.addView(bars, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, Hud.dpi(context, 34)).apply { topMargin = Hud.dpi(context, 4) })
        col.addView(pc, lp(4))

        val playing = NowPlayingPanel(context)
        col.addView(playing, lp(10))
        col.addView(BigRemotePanel(context), lp(10))

        val ops = HudPanel(context, Hud.AMBER)
        ops.addView(hrow(context, Hud.label(context, "Active missions", Hud.AMBER), spacer(context), Hud.label(context, "From PC", Hud.AMBER_DIM, 8f)))
        ops.addView(missions, lp(6))
        col.addView(ops, lp(10))

        // the notification digest: what piled up on the phone since the last one
        val sig = HudPanel(context, Hud.AMBER)
        sig.addView(hrow(context, Hud.label(context, "Signal intercepts", Hud.AMBER), spacer(context), interceptHead))
        sig.addView(intercepts, lp(6))
        val brief = HudButton(context, "Brief me", Hud.AMBER).apply {
            textSize = 8.5f; setPadding(Hud.dpi(context, 10), Hud.dpi(context, 7), Hud.dpi(context, 10), Hud.dpi(context, 7))
            setOnClickListener { Quick.run(context, "Brief me on my phone notifications: what came in and what needs an answer", "brief me") }
        }
        val clear = HudButton(context, "Clear", Hud.AMBER).apply {
            textSize = 8.5f; setPadding(Hud.dpi(context, 10), Hud.dpi(context, 7), Hud.dpi(context, 10), Hud.dpi(context, 7))
            setOnClickListener { DigestNote.clear(context); refresh() }
        }
        sig.addView(hrow(context, brief, View(context).apply { layoutParams = LinearLayout.LayoutParams(Hud.dpi(context, 8), 1) }, clear), lp(8))
        col.addView(sig, lp(10))

        // this phone's day: steps, screen time, unlocks, top apps (PhoneVitals)
        val vit = HudPanel(context, Hud.GREEN)
        vit.addView(hrow(context, Hud.label(context, "Biometrics · today", Hud.GREEN), spacer(context), vitalsHead))
        vit.addView(vitals, lp(6))
        col.addView(vit, lp(10))

        val link = HudPanel(context)
        link.addView(hrow(context, Hud.label(context, "Link topology"), spacer(context), Hud.label(context, "Tailscale · WireGuard", Hud.FAINT, 8f)))
        link.addView(topo, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, (Hud.dp(context, 86f) + Hud.drawn(context, 7.5f) * 2.2f - Hud.dp(context, 24f)).toInt()))
        col.addView(link, lp(10))

        val phone = HudPanel(context)
        phone.addView(Hud.label(context, "This phone"))
        phone.addView(cells, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, Hud.dpi(context, 30)).apply { topMargin = Hud.dpi(context, 8) })
        phone.addView(phoneState, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, 6) })
        val hub = HudPanel(context, Hud.AMBER)
        hub.addView(Hud.label(context, "Home hub", Hud.AMBER))
        hub.addView(Hud.label(context, "AC · remotes\nroutines · health", Hud.AMBER_SOFT, 8f).apply { setLineSpacing(0f, 1.6f); setPadding(0, Hud.dpi(context, 8), 0, Hud.dpi(context, 8)) })
        hub.addView(HudButton(context, "Open", Hud.AMBER).apply {
            textSize = 8.5f; setPadding(Hud.dpi(context, 10), Hud.dpi(context, 7), Hud.dpi(context, 10), Hud.dpi(context, 7))
            setOnClickListener { HomePage.open(context) { why -> android.widget.Toast.makeText(context, why, android.widget.Toast.LENGTH_SHORT).show() } }
        })
        val pair = hrow(context)
        pair.addView(phone, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.MATCH_PARENT, 1f).apply { marginEnd = Hud.dpi(context, 10) })
        pair.addView(hub, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.MATCH_PARENT, 1f))
        col.addView(pair, lp(10))

        val events = HudPanel(context)
        events.addView(hrow(context, Hud.label(context, "Event log"), spacer(context), Hud.label(context, "Live", Hud.FAINT, 8f)))
        events.addView(log, lp(6))
        col.addView(events, lp(10))

        listOf(pc, playing, ops, sig, vit, link, pair, events).forEachIndexed { i, v -> Hud.bootIn(v, 1 + i, dy = Hud.dp(context, 12f)) }
        refresh()
    }

    override fun onAttachedToWindow() { super.onAttachedToWindow(); Hub.add(this) }
    override fun onDetachedFromWindow() { Hub.remove(this); super.onDetachedFromWindow() }
    override fun onVisibilityAggregated(isVisible: Boolean) {
        super.onVisibilityAggregated(isVisible)
        removeCallbacks(tick); if (isVisible) post(tick)
    }

    private val tick: Runnable = object : Runnable { override fun run() { refresh(); postDelayed(this, 2000) } }

    override fun onConnection(connected: Boolean, detail: String) { shell?.setLink(connected); refresh() }
    override fun onEvent(event: Protocol.Event) { if (event !is Protocol.Event.PhoneAction) refresh() }

    private fun refresh() {
        val pc = Telemetry.pc
        val linked = Hub.connected
        pcTitle.text = "WORKSTATION · ${(pc?.mark?.ifBlank { null } ?: "JARVIS").uppercase()}"
        pcState.text = if (linked) "◉ LINKED" else "○ OFFLINE"; pcState.setTextColor(if (linked) Hud.GREEN else Hud.AMBER)
        val bm = context.getSystemService(BatteryManager::class.java)
        val phonePct = bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) ?: -1
        gauges.set(listOf(
            Gauges.G("CPU", (pc?.cpu ?: 0) / 100f, "${pc?.cpu ?: "--"}%", Hud.CYAN),
            Gauges.G("MEMORY", (pc?.mem ?: 0) / 100f, "${pc?.mem ?: "--"}%", Hud.CYAN),
            if (pc != null && pc.battery >= 0) Gauges.G(if (pc.charging) "PC ⚡" else "PC BATT", pc.battery / 100f, "${pc.battery}%",
                if (pc.battery <= 15 && !pc.charging) Hud.RED else Hud.AMBER)
            else Gauges.G("PC POWER", 1f, "AC", Hud.AMBER),
            Gauges.G("PHONE", phonePct / 100f, if (phonePct >= 0) "$phonePct%" else "--", Hud.GREEN),
        ))
        if (NotifyService.enabled(context)) {
            val d = DigestNote.summary(context)
            interceptHead.text = Digest.headline(d).uppercase()
            intercepts.text = Digest.lines(d, 5).joinToString("\n") { "▸ $it" }.ifEmpty { "NOTHING NEW SINCE THE LAST DIGEST" }
        } else {
            interceptHead.text = "OFFLINE"
            intercepts.text = "GRANT NOTIFICATION ACCESS IN PROTOCOLS"
        }
        if (System.currentTimeMillis() - vitalsAt > 60_000) { vitalsAt = System.currentTimeMillis(); refreshVitals() }
        val m = pc?.missions.orEmpty()
        missions.text = if (m.isEmpty()) "NO ACTIVE MISSIONS" else m.joinToString("\n") { "▸ ${it.uppercase()}" }
        missions.setTextColor(if (m.isEmpty()) Hud.AMBER_DIM else Hud.AMBER_SOFT)
        bars.values = Telemetry.cpu.toList()
        topo.linked = linked
        cells.level = phonePct / 100f
        val assistant = SetupPanel.isAssistant(context)
        phoneState.text = "MIC ${if (LiveAudio.running && !LiveAudio.muted) "LIVE" else "OFF"} · WAKE ${if (Prefs(context).wakeWord) "ARMED" else "OFF"}\n" +
            "ASSIST ${if (assistant) "SET" else "UNSET"} · ${android.os.Build.MODEL.uppercase().take(12)}" +
            PowerLog.short(context).let { if (it.isEmpty()) "" else "\nUSES ${it.uppercase()}" }
        val lines = Telemetry.log.toList().takeLast(7)
        log.text = if (lines.isEmpty()) "AWAITING EVENTS" else android.text.SpannableStringBuilder().apply {
            lines.forEachIndexed { i, l ->
                val start = length
                append(fmt.format(Date(l.time))).append("  ").append(l.tag.padEnd(5)).append("  ").append(l.text)
                setSpan(android.text.style.ForegroundColorSpan(when { l.warn -> Hud.AMBER; i == lines.size - 1 -> Hud.ICE; else -> Hud.DIM }), start, length, 0)
                if (i < lines.size - 1) append("\n")
            }
        }
        shell?.setSubtitle(if (linked) "All links nominal · ${Telemetry.log.size} events logged" else "PC unreachable · check Tailscale")
    }

    /** Steps and screen time change slowly and cost a query each: refreshed once a minute, off the main thread. */
    private fun refreshVitals() {
        val c = context
        Thread {
            val steps = PhoneVitals.stepsCached(c)
            val u = try { PhoneVitals.usageToday(c, 55_000) } catch (_: Exception) { null }
            val head = buildList {
                if (steps >= 0) add("${"%,d".format(steps)} STEPS")
                if (u != null) add(VitalsMath.duration(u.total).uppercase())
            }.joinToString(" · ").ifEmpty { "STANDBY" }
            val body = when {
                u == null && steps < 0 -> "GRANT SCREEN TIME + STEP COUNTER IN PROTOCOLS"
                u == null -> "SCREEN TIME OFFLINE · GRANT IN PROTOCOLS"
                else -> (listOf("UNLOCKS ${u.unlocks}") + u.apps.take(4).map { "▸ ${it.first.uppercase().take(18)}  ${VitalsMath.duration(it.second)}" }).joinToString("\n")
            }
            post { vitalsHead.text = head; vitals.text = body }
        }.start()
    }

    /** Four arc gauges in a row. */
    class Gauges(context: Context) : View(context) {
        data class G(val name: String, val v: Float, val text: String, val color: Int)
        private var items = emptyList<G>()
        private val shown = FloatArray(4)
        private val p = Paint(Paint.ANTI_ALIAS_FLAG)
        private val ticker = object : Runnable { override fun run() {
            var moving = false
            items.forEachIndexed { i, g -> val d = g.v.coerceIn(0f, 1f) - shown[i]; if (kotlin.math.abs(d) > 0.002f) { shown[i] += d * 0.12f; moving = true } }
            invalidate(); if (moving) postOnAnimation(this) } }

        fun set(list: List<G>) {
            items = list.take(4)
            contentDescription = items.joinToString(", ") { "${it.name.lowercase()} ${it.text}" }
            if (Access.still) { items.forEachIndexed { i, g -> shown[i] = g.v.coerceIn(0f, 1f) }; invalidate(); return }
            removeCallbacks(ticker); postOnAnimation(ticker)
        }

        override fun onDraw(c: Canvas) {
            val n = 4; val cw = width / n.toFloat(); val r = min(cw * 0.36f, height * 0.34f); val d = Hud.dp(context, 1f)
            items.forEachIndexed { i, g ->
                val x = cw * i + cw / 2; val y = height * 0.44f
                p.style = Paint.Style.STROKE; p.strokeWidth = d * 4.5f; p.strokeCap = Paint.Cap.BUTT
                p.color = Hud.alpha(g.color, 0.12f); c.drawArc(x - r, y - r, x + r, y + r, 135f, 270f, false, p)
                p.color = Hud.alpha(g.color, 0.3f); p.strokeWidth = d * 9f; c.drawArc(x - r, y - r, x + r, y + r, 135f, 270f * shown[i], false, p)
                p.color = g.color; p.strokeWidth = d * 4f; c.drawArc(x - r, y - r, x + r, y + r, 135f, 270f * shown[i], false, p)
                p.strokeWidth = d; p.color = Hud.alpha(g.color, 0.4f)
                for (j in 0..10) {
                    val a = (135 + j * 27) * PI.toFloat() / 180
                    c.drawLine(x + cos(a) * (r + 5 * d), y + sin(a) * (r + 5 * d), x + cos(a) * (r + 8 * d), y + sin(a) * (r + 8 * d), p)
                }
                p.style = Paint.Style.FILL; p.textAlign = Paint.Align.CENTER
                p.typeface = Hud.thin; p.textSize = min(Hud.dp(context, 17f) * Access.scale(context).coerceIn(1f, 1.5f), r * 0.72f); p.color = Hud.TEXT; p.letterSpacing = 0f
                c.drawText(g.text, x, y + Hud.dp(context, 6f), p)
                p.typeface = Hud.mono; p.color = Hud.alpha(g.color, 0.85f); p.letterSpacing = Hud.track(0.2f)
                p.textSize = Hud.drawn(context, 7.5f, g.name, cw - 6 * d, p)
                c.drawText(g.name, x, y + r + Hud.dp(context, 15f), p)
            }
        }
    }

    /** CPU history as a field of thin bars, newest in amber. */
    class CpuBars(context: Context) : View(context) {
        var values: List<Int> = emptyList()
            set(v) { field = v; contentDescription = "CPU over the last minutes, now ${v.lastOrNull() ?: 0} percent"; invalidate() }
        private val p = Paint()
        override fun onDraw(c: Canvas) {
            val d = Hud.dp(context, 1f); val step = 4 * d; val n = (width / step).toInt()
            val v = values.takeLast(n)
            for (i in 0 until n) {
                val k = i - (n - v.size)
                val value = if (k >= 0) v[k] / 100f else 0f
                val h = d * 2 + value * (height - 2 * d)
                p.color = Hud.alpha(if (k == v.size - 1) Hud.AMBER else Hud.CYAN, if (k >= 0) 0.3f + 0.6f * (i / n.toFloat()) else 0.08f)
                c.drawRect(i * step, height - h, i * step + 2.5f * d, height.toFloat(), p)
            }
        }
    }

    /** PHONE ⬡ — TAILNET ⬡ — PC ⬡, with packets running along the line while linked. */
    class Topology(context: Context) : View(context) {
        var linked = false
            set(v) { field = v; contentDescription = if (v) "Phone linked to the PC through Tailscale, encrypted end to end" else "The link from the phone to the PC is down" }
        private var t = 0f
        private val p = Paint(Paint.ANTI_ALIAS_FLAG)
        private val hex = Path()
        private val dash = android.graphics.DashPathEffect(floatArrayOf(6f, 8f), 0f)
        private val ticker = Ticker(this, busy = { false }) { dt -> t += drift(dt) }
        override fun onVisibilityAggregated(isVisible: Boolean) { super.onVisibilityAggregated(isVisible); ticker.visible(isVisible) }

        override fun onDraw(c: Canvas) {
            val d = Hud.dp(context, 1f); val y = height * 0.36f; val r = 15 * d
            val xs = floatArrayOf(width * 0.12f, width * 0.5f, width * 0.88f)
            val names = arrayOf("PHONE", "TAILNET", "PC"); val subs = arrayOf(android.os.Build.MODEL.take(10), "100.x.x.x", Telemetry.pc?.mark?.take(10) ?: "Jarvis")
            p.style = Paint.Style.STROKE; p.strokeWidth = d; p.pathEffect = dash
            p.color = Hud.alpha(if (linked) Hud.CYAN else Hud.RED, if (linked) 0.45f else 0.35f)
            c.drawLine(xs[0] + r, y, xs[2] - r, y, p); p.pathEffect = null
            if (linked) for (k in 0 until 4) {
                val f = (t * 0.5f + k / 4f) % 1f
                val x = xs[0] + r + f * (xs[2] - xs[0] - 2 * r)
                p.style = Paint.Style.FILL; p.color = if (k % 2 == 1) Hud.AMBER else Hud.ICE
                c.drawRect(x - 2 * d, y - 2 * d, x + 2 * d, y + 2 * d, p)
            } else {
                p.style = Paint.Style.STROKE; p.color = Hud.RED; p.strokeWidth = d * 1.5f
                val mx = (xs[1] + xs[2]) / 2
                c.drawLine(mx - 5 * d, y - 5 * d, mx + 5 * d, y + 5 * d, p); c.drawLine(mx - 5 * d, y + 5 * d, mx + 5 * d, y - 5 * d, p)
            }
            for (i in 0..2) {
                val col = if (i == 1) Hud.AMBER else Hud.CYAN
                hex.reset()
                for (k in 0..5) { val a = (k / 6f * 2 * PI + PI / 6).toFloat(); val x = xs[i] + cos(a) * r; val yy = y + sin(a) * r; if (k == 0) hex.moveTo(x, yy) else hex.lineTo(x, yy) }
                hex.close()
                p.style = Paint.Style.FILL; p.color = Hud.alpha(col, 0.12f + 0.08f * sin(t * 3 + i)); c.drawPath(hex, p)
                p.style = Paint.Style.STROKE; p.strokeWidth = d * 1.2f; p.color = Hud.alpha(col, 0.9f); c.drawPath(hex, p)
                p.style = Paint.Style.FILL; p.textAlign = Paint.Align.CENTER; p.typeface = Hud.mono; p.letterSpacing = 0.15f
                val sub = subs[i].uppercase(); val room = min(xs[i], width - xs[i]) * 2f
                p.textSize = Hud.drawn(context, 7.5f, names[i], room, p); val line = p.textSize
                p.color = Hud.ICE; c.drawText(names[i], xs[i], y + r + 4 * d + line, p)
                p.textSize = Hud.drawn(context, 7.5f, sub, min(room, width * 0.36f), p)
                p.color = Hud.FAINT; c.drawText(sub, xs[i], y + r + 6 * d + line * 2.1f, p)
            }
            if (linked) { p.color = Hud.GREEN; p.textSize = Hud.small(7f) * d; c.drawText("E2E ENCRYPTED", (xs[1] + xs[2]) / 2, y - 9 * d, p) }
        }
    }

    /** The phone's battery as ten cells. */
    class BatteryCells(context: Context) : View(context) {
        var level = 0f
            set(v) { field = v; contentDescription = if (v >= 0f) "Phone battery ${(v * 100).toInt()} percent" else "Phone battery unknown"; invalidate() }
        private val p = Paint(Paint.ANTI_ALIAS_FLAG)
        override fun onDraw(c: Canvas) {
            val d = Hud.dp(context, 1f); val h = height - 6 * d; val cw = 6 * d; val gap = 3 * d
            val col = if (level in 0f..0.15f) Hud.RED else Hud.GREEN
            for (i in 0 until 10) { p.style = Paint.Style.FILL; p.color = if (i / 10f < level) Hud.alpha(col, 0.85f) else Hud.alpha(col, 0.12f); c.drawRect(2 * d + i * (cw + gap), 3 * d, 2 * d + i * (cw + gap) + cw, 3 * d + h, p) }
            val w = 4 * d + 10 * (cw + gap) - gap
            p.style = Paint.Style.STROKE; p.strokeWidth = d; p.color = Hud.alpha(col, 0.5f); c.drawRect(0f, d, w, height - d, p)
            p.style = Paint.Style.FILL; c.drawRect(w + d, height * 0.35f, w + 3 * d, height * 0.65f, p)
            p.typeface = Hud.thin; p.textSize = 15 * d; p.color = Hud.TEXT
            if (level >= 0) c.drawText("${(level * 100).toInt()}%", w + 8 * d, height * 0.72f, p)
        }
    }
}
