// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.BufferedReader
import java.io.File
import java.net.InetAddress
import java.nio.file.Files
import java.util.concurrent.TimeUnit

/** The app without its screens. The home PC in these tests is the real code from src/ (home.py),
 *  started by home_pc.py with a pretend AI runner behind it. */
class CoreTest {
    private val gb = 1L shl 30

    private fun tmp(): File = Files.createTempDirectory("mcos").toFile()

    // --- with the real home PC code ---------------------------------------------------------------

    private class Pc : AutoCloseable {
        val p: Process = ProcessBuilder("python3", "src/test/home_pc.py").redirectError(ProcessBuilder.Redirect.INHERIT).start()
        val out: BufferedReader = p.inputStream.bufferedReader()
        val port: String
        var code: String

        init {
            val l = out.readLine() ?: throw IllegalStateException("home.py didn't start")
            port = l.split(" ")[0]
            code = l.split(" ")[1]
        }

        fun say(line: String): String { p.outputStream.write("$line\n".toByteArray()); p.outputStream.flush(); return out.readLine() }

        override fun close() { p.destroy(); p.waitFor(5, TimeUnit.SECONDS) }
    }

    @Test
    fun `pairs with a home PC, chats, searches and stops`() {
        Pc().use { pc ->
            val paired = Paired(File(tmp(), "home.json"))
            val at = "127.0.0.1:${pc.port}"
            assertThrows(Problem::class.java) { paired.connect("ABC", at, "Phone") }
            assertTrue(assertThrows(Problem::class.java) { paired.connect("AAAAA-AAAAA", at, "Phone") }.message!!.contains("isn't right"))
            assertNull(paired.home())
            paired.connect(pc.code.lowercase(), at, "Test phone")
            val home = paired.home()!!
            assertTrue(home.specs["ram_total"].asLong() > 0)
            val r = Runner(home)
            assertEquals("Gemma 4 E4B", Models.shown(r.installed()).single().name)

            // a chat with a web search in it
            val web = Web { url, post ->
                if ("duckduckgo" in url) { assertEquals("q=weather+today", post); "text/html" to RESULTS } else "text/html" to "<p>x</p>"
            }
            val got = ArrayList<Msg>()
            val text = StringBuilder()
            val on = object : Assistant.Events {
                override fun piece(kind: String, text2: String) { if (kind == "text") text.append(text2) }
                override fun message(m: Msg) { got += m }
            }
            val chat = Chat("1", "", "Friday 25 December 2026", listOf(Msg("user", "weather?")))
            Assistant(r, web).answer("tools", chat, Runner.Stop(), on)
            assertEquals(listOf("assistant", "tool", "assistant"), got.map { it.role })
            assertTrue(got[1].text.contains("https://example.org/a?b=1"))
            assertEquals("It's sunny: grüße 1. Sunny", text.toString())

            // the home PC's offline copy of Wikipedia
            got.clear()
            Assistant(r, web).answer("wiki", chat, Runner.Stop(), on)
            assertTrue(got[1].text, "about weather" in got[1].text && !got[1].bad)
            Assistant(r, web).answer("link", chat, Runner.Stop(), on)
            assertTrue(got[4].text, "about Rain cloud" in got[4].text)

            // a picture for an AI that can't see
            val pic = Chat("2", "", "today", listOf(Msg("user", "what's this?", listOf(Attached("a.jpg", true, "AAAA")))))
            assertTrue(assertThrows(Problem::class.java) { Assistant(r).answer("tools", pic, Runner.Stop(), on) }.message!!.contains("pictures"))
            // one that can't use tools still answers
            got.clear()
            Assistant(r).answer("plain", chat, Runner.Stop(), on)
            assertEquals(1, got.size)
            // the runner's own error, and an answer that's cut off
            assertTrue(assertThrows(Problem::class.java) { Assistant(r).answer("broken", chat, Runner.Stop(), on) }.message!!.contains("out of memory"))
            assertTrue(assertThrows(Problem::class.java) { Assistant(r).answer("cut", chat, Runner.Stop(), on) }.message!!.contains("Lost the connection"))

            // Stop hangs up at once, also while nothing comes
            val stop = Runner.Stop()
            Thread { Thread.sleep(700); stop.stop() }.start()
            val start = System.currentTimeMillis()
            assertThrows(Stopped::class.java) { Assistant(r).answer("slow", chat, stop, on) }
            assertTrue(System.currentTimeMillis() - start < 5000)

            // downloading a model there
            var last = 0L to 0L
            r.pull("hf.co/x/y:Q4_K_M", Runner.Stop()) { done, total -> last = done to total }
            assertEquals(5L to 10L, last)
            // calls that aren't shared
            assertThrows(Problem::class.java) { r.call("POST", "/api/create", mapOf<String, Any?>()) }

            // taken off on the PC: a sentence that says so
            pc.say("drop")
            assertTrue(assertThrows(Problem::class.java) { r.installed() }.message!!.contains("isn't connected"))
        }
    }

    /** A home PC whose AI runner is reached straight, the way Server Link hands a call over. */
    private class Straight(val port: Int) : Home {
        override val id = "pc"
        override val name = "Big PC"
        override val specs = emptyMap<String, Any?>()
        override fun open(): Wire = java.net.Socket("127.0.0.1", port).let { s -> Wire(s.getInputStream(), s.getOutputStream()) { s.close() } }
    }

    @Test
    fun `Ollama takes the phone's calls, and an empty refusal is explained`() {
        java.net.ServerSocket(0, 5, InetAddress.getLoopbackAddress()).use { server ->
            Thread {
                var n = 0
                while (true) try {
                    server.accept().use { s ->
                        val r = s.getInputStream().bufferedReader()
                        val head = generateSequence { r.readLine() }.takeWhile { it.isNotEmpty() }.toList()
                        // Ollama answers only to names of this computer, others get an empty 403
                        val ok = "Host: localhost" in head && n++ == 0
                        s.getOutputStream().write((if (ok) "HTTP/1.1 200 OK\r\nContent-Length: 13\r\n\r\n{\"models\":[]}"
                            else "HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n").toByteArray())
                    }
                } catch (e: java.io.IOException) { return@Thread }
            }.apply { isDaemon = true; start() }
            val r = Runner(Straight(server.localPort))
            assertEquals(emptyList<String>(), r.installed())
            assertEquals("Big PC couldn't do that: its AI runner refused the call (error 403)",
                assertThrows(Problem::class.java) { r.installed() }.message)
        }
        // (a real one, when there is one to try)
        val real = System.getenv("MCOS_TEST_OLLAMA_PORT")?.toIntOrNull() ?: return
        assertEquals(emptyList<String>(), Runner(Straight(real)).installed())
    }

    @Test
    fun `rates speed and smartness like the computers do`() {
        // (the same table as tests/test_ratings.py)
        val qwen = "hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:Q4_K_M"
        val big = "hf.co/unsloth/gemma-4-26B-A4B-it-GGUF:Q4_K_M"
        val small = "hf.co/unsloth/gemma-4-E4B-it-GGUF:Q4_K_M"
        fun specs(vram: Long, ram: Long) = mapOf("ram_total" to ram * gb,
            "gpus" to if (vram > 0) listOf(mapOf("vram" to vram * gb, "vendor" to "nvidia", "dedicated" to true)) else emptyList())
        fun rate(s: Map<String, Any?>, real: Map<String, Double> = emptyMap()) = Models.shown(listOf(small, big, qwen).map { Installed(it) }, s, real)
        for ((s, want) in listOf(specs(8, 32) to listOf(1 to 4, 2 to 4, 5 to 3), specs(24, 32) to listOf(5 to 4, 5 to 4, 5 to 3),
                specs(0, 16) to listOf(1 to 4, 1 to 4, 1 to 3)))
            assertEquals(want, rate(s).map { it.speed to it.smart })
        assertEquals(listOf("Smartest", "", "Fastest"), rate(specs(8, 32)).map { it.best })
        assertEquals(small, Models.first(rate(specs(8, 32)))!!.tag)
        assertEquals(qwen, Models.first(rate(specs(24, 32)))!!.tag)
        // the person talks to Gemma when there's one
        assertEquals(listOf(big, small), Models.forTalking(rate(specs(24, 32))).map { it.tag })
        assertEquals(listOf(qwen), Models.forTalking(Models.shown(listOf(qwen))).map { it.tag })
        // a real answer counts more than the guess
        assertEquals(2, rate(specs(8, 32), mapOf(small to 10.0)).last().speed)
        // nothing known about the PC: no made-up speed
        assertEquals(listOf(0, 0, 0), rate(emptyMap()).map { it.speed })
        val other = Models.shown(listOf(Installed("qwen3:14b", 9 * gb, "14.8B"), Installed("me/thing")), specs(24, 32), emptyMap())
        assertEquals(listOf(3, 0), other.map { it.smart })
    }

    @Test
    fun `another certificate is refused`() {
        Pc().use { pc ->
            val f = File(tmp(), "home.json")
            val paired = Paired(f)
            paired.connect(pc.code, "127.0.0.1:${pc.port}", "Phone")
            Pc().use { other -> Chats.write(f, Chats.read(f)!!.also { it["url"] = "https://127.0.0.1:${other.port}" }) 
                assertTrue(assertThrows(Problem::class.java) { Runner(paired.home()!!).installed() }.message!!.contains("isn't answering")) }
        }
    }

    // --- the rest -----------------------------------------------------------------------------------

    @Test
    fun `picks what fits the home PC, like the computers do`() {
        fun specs(vram: Long, ram: Long) = mapOf("ram_total" to ram * gb, "disk_free" to 500 * gb,
            "gpus" to if (vram > 0) listOf(mapOf("vram" to vram * gb, "vendor" to "nvidia", "dedicated" to true)) else emptyList())
        assumeTrue(File("/usr/bin/python3").exists() || File("/usr/local/bin/python3").exists())
        for ((v, r) in listOf(8L to 16L, 8L to 32L, 24L to 32L, 12L to 16L, 0L to 8L, 0L to 32L, 4L to 8L)) {
            val p = ProcessBuilder("python3", "src/test/pick.py", "$v", "$r").redirectError(ProcessBuilder.Redirect.INHERIT).start()
            assertEquals("$v GB card, $r GB memory", p.inputStream.bufferedReader().readText().trim(), Models.pick(specs(v, r))?.name ?: "none")
        }
    }

    @Test
    fun `shows models by name and hides the helpers`() {
        val m = Models.shown(listOf("llama3.2:3b", "qwen3-vl:4b-instruct", "nomic-embed-text:latest", "my-model:latest", "hf.co/a/Cool-7B-GGUF:Q4_K_M",
            "gpt-oss:20b", "hf.co/unsloth/gemma-4-E2B-it-GGUF:Q4_K_M", "kimi:1t-cloud"))
        assertEquals(listOf("gpt-oss 20B", "Gemma 4 E2B", "Cool-7B", "my-model"), m.map { it.name })
    }

    @Test
    fun `keeps chats`() {
        val c = Chats(tmp())
        val a = c.fresh("today").copy(title = "First", messages = listOf(Msg("user", "Größe \"x\"\n", listOf(Attached("a", true, "QQ=="))),
            Msg("assistant", "", calls = listOf(Call("web_search", mapOf("query" to "q")))), Msg("tool", "t", name = "web_search", bad = true)))
        c.save(a, 1)
        val b = c.fresh("today").copy(title = "Second", messages = listOf(Msg("user", "bread")))
        c.save(b, 2)
        assertEquals(a, c.load(a.id))
        assertEquals(listOf("Second", "First"), c.list().map { it.title })
        assertEquals(listOf("Second"), c.search("BREAD").map { it.title })
        c.rename(a.id, "Third")
        assertEquals(listOf("Second", "Third"), c.list().map { it.title })
        c.delete(b.id)
        assertNull(c.load(b.id))
        assertEquals(1, c.list().size)
    }

    @Test
    fun `a stopped tool call still gets a result`() {
        val w = Assistant.wire("d", listOf(Msg("user", "a"), Msg("assistant", "", calls = listOf(Call("web_search", mapOf()))), Msg("user", "b")), true, true)
        assertEquals(listOf("system", "user", "assistant", "tool", "user"), w.map { it["role"] })
        assertFalse("\\" in w[0]["content"].asStr())
    }

    @Test
    fun `reads pages and never opens the home network`() {
        assertEquals("Hello\n\na < b", Web.pageText("<head><title>T</title></head><script>x()</script><p>Hello</p><nav>menu</nav><div>a &lt; b</div>"))
        for (a in listOf("192.168.1.1", "10.0.0.2", "172.16.3.4", "127.0.0.1", "169.254.1.1", "100.64.0.1", "fd00::1", "::1", "fe80::1", "0.0.0.0"))
            assertTrue(a, Web.atHome(InetAddress.getByName(a)))
        for (a in listOf("1.1.1.1", "100.128.0.1", "2606:4700::1111")) assertFalse(a, Web.atHome(InetAddress.getByName(a)))
        val (text, bad) = Web().run(Call("open_page", mapOf("url" to "http://127.0.0.1:1/")))
        assertTrue(text, bad && "home network" in text)
    }

    @Test
    fun `knows countries like the computers do`() {
        val asks = listOf(mapOf("countries" to "Switzerland, usa, Congo, africa, Atlantis; Türkiye; the Netherlands, monaco, vatican, Norway, Sudan"), mapOf("language" to "portuguese"),
            mapOf("region" to "Europe", "sort" to "size", "limit" to 3), mapOf("sort" to "density", "limit" to 60),
            mapOf("region" to "north america", "smallest" to true), mapOf("region" to "Moon"), mapOf("countries" to "Atlantis"), mapOf("limit" to 60))
        val p = ProcessBuilder("python3", "src/test/facts.py").redirectError(ProcessBuilder.Redirect.INHERIT).start()
        p.outputStream.use { it.write(Json.dumps(asks).toByteArray()) }
        val theirs = Json.parse(p.inputStream.bufferedReader().readText().trim()).asList().map { it.asList() }
        for ((a, t) in asks.zip(theirs)) {
            val (text, bad) = Knowledge.countryFacts(a)
            assertEquals(t[0], text)
            assertEquals(t[1], bad)
        }
    }

    @Test
    fun `never loads Wikipedia`() {
        for (u in listOf("https://en.wikipedia.org/wiki/Greenhouse_gas#Notes", "http://de.m.wikipedia.org./wiki/A?b=c", "https://wikipedia.org"))
            assertTrue(u, Knowledge.isWikipedia(u))
        for (u in listOf("https://notwikipedia.org/", "https://example.org/wikipedia.org", "https://example.org/?u=en.wikipedia.org"))
            assertFalse(u, Knowledge.isWikipedia(u))
        assertEquals("Greenhouse gas", Knowledge.titleOf("https://en.wikipedia.org/wiki/Greenhouse_gas#Notes"))
        assertEquals("C++", Knowledge.titleOf("https://en.wikipedia.org/wiki/C++"))
        assertEquals("sea level", Knowledge.titleOf("https://en.wikipedia.org/w/index.php?search=sea+level"))
        val (text, bad) = Web().run(Call("open_page", mapOf("url" to "https://en.wikipedia.org/wiki/Cat")))
        assertTrue(text, bad && "burden" in text)
    }

    @Test
    fun `reads Markdown`() {
        val b = Markdown.blocks("# Plan\nHi **you**\n\n1. one\n   more\n2. two\n  - sub\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n```kotlin\nval x = 1\n\n# no\n```\n> q\n---\nend")
        assertEquals(listOf(Markdown.Heading(1, "Plan"), Markdown.Text("Hi **you**"), Markdown.Item(0, "1.", "one\nmore"), Markdown.Item(0, "2.", "two"),
            Markdown.Item(1, "•", "sub"), Markdown.Table(listOf(listOf("A", "B"), listOf("1", "2"))), Markdown.Code("kotlin", "val x = 1\n\n# no"),
            Markdown.Quote("q"), Markdown.Line, Markdown.Text("end")), b)
        assertEquals(listOf(Markdown.Code("", "half")), Markdown.blocks("```\nhalf"))
        val p = Markdown.pieces("a **b *c*** `d*` [e](https://x.y/z_(1)) snake_case_name 2 * 3 * 4 https://q.r/s.")
        assertEquals("a b c d* e snake_case_name 2 * 3 * 4 https://q.r/s.", p.joinToString("") { it.text })
        assertTrue(p.any { it.text == "c" && it.bold && it.italic })
        assertEquals(listOf("https://x.y/z_(1)", "https://q.r/s"), p.mapNotNull { it.link })
    }

    companion object {
        const val RESULTS = """<div><a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fa%3Fb%3D1&amp;rut=1">1. <b>Sunny</b></a>
<a class="result__snippet" href="x">Warm &amp; dry</a></div>"""
    }
}
