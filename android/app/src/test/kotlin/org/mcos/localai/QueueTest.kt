// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai

import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.mcos.localai.core.Home
import org.mcos.localai.core.Models
import org.mcos.localai.core.Wire
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.IOException
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/** Messages sent while the AI is still answering, against a pretend home computer. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class QueueTest {
    @Volatile private var hold = CountDownLatch(1)

    private fun until(what: () -> Boolean) {
        repeat(2000) {
            shadowOf(android.os.Looper.getMainLooper()).idle()
            if (what()) return
            Thread.sleep(10)
        }
        error("timed out")
    }

    /** One call to the pretend home computer. A chat waits until hold is let go. */
    private fun answer(c: Socket) = try {
        c.use {
            val inp = c.getInputStream().bufferedReader(Charsets.ISO_8859_1)
            val path = inp.readLine().split(" ")[1]
            var length = 0
            while (true) {
                val l = inp.readLine()
                if (l.isEmpty()) break
                if (l.startsWith("Content-Length:")) length = l.substringAfter(':').trim().toInt()
            }
            repeat(length) { inp.read() }
            val text = if (path == "/api/chat") {
                hold.await(20, TimeUnit.SECONDS)
                """{"message": {"content": "Answer"}, "done": true}"""
            } else """{"capabilities": []}"""
            c.getOutputStream().write("HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n$text\n".toByteArray())
        }
    } catch (e: IOException) { }  // (it was stopped)

    @Test
    fun waitingMessagesGoOneByOne() {
        // (com.sun.net.httpserver isn't there when compiling for Android)
        val server = ServerSocket(0)
        thread(isDaemon = true) { while (true) { val c = try { server.accept() } catch (e: IOException) { break }; thread(isDaemon = true) { answer(c) } } }
        val m = (RuntimeEnvironment.getApplication() as App).mcos
        m.home = object : Home {
            override val id = "x"
            override val name = "PC"
            override val specs = emptyMap<String, Any?>()
            override fun open() = Socket("127.0.0.1", server.localPort).let { s -> Wire(s.getInputStream(), s.getOutputStream()) { s.close() } }
        }
        m.model = Models.shown(listOf("gpt-oss:20b"))[0]
        fun asked() = m.chat.messages.filter { it.role == "user" }.map { it.text }

        m.send("one"); m.send("two"); m.send("three")
        assertEquals(listOf("two", "three"), m.waiting.map { it.text })
        assertEquals(listOf("one"), asked())
        hold.countDown()
        until { !m.busy && m.waiting.isEmpty() }
        assertEquals(listOf("one", "Answer", "two", "Answer", "three", "Answer"), m.chat.messages.map { it.text })

        // a stop stops everything, until they say which one goes
        hold = CountDownLatch(1)
        m.send("four"); m.send("five"); m.send("six")
        m.stop()
        assertEquals(false, m.busy)
        assertEquals(2, m.waiting.size)
        hold.countDown()
        m.sendNow(1)
        until { !m.busy && m.waiting.isEmpty() }
        assertEquals(listOf("four", "six", "five"), asked().takeLast(3))

        // another chat doesn't get them
        hold = CountDownLatch(1)
        m.send("seven"); m.send("eight")
        m.newChat()
        assertEquals(0, m.waiting.size)
        hold.countDown()
        server.close()
    }
}
