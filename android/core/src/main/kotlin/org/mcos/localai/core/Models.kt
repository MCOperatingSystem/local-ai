// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai.core

/** An AI model on the home computer, as the person sees it. */
data class Model(val tag: String, val name: String, val about: String, val score: Int)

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

    /** The best one first. */
    fun shown(tags: List<String>): List<Model> {
        val all = tags.mapNotNull { tag ->
            val m = catalog.firstOrNull { tag.equals(it["ollama"].asStr("-"), true) || tag.startsWith("hf.co/${it["repo"]}:", true) }
            when {
                m != null && score(m) == 0 -> null  // (those for the mouse and keyboard)
                m != null -> Model(tag, m["name"].asStr(), m["about"].asStr(), score(m))
                tag in overseers || tag.contains("embed", true) || tag.contains(Regex("[:-]cloud$", RegexOption.IGNORE_CASE)) -> null
                else -> Model(tag, nice(tag), "", 1)
            }
        }
        return all.distinctBy { it.tag }.sortedByDescending { it.score }
    }

    private fun nice(tag: String): String {
        var n = tag.substringAfterLast('/')
        while (quant.containsMatchIn(n)) n = n.replace(quant, "")
        return n.replace(':', ' ').ifBlank { tag }
    }

    class Pick(val tag: String, val name: String, val size: Long)

    /** The smartest model that runs well on that hardware, or null. */
    fun pick(specs: Map<String, Any?>, ctx: Int = Runner.CTX): Pick? {
        val gpus = specs["gpus"].asList().map { it.asMap() }
        val gpu = gpus.maxWithOrNull(compareBy({ it["dedicated"].asBool() }, { it["vram"].asLong() }))
        val vram = gpu?.get("vram").asLong()
        val ram = specs["ram_total"].asLong()
        val disk = specs["disk_free"].asLong(Long.MAX_VALUE)
        val cpuSpeed = 25e9
        val gpuSpeed = when (gpu?.get("vendor").asStr()) { "nvidia" -> 300e9; "amd" -> 250e9; "intel" -> 180e9; else -> 150e9 }
        val over = 0.7 * GB
        return catalog.filter { score(it) > 0 && it["tools"].asBool() }.mapNotNull { m ->
            val params = m["params_b"].asDouble()
            val q = m["quants"].asList().firstOrNull().asStr("Q4_K_M")
            val size = params * 1e9 * (if (q == "MXFP4") 4.25 else 4.85) / 8
            val reads = size * minOf(1.0, m["active_b"].asDouble(params) / params)
            val memory = m["kv_gb_8k"].asDouble(0.35 + 0.06 * params) * GB * ctx / 8192
            val onCard = maxOf(0.0, vram - 0.6 * GB)
            val inRam = maxOf(0.0, ram - 3.0 * GB)
            val speed = when {
                size + memory + over <= onCard -> 0.6 * gpuSpeed / reads
                onCard > memory + over + 0.5 * GB -> {
                    val part = (onCard - memory - over) / size
                    if (size * (1 - part) + GB > inRam) 0.0
                    else 0.6 / (part * reads / gpuSpeed + (1 - part) * reads / cpuSpeed)
                }
                size + memory + over > inRam -> 0.0
                else -> 0.6 * cpuSpeed / reads
            }
            if (speed < 6 || disk < size + 2 * GB) null
            else Pair(score(m) + minOf(speed, 30.0) * 0.15,
                Pick(m["ollama"].asStr("hf.co/${m["repo"]}:$q"), m["name"].asStr(), size.toLong()))
        }.maxByOrNull { it.first }?.second
    }
}
