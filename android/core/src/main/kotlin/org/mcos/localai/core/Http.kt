// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai.core

import java.io.ByteArrayOutputStream
import java.io.Closeable
import java.io.EOFException
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream

/** A connection to the AI's computer that carries one HTTP call. */
class Wire(val input: InputStream, val output: OutputStream, private val hangUp: () -> Unit) : Closeable {
    override fun close() {
        try { hangUp() } catch (e: Exception) { }
    }
}

/** Just enough HTTP/1.1 for one call over a Wire. */
object Http {
    class Answer(val status: Int, val body: InputStream)

    fun send(w: Wire, method: String, path: String, headers: Map<String, String>, body: ByteArray?): Answer {
        // (Ollama answers 403 with nothing in it to a name it doesn't know: whoever carries this call hands it over on that computer)
        val head = StringBuilder("$method $path HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n")
        for ((k, v) in headers) head.append("$k: $v\r\n")
        if (body != null) head.append("Content-Type: application/json\r\nContent-Length: ${body.size}\r\n")
        else if (method == "POST") head.append("Content-Length: 0\r\n")
        w.output.write(head.append("\r\n").toString().toByteArray())
        if (body != null) w.output.write(body)
        w.output.flush()
        val inp = w.input.buffered()
        val status = line(inp).split(" ").getOrNull(1)?.toIntOrNull() ?: throw IOException("not an answer")
        val got = HashMap<String, String>()
        while (true) {
            val l = line(inp)
            if (l.isEmpty()) break
            got[l.substringBefore(':').trim().lowercase()] = l.substringAfter(':').trim()
            if (got.size > 100) throw IOException("too many headers")
        }
        val length = got["content-length"]?.toLongOrNull()
        return Answer(status, when {
            got["transfer-encoding"].orEmpty().contains("chunked", true) -> Chunked(inp)
            length != null -> Limited(inp, length)
            else -> inp
        })
    }

    private fun line(inp: InputStream): String {
        val b = ByteArrayOutputStream()
        while (true) {
            val c = inp.read()
            if (c < 0) throw EOFException("the connection closed")
            if (c == '\n'.code) return b.toString("ISO-8859-1")
            if (c != '\r'.code) b.write(c)
            if (b.size() > 16384) throw IOException("line too long")
        }
    }

    private class Limited(val inp: InputStream, var left: Long) : InputStream() {
        override fun read(): Int {
            val one = ByteArray(1)
            return if (read(one, 0, 1) < 1) -1 else one[0].toInt() and 255
        }

        override fun read(b: ByteArray, off: Int, len: Int): Int {
            if (left <= 0) return -1
            val n = inp.read(b, off, minOf(len.toLong(), left).toInt())
            if (n < 0) throw EOFException("the answer was cut off")
            left -= n
            return n
        }
    }

    private class Chunked(val inp: InputStream) : InputStream() {
        private var left = 0L
        private var first = true
        private var over = false

        override fun read(): Int {
            val one = ByteArray(1)
            return if (read(one, 0, 1) < 1) -1 else one[0].toInt() and 255
        }

        override fun read(b: ByteArray, off: Int, len: Int): Int {
            if (over) return -1
            if (left == 0L) {
                if (!first) line(inp)
                first = false
                left = line(inp).substringBefore(';').trim().toLongOrNull(16) ?: throw IOException("bad chunk")
                if (left == 0L) { over = true; return -1 }
            }
            val n = inp.read(b, off, minOf(len.toLong(), left).toInt())
            if (n < 0) throw EOFException("the answer was cut off")
            left -= n
            return n
        }
    }
}
