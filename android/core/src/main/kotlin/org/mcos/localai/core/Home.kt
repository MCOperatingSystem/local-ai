// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai.core

import java.io.IOException
import java.io.InputStream

/** Shown to the person as it is. */
class Problem(message: String) : Exception(message)

/** Stopped by the person. */
class Stopped : Exception()

/** The computer at home whose AI answers. */
interface Home {
    val id: String
    val name: String
    /** Its hardware (graphics memory, memory, free disk space), to pick an AI that fits it. */
    val specs: Map<String, Any?>
    val headers: Map<String, String> get() = emptyMap()
    /** A new connection for one call; Problem says why there's none. */
    fun open(): Wire
}

/** The calls to the AI runner (Ollama) on the home computer. */
class Runner(val home: Home) {
    /** The connection in use, so stop() can hang up from another thread. */
    class Stop {
        @Volatile var stopped = false
            private set
        private var wire: Wire? = null

        fun stop() = synchronized(this) { stopped = true; wire?.close() }
        internal fun on(w: Wire) = synchronized(this) { wire = w; if (stopped) w.close() }
    }

    private fun <T> send(method: String, path: String, body: Any?, stop: Stop, read: (InputStream) -> T): T {
        if (stop.stopped) throw Stopped()
        try {
            home.open().use { w ->
                stop.on(w)
                val a = Http.send(w, method, path, home.headers, body?.let { Json.dumps(it).toByteArray() })
                if (a.status >= 400) throw Refused(a.status, errorText(a.status, a.body))
                return read(a.body)
            }
        } catch (e: IOException) {
            if (stop.stopped) throw Stopped()
            throw Problem("Lost the connection to ${home.name}. Is it on, and is the phone on the home Wi-Fi?")
        } catch (e: Refused) {
            if (stop.stopped) throw Stopped()
            throw e
        }
    }

    /** The home computer answered with an error. */
    class Refused(val status: Int, val why: String) : Exception(why)

    private fun errorText(status: Int, body: InputStream): String {
        val text = String(body.readBytes().let { if (it.size > 4000) it.copyOf(4000) else it })
        return try { Json.obj(text)["error"].asStr(text) } catch (e: Exception) { text }
            .ifBlank { if (status == 403) "its AI runner refused the call (error 403)" else "its AI runner answered with error $status and no reason" }
    }

    private inline fun <T> plain(work: () -> T): T = try { work() } catch (e: Refused) {
        throw Problem(if (e.status == 401 || e.status == 502 || e.status == 503) e.why else "${home.name} couldn't do that: ${e.why}")
    }

    fun call(method: String, path: String, body: Any? = null, stop: Stop = Stop()): Map<String, Any?> = plain {
        send(method, path, body, stop) { parse(it.readBytes()) }
    }

    private fun parse(raw: ByteArray): Map<String, Any?> = try { Json.obj(String(raw)) } catch (e: Exception) {
        throw IOException("garbled")
    }

    fun there(): List<Installed> = call("GET", "/api/tags")["models"].asList().map { it.asMap() }
        .map { Installed(it["name"].asStr(), it["size"].asLong(), it["details"].asMap()["parameter_size"].asStr()) }.filter { it.tag.isNotEmpty() }

    fun installed(): List<String> = there().map { it.tag }

    /** Whether a model is in memory; if not, its first answer takes a while. Unknown counts as yes. */
    fun awake(model: String, stop: Stop = Stop()): Boolean = try {
        call("GET", "/api/ps", stop = stop)["models"].asList().any { it.asMap()["name"].asStr().equals(model, true) }
    } catch (e: Problem) { true }

    /** Has a model loaded, and everything up to the next question read; the one word it says is thrown away. */
    fun warm(model: String, messages: List<Map<String, Any?>>, tools: List<Any>, stop: Stop = Stop()) {
        call("POST", "/api/chat", body(model, messages, tools, false) + ("options" to mapOf("num_ctx" to CTX, "num_predict" to 1)), stop)
    }

    private fun body(model: String, messages: List<Map<String, Any?>>, tools: List<Any>, stream: Boolean): Map<String, Any?> {
        val b = linkedMapOf<String, Any?>("model" to model, "messages" to messages, "stream" to stream,
            "shift" to false,  // (with it a model that thinks in circles goes on for hours)
            "options" to mapOf("num_ctx" to CTX))
        if (tools.isNotEmpty()) b["tools"] = tools
        return b
    }

    /** Told how fast each answer was, in words per second. */
    var onSpeed: (String, Double) -> Unit = { _, _ -> }

    /** What a model can do: "tools", "vision", "thinking"… */
    fun abilities(model: String, stop: Stop = Stop()): Set<String> =
        call("POST", "/api/show", mapOf("model" to model), stop)["capabilities"].asList().map { it.asStr() }.toSet()

    /** The lines of a streamed answer; it must end with one that says it's done. */
    private fun stream(path: String, body: Any, stop: Stop, line: (Map<String, Any?>) -> Boolean) {
        send("POST", path, body, stop) { inp ->
            val r = inp.bufferedReader()
            while (true) {
                val l = r.readLine() ?: throw IOException("the answer was cut off")
                if (stop.stopped) throw Stopped()
                if (l.isBlank()) continue
                val d = parse(l.toByteArray())
                d["error"]?.let { throw Refused(500, it.asStr("it gave no reason")) }
                if (line(d)) return@send
            }
        }
    }

    /** One answer; event("text" or "thinking", piece) while it's written. */
    fun chat(model: String, messages: List<Map<String, Any?>>, tools: List<Any>, stop: Stop, event: (String, String) -> Unit): Msg {
        val body = body(model, messages, tools, true)
        val text = StringBuilder()
        val calls = ArrayList<Call>()
        var cut = false
        plain {
            try {
                stream("/api/chat", body, stop) { d ->
                    val m = d["message"].asMap()
                    m["thinking"].asStr().let { if (it.isNotEmpty()) event("thinking", it) }
                    m["content"].asStr().let { if (it.isNotEmpty()) { text.append(it); event("text", it) } }
                    for (c in m["tool_calls"].asList()) c.asMap()["function"].asMap().let {
                        calls += Call(it["name"].asStr(), it["arguments"].asMap())
                    }
                    cut = d["done_reason"] == "length"
                    // (a very short answer says nothing about the speed)
                    val took = d["eval_duration"].asLong()
                    if (took > 0 && d["eval_count"].asLong() >= 30) onSpeed(model, d["eval_count"].asLong() * 1e9 / took)
                    d["done"] == true
                }
            } catch (e: Refused) {
                if ("does not support tools" in e.why && tools.isNotEmpty()) return chat(model, messages, emptyList(), stop, event)
                throw e
            }
        }
        if (cut && text.isBlank() && calls.isEmpty())
            throw Problem("The AI thought until its memory was full and never got to an answer. Ask for a smaller step, " +
                "start a new chat, or pick another AI at the top.")
        if (cut) text.append("\n\n*(The answer reached its maximum length. Say \"go on\" for the rest.)*")
        return Msg("assistant", text.toString(), calls = if (cut) emptyList() else calls)
    }

    /** Downloads a model to the home computer. */
    fun pull(model: String, stop: Stop, progress: (Long, Long) -> Unit) = plain {
        stream("/api/pull", mapOf("model" to model, "stream" to true), stop) { d ->
            if (d["total"].asLong() > 0) progress(d["completed"].asLong(), d["total"].asLong())
            d["status"] == "success"
        }
    }

    companion object {
        const val CTX = 16384  // (the same as on the computers, so a model isn't loaded twice)
    }
}
