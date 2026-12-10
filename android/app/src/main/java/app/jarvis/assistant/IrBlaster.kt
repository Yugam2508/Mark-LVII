package app.jarvis.assistant

import android.content.Context
import android.hardware.ConsumerIrManager

/**
 * The phone's IR blaster (OnePlus phones have one): sends remote-control codes the PC asks for, such as the
 * AC's (plugins/aircon.py). Transmit only; the phone can't learn codes, so they come as Pronto hex (what IR
 * code databases publish) or as a raw "frequency,on,off,on,…" list in microseconds.
 */
object IrBlaster {
    class Code(val frequency: Int, val pattern: IntArray)

    /** Pronto hex ("0000 006D 0022 0002 0157 00AC …") → carrier and on/off durations in microseconds. */
    fun pronto(hex: String): Code? {
        val w = hex.trim().split(Regex("\\s+")).mapNotNull { it.toIntOrNull(16) }
        if (w.size < 6 || w[0] != 0 || w[1] == 0) return null
        val freq = (1_000_000.0 / (w[1] * 0.241246)).toInt()
        val once = w[2]; val rep = w[3]
        val body = w.drop(4)
        if (body.size < 2 * (once + rep)) return null
        val pairs = if (once > 0) body.take(2 * once) else body.drop(2 * once).take(2 * rep)
        if (pairs.isEmpty()) return null
        val us = 1_000_000.0 / freq
        return Code(freq, pairs.map { (it * us).toInt().coerceAtLeast(1) }.toIntArray())
    }

    /** "38000,9000,4500,560,…" (carrier Hz first, then microseconds) → a code. */
    fun raw(text: String): Code? {
        val n = text.split(Regex("[,\\s]+")).filter { it.isNotBlank() }.mapNotNull { it.trim().toIntOrNull() }
        if (n.size < 3 || n[0] !in 15_000..80_000 || n.drop(1).any { it <= 0 }) return null
        return Code(n[0], n.drop(1).toIntArray())
    }

    fun parse(code: String): Code? = if (code.trim().startsWith("0000 ")) pronto(code) else raw(code)

    private fun manager(context: Context): ConsumerIrManager? =
        context.getSystemService(ConsumerIrManager::class.java)?.takeIf { it.hasIrEmitter() }

    fun info(context: Context): PhoneActions.Result {
        val ir = manager(context) ?: return PhoneActions.Result(false, "This phone has no IR blaster")
        val ranges = ir.carrierFrequencies?.joinToString(", ") { "${it.minFrequency}-${it.maxFrequency} Hz" } ?: "unknown"
        return PhoneActions.Result(true, "IR blaster ready (carriers $ranges)")
    }

    fun send(context: Context, code: String, repeat: Int): PhoneActions.Result {
        val ir = manager(context) ?: return PhoneActions.Result(false, "This phone has no IR blaster")
        val c = parse(code) ?: return PhoneActions.Result(false, "That IR code isn't Pronto hex or a raw list")
        if (c.pattern.sum() > 2_000_000) return PhoneActions.Result(false, "That IR code is too long to send")
        repeat(repeat.coerceIn(1, 5)) { i ->
            ir.transmit(c.frequency, c.pattern)
            if (i > 0) Thread.sleep(40)
        }
        return PhoneActions.Result(true, "Sent")
    }
}
