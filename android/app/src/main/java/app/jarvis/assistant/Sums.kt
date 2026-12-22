package app.jarvis.assistant

import kotlin.math.pow
import kotlin.math.sqrt

/** Plain arithmetic and everyday unit conversions, worked out on the phone. Null for anything it isn't sure of. */
object Sums {
    fun evaluate(expression: String): Double? = try {
        Parser(expression.replace(",", "")).all().takeIf { it.isFinite() }
    } catch (e: IllegalArgumentException) { null }

    /** Up to 6 significant digits below the point, without trailing zeros; whole numbers stay whole. */
    fun show(x: Double): String {
        if (x == Math.rint(x) && Math.abs(x) < 1e15) return x.toLong().toString()
        val d = java.math.BigDecimal(x)
        val digits = maxOf(6, d.precision() - d.scale() + 2)
        return d.round(java.math.MathContext(digits)).stripTrailingZeros().let { if (Math.abs(x) in 1e-6..1e15) it.toPlainString() else it.toString() }
    }

    private class Parser(val s: String) {
        var i = 0
        fun all(): Double { val v = sum(); skip(); require(i == s.length); return v }
        private fun skip() { while (i < s.length && s[i] == ' ') i++ }
        private fun eat(c: Char): Boolean { skip(); return if (i < s.length && s[i] == c) { i++; true } else false }
        private fun sum(): Double { var v = product(); while (true) v = if (eat('+')) v + product() else if (eat('-')) v - product() else return v }
        private fun product(): Double { var v = sign(); while (true) v = if (eat('*')) v * sign() else if (eat('/')) v / sign() else return v }
        private fun sign(): Double = if (eat('-')) -sign() else power()
        private fun power(): Double { val b = atom(); return if (eat('^')) b.pow(sign()) else b }
        private fun atom(): Double {
            if (eat('(')) { val v = sum(); require(eat(')')); return v }
            skip()
            if (s.startsWith("sqrt(", i)) { i += 5; val v = sum(); require(eat(')')); return sqrt(v) }
            val from = i
            while (i < s.length && (s[i].isDigit() || s[i] == '.')) i++
            return requireNotNull(s.substring(from, i).toDoubleOrNull())
        }
    }

    /** What it measures, and how many base units (m, kg, m/s, l, s, m²) one is. */
    private val UNITS: Map<String, Pair<String, Double>> = HashMap<String, Pair<String, Double>>().apply {
        fun add(kind: String, size: Double, vararg names: String) = names.forEach { put(it, kind to size) }
        add("length", 1.0, "m", "metre", "metres", "meter", "meters"); add("length", 1000.0, "km", "kilometre", "kilometres", "kilometer", "kilometers")
        add("length", 0.01, "cm", "centimetre", "centimetres", "centimeter", "centimeters"); add("length", 0.001, "mm", "millimetre", "millimetres", "millimeter", "millimeters")
        add("length", 1609.344, "mile", "miles", "mi"); add("length", 0.3048, "ft", "foot", "feet"); add("length", 0.0254, "inch", "inches"); add("length", 0.9144, "yard", "yards", "yd")
        add("mass", 1.0, "kg", "kilo", "kilos", "kilogram", "kilograms"); add("mass", 0.001, "g", "gram", "grams"); add("mass", 0.45359237, "lb", "lbs", "pound", "pounds")
        add("mass", 0.028349523125, "oz", "ounce", "ounces"); add("mass", 6.35029318, "stone")
        add("speed", 1.0, "m/s", "metres per second", "meters per second"); add("speed", 1 / 3.6, "km/h", "km/hr", "kmh", "kph", "kilometres per hour", "kilometers per hour")
        add("speed", 0.44704, "mph", "miles per hour"); add("speed", 1852 / 3600.0, "knot", "knots")
        add("volume", 1.0, "l", "litre", "litres", "liter", "liters"); add("volume", 0.001, "ml", "millilitre", "millilitres", "milliliter", "milliliters")
        add("time", 1.0, "second", "seconds"); add("time", 60.0, "minute", "minutes"); add("time", 3600.0, "hour", "hours"); add("time", 86400.0, "day", "days"); add("time", 604800.0, "week", "weeks")
        add("area", 1.0, "sqm", "m2", "square metres", "square meters"); add("area", 0.09290304, "sqft", "square feet")
        listOf("c", "°c", "celsius", "degrees celsius", "degrees c").forEach { put(it, "temperature" to 1.0) }
        listOf("f", "°f", "fahrenheit", "degrees fahrenheit", "degrees f").forEach { put(it, "temperature" to 5 / 9.0) }
    }
    private val AMOUNT = Regex("(-?\\d+(?:\\.\\d+)?) ?(\\D.*)")

    fun convert(from: String, to: String): Double? {
        val m = AMOUNT.matchEntire(from.trim().lowercase()) ?: return null
        val x = m.groupValues[1].toDouble()
        val a = UNITS[m.groupValues[2].trim()] ?: return null
        val b = UNITS[to.trim().lowercase()] ?: return null
        if (a.first != b.first) return null
        if (a.first == "temperature") {
            val c = if (a.second == 1.0) x else (x - 32) * 5 / 9
            return if (b.second == 1.0) c else c * 9 / 5 + 32
        }
        return x * a.second / b.second
    }
}
