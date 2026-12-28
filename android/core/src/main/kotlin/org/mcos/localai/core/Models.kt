// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai.core

/** An AI model on the home computer, as the person sees it. */
data class Model(val tag: String, val name: String, val about: String, val score: Int,
                 /** 1 to 5 dots, 0 when it isn't known; speed is on the computer it runs on. */
                 val speed: Int = 0, val smart: Int = 0, val pace: Double = 0.0,
                 /** "Fastest" or "Smartest" of the ones there, or "". */
                 val best: String = "")

/** A model as the home computer's runner lists it; size in bytes, params like "8.0B" (both may be missing). */
data class Installed(val tag: String, val size: Long = 0, val params: String = "")

/** Which of the home computer's models are for chatting, and which one to get when there's none.
 *  Uses the computers' own list (data/catalog.json) and the same rule for "runs well" (fit.py). */
object Models {
    private const val GB = 1L shl 30

    val catalog: List<Map<String, Any?>> by lazy {
        Json.obj(Models::class.java.getResource("/catalog.json")!!.readText())["models"].asList().map { it.asMap() }
    }

    // the small AIs that check what the assistant does on a computer (overseers.py): not for chatting
    private val overseers = setOf("llama3.2:3b", "ministral-3:3b", "gemma3:4b", "qwen3:4b", "olmo2:7b", "falcon3:3b")
    private val quant = Regex("[:-](UD-)?(I?Q\\d\\w*|MXFP4|B?F16|latest|GGUF)$", RegexOption.IGNORE_CASE)

    private fun score(m: Map<String, Any?>) = m["uses"].asMap()["chat"].asLong().toInt()

    fun shown(tags: List<String>): List<Model> = shown(tags.map { Installed(it) }, emptyMap(), emptyMap())

    /** The smartest one first, then those that aren't in the list. measured: words per second of real answers there, by tag. */
    fun shown(there: List<Installed>, specs: Map<String, Any?>, measured: Map<String, Double>): List<Model> {
        val all = there.mapNotNull { x ->
            val tag = x.tag
            val m = catalog.firstOrNull { tag.equals(it["ollama"].asStr("-"), true) || tag.startsWith("hf.co/${it["repo"]}:", true) }
            when {
                m != null && score(m) == 0 -> null  // (those for the mouse and keyboard)
                m != null -> rated(Model(tag, m["name"].asStr(), m["about"].asStr(), score(m)), m, x, specs, measured)
                tag in overseers || tag.contains("embed", true) || tag.contains(Regex("[:-]cloud$", RegexOption.IGNORE_CASE)) -> null
                else -> bySize(x).let { rated(Model(tag, nice(tag), "", if (it == null) 1 else score(it)), it, x, specs, measured) }
            }
        }.distinctBy { it.tag }.sortedByDescending { it.score }.sortedBy { it.about.isEmpty() }  // (those nobody rated come last)
        fun top(by: (Model) -> Double) = all.sortedByDescending(by).let { if (it.size > 1 && by(it[0]) > by(it[1])) it[0].tag else null }
        val fastest = top { it.pace }
        val smartest = top { if (it.smart > 0) it.score.toDouble() else 0.0 }
        return all.map { m -> m.copy(best = listOfNotNull("Smartest".takeIf { m.tag == smartest }, "Fastest".takeIf { m.tag == fastest })
            .joinToString(" and ").let { if (" and " in it) "Smartest and fastest" else it }) }
    }

    /** The person only talks to Gemma, the others work behind it (connections.py). */
    private fun talks(name: String) = name.contains("gemma", true)

    /** Those a chat offers: only Gemma, unless there's none. */
    fun forTalking(all: List<Model>): List<Model> = all.filter { talks(it.tag) }.ifEmpty { all }

    /** The one to start with: the smartest that isn't slow there. */
    fun first(all: List<Model>): Model? =
        if (all.all { it.speed == 0 }) all.firstOrNull() else all.firstOrNull { it.speed >= 3 } ?: all.maxByOrNull { it.pace }

    // --- the ratings: the same as on the computers (ratings.py) ---

    private val speedSteps = listOf(6.0, 12.0, 22.0, 40.0)
    private val smartSteps = listOf(45.0, 60.0, 75.0, 90.0)
    private const val THINKING = 0.5  // (what's left of the speed when it thinks before it answers)

    private fun dots(v: Double, steps: List<Double>) = 1 + steps.count { v >= it }

    private fun rated(m: Model, entry: Map<String, Any?>?, x: Installed, specs: Map<String, Any?>, measured: Map<String, Double>): Model {
        val real = measured[x.tag]
        val knows = specs["ram_total"].asLong() > 0
        val pace = (real ?: if (entry != null && knows) speed(entry, if (x.size > 0) x.size.toDouble() else size(entry), specs, Runner.CTX) else 0.0) *
            (if (entry?.get("thinks").asBool()) THINKING else 1.0)
        return m.copy(pace = pace, speed = if (real != null || (entry != null && knows)) dots(pace, speedSteps) else 0,
            smart = if (entry != null) dots(m.score.toDouble(), smartSteps) else 0)
    }

    /** One that isn't in the list: bigger ones are smarter. */
    private fun bySize(x: Installed): Map<String, Any?>? {
        val n = Regex("^(\\d+(?:\\.\\d+)?)B$").find(x.params)?.groupValues?.get(1)?.toDoubleOrNull()
            ?: Regex("(?<![\\w.])e?(\\d+(?:\\.\\d+)?)b(?![a-z])", RegexOption.IGNORE_CASE).find(x.tag)?.groupValues?.get(1)?.toDoubleOrNull()
        if (n == null || n <= 0) return null
        val score = when { n < 2.5 -> 30; n < 6 -> 48; n < 17 -> 62; else -> 76 }
        return mapOf("params_b" to n, "uses" to mapOf("chat" to score))
    }

    private fun nice(tag: String): String {
        var n = tag.substringAfterLast('/')
        while (quant.containsMatchIn(n)) n = n.replace(quant, "")
        return n.replace(':', ' ').ifBlank { tag }
    }

    class Pick(val tag: String, val name: String, val size: Long)

    private fun size(m: Map<String, Any?>): Double =
        m["params_b"].asDouble() * 1e9 * (if (m["quants"].asList().firstOrNull().asStr("Q4_K_M") == "MXFP4") 4.25 else 4.85) / 8

    /** Words per second on that hardware, 0 when it doesn't fit (fit.py). */
    private fun speed(m: Map<String, Any?>, size: Double, specs: Map<String, Any?>, ctx: Int): Double {
        val gpu = specs["gpus"].asList().map { it.asMap() }.maxWithOrNull(compareBy({ it["dedicated"].asBool() }, { it["vram"].asLong() }))
        val cpuSpeed = 25e9
        val gpuSpeed = when (gpu?.get("vendor").asStr()) { "nvidia" -> 300e9; "amd" -> 250e9; "intel" -> 180e9; else -> 150e9 }
        val over = 0.7 * GB
        val params = m["params_b"].asDouble()
        val reads = size * minOf(1.0, m["active_b"].asDouble(params) / params)
        val memory = m["kv_gb_8k"].asDouble(0.35 + 0.06 * params) * GB * ctx / 8192
        val onCard = maxOf(0.0, gpu?.get("vram").asLong() - 0.6 * GB)
        val inRam = maxOf(0.0, specs["ram_total"].asLong() - 3.0 * GB)
        return when {
            size + memory + over <= onCard -> 0.6 * gpuSpeed / reads
            onCard > memory + over + 0.5 * GB -> {
                val part = (onCard - memory - over) / size
                if (size * (1 - part) + GB > inRam) 0.0
                else 0.6 / (part * reads / gpuSpeed + (1 - part) * reads / cpuSpeed)
            }
            size + memory + over > inRam -> 0.0
            else -> 0.6 * cpuSpeed / reads
        }
    }

    /** The smartest Gemma that runs well on that hardware, else the smartest of the others, or null. */
    fun pick(specs: Map<String, Any?>, ctx: Int = Runner.CTX): Pick? {
        val disk = specs["disk_free"].asLong(Long.MAX_VALUE)
        fun best(of: List<Map<String, Any?>>) = of.mapNotNull { m ->
            val size = size(m)
            val speed = speed(m, size, specs, ctx)
            if (speed < 6 || disk < size + 2 * GB) null
            else Pair(score(m) + minOf(speed, 30.0) * 0.15,
                Pick(m["ollama"].asStr("hf.co/${m["repo"]}:${m["quants"].asList().firstOrNull().asStr("Q4_K_M")}"), m["name"].asStr(), size.toLong()))
        }.maxByOrNull { it.first }?.second
        val (gemma, others) = catalog.filter { score(it) > 0 && it["tools"].asBool() }.partition { talks(it["id"].asStr()) }
        return best(gemma) ?: best(others)
    }
}
