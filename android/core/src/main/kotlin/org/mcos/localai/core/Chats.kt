// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai.core

import java.io.File
import java.security.SecureRandom

/** The AI wants to use a tool. */
data class Call(val name: String, val args: Map<String, Any?>)

/** Something added to a message: a text file's contents or a picture (base64 JPEG). */
data class Attached(val name: String, val picture: Boolean, val data: String)

/** role: "user", "assistant" or "tool" (then name is the tool, bad: it didn't work). */
data class Msg(val role: String, val text: String, val files: List<Attached> = emptyList(),
               val calls: List<Call> = emptyList(), val name: String = "", val bad: Boolean = false) {
    fun json(): Map<String, Any?> = linkedMapOf("role" to role, "text" to text,
        "files" to files.map { linkedMapOf("name" to it.name, "picture" to it.picture, "data" to it.data) },
        "calls" to calls.map { linkedMapOf("name" to it.name, "args" to it.args) }, "name" to name, "bad" to bad)

    companion object {
        fun of(d: Map<String, Any?>) = Msg(d["role"].asStr(), d["text"].asStr(),
            d["files"].asList().map { it.asMap().let { f -> Attached(f["name"].asStr(), f["picture"].asBool(), f["data"].asStr()) } },
            d["calls"].asList().map { it.asMap().let { c -> Call(c["name"].asStr(), c["args"].asMap()) } },
            d["name"].asStr(), d["bad"].asBool())
    }
}

/** day: when it started, which the AI is told (it stays the same, so the AI's memory of the chat does too). */
data class Chat(val id: String, val title: String, val day: String, val messages: List<Msg>)

data class Entry(val id: String, val title: String, val time: Long)

/** The chats on this phone: one file each and a list of them. */
class Chats(private val dir: File) {
    init { dir.mkdirs() }

    private val index = File(dir, "chats.json")

    @Synchronized
    fun list(): List<Entry> = (read(index)?.get("chats")).asList().map { it.asMap() }
        .map { Entry(it["id"].asStr(), it["title"].asStr(), it["time"].asLong()) }
        .filter { it.id.isNotEmpty() }.sortedByDescending { it.time }

    fun fresh(day: String) = Chat(ByteArray(8).also { SecureRandom().nextBytes(it) }.joinToString("") { "%02x".format(it) }, "", day, emptyList())

    @Synchronized
    fun load(id: String): Chat? = read(file(id))?.let { d ->
        Chat(id, d["title"].asStr(), d["day"].asStr(), d["messages"].asList().map { Msg.of(it.asMap()) })
    }

    @Synchronized
    fun save(c: Chat, now: Long = System.currentTimeMillis()) {
        write(file(c.id), linkedMapOf("title" to c.title, "day" to c.day, "messages" to c.messages.map { it.json() }))
        keep(list().filter { it.id != c.id } + Entry(c.id, c.title, now))
    }

    @Synchronized
    fun rename(id: String, title: String) {
        val c = load(id) ?: return
        val time = list().firstOrNull { it.id == id }?.time ?: return
        save(c.copy(title = title), time)
    }

    @Synchronized
    fun delete(id: String) {
        file(id).delete()
        keep(list().filter { it.id != id })
    }

    /** Chats whose title or text has these words. */
    fun search(words: String): List<Entry> {
        val w = words.trim()
        if (w.isEmpty()) return list()
        return list().filter { e -> e.title.contains(w, true) || load(e.id)?.messages.orEmpty().any { it.role != "tool" && it.text.contains(w, true) } }
    }

    private fun file(id: String) = File(dir, "chat-${id.filter { it.isLetterOrDigit() }}.json")

    private fun keep(all: List<Entry>) = write(index, mapOf("chats" to all.map { linkedMapOf("id" to it.id, "title" to it.title, "time" to it.time) }))

    companion object {
        fun titleOf(m: Msg): String = m.text.trim().lineSequence().firstOrNull().orEmpty().take(60)
            .ifEmpty { m.files.firstOrNull()?.name ?: "New chat" }

        fun read(f: File): MutableMap<String, Any?>? = try { Json.obj(f.readText()) } catch (e: Exception) { null }

        /** Never leaves half a file behind. */
        fun write(f: File, data: Map<String, Any?>) {
            val tmp = File(f.path + ".new")
            tmp.writeText(Json.dumps(data))
            if (!tmp.renameTo(f)) { f.delete(); tmp.renameTo(f) }
        }
    }
}
