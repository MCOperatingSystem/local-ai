// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai

import com.sun.net.httpserver.HttpServer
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
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/** Messages sent while the AI is still answering, against a pretend home computer. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class QueueTest {
    @Volatile private var hold = CountDownLatch(1)

    private fun until(what: () -> Boolean) {
        val end = System.currentTimeMillis() + 20000
        while (true) {
            shadowOf(android.os.Looper.getMainLooper()).idle()
            if (what()) return
            check(System.currentTimeMillis() < end) { "timed out" }
            Thread.sleep(10)
        }
    }

    @Test
    fun waitingMessagesGoOneByOne() {
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.executor = Executors.newCachedThreadPool { Thread(it).apply { isDaemon = true } }
        server.createContext("/") { x ->
            x.requestBody.readBytes()
            val text = if (x.requestURI.path == "/api/chat") {
                hold.await(20, TimeUnit.SECONDS)
                """{"message": {"content": "Answer"}, "done": true}"""
            } else """{"capabilities": []}"""
            try {
                x.sendResponseHeaders(200, 0)
                x.responseBody.use { it.write((text + "\n").toByteArray()) }
            } catch (e: java.io.IOException) { }  // (it was stopped)
        }
        server.start()
        val m = (RuntimeEnvironment.getApplication() as App).mcos
        m.home = object : Home {
            override val id = "x"
            override val name = "PC"
            override val specs = emptyMap<String, Any?>()
            override fun open() = Socket("127.0.0.1", server.address.port).let { s -> Wire(s.getInputStream(), s.getOutputStream()) { s.close() } }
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
        server.stop(0)
    }
}
