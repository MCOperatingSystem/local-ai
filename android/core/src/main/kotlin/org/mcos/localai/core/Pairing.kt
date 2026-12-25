// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai.core

import org.bouncycastle.crypto.generators.SCrypt
import java.io.File
import java.io.IOException
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.SocketTimeoutException
import java.net.URI
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.Base64
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket
import javax.net.ssl.X509TrustManager

/** A home PC connected with a code, without Server Link: the phone's half of home.py. Both sides
 *  prove they know the code together with the PC's certificate; after that only that exact
 *  certificate is accepted. */
class Paired(private val file: File) {
    private fun data() = Chats.read(file).orEmpty()

    fun home(): Home? {
        val d = data()
        val url = d["url"].asStr()
        val cert = d["cert"].asStr()
        val token = d["token"].asStr()
        if (url.isEmpty() || cert.isEmpty() || token.isEmpty()) return null
        return object : Home {
            override val id = "code"
            override val name = d["name"].asStr("Home PC")
            override val specs = d["specs"].asMap()
            override val headers = mapOf("Authorization" to "Bearer $token")
            override fun open(): Wire {
                val pin = Base64.getDecoder().decode(cert)
                try {
                    return dial(data()["url"].asStr(url), pin).first
                } catch (e: IOException) {
                    // its address may have changed: ask the network where it is now
                    val now = find().firstOrNull { it.id == sha(pin) }?.url
                    try { if (now != null) return dial(now, pin).first.also { Chats.write(file, data() + ("url" to now)) } } catch (e: IOException) { }
                    throw Problem("$name isn't answering. Check that it's on, that MCOS AI is open there, and that the phone is on the home Wi-Fi.")
                }
            }
        }
    }

    fun forget() { file.delete() }

    /** Connects with the code the home PC shows. Problem says why not. */
    fun connect(code: String, address: String, me: String) {
        val clean = code.uppercase().filter { it in 'A'..'Z' || it in '0'..'9' }
        if (clean.length != 10) throw Problem("The code has 10 letters and digits, like ABCDE-FGHJK.")
        val a = address.trim().removePrefix("https://").removePrefix("http://").trim('/')
        val places = if (a.isNotEmpty()) listOf("https://" + if (Regex(":\\d+$").containsMatchIn(a)) a else "$a:$PORT") else find().map { it.url }
        if (places.isEmpty()) throw Problem("Couldn't find your home PC. Is it on, is the phone on the same Wi-Fi, and is sharing switched on " +
            "there? You can also type its address.")
        var wrong = false
        for (url in places) {
            val got = try {
                val (w, cert) = dial(url, null)
                w.use {
                    val nonce = ByteArray(32).also { SecureRandom().nextBytes(it) }
                    val r = Http.send(w, "POST", "/pair", emptyMap(), Json.dumps(linkedMapOf(
                        "nonce" to Base64.getEncoder().encodeToString(nonce), "proof" to proof(clean, "guest", nonce, cert), "name" to me)).toByteArray())
                    if (r.status != 200) null else Json.obj(String(r.body.readBytes())).takeIf {
                        MessageDigest.isEqual(it["proof"].asStr().toByteArray(), proof(clean, "home", nonce, cert).toByteArray())
                    }?.let { it to cert }
                }
            } catch (e: IOException) { continue } catch (e: Json.Error) { continue }
            if (got == null) { wrong = true; continue }
            val (d, cert) = got
            Chats.write(file, linkedMapOf("url" to url, "name" to d["name"].asStr("Home PC").take(60), "token" to d["token"],
                "cert" to Base64.getEncoder().encodeToString(cert), "specs" to d["specs"].asMap()))
            return
        }
        throw Problem(if (wrong) "That code isn't right, or it's older than 10 minutes. Make a new one on the home PC."
            else "Couldn't reach your home PC. Is it on, and is sharing switched on there?")
    }

    class Found(val name: String, val url: String, val id: String)

    companion object {
        const val PORT = 11437

        fun sha(b: ByteArray) = MessageDigest.getInstance("SHA-256").digest(b).joinToString("") { "%02x".format(it) }

        private fun proof(code: String, side: String, nonce: ByteArray, cert: ByteArray): String {
            val key = SCrypt.generate(code.toByteArray(), nonce, 1 shl 14, 8, 1, 32)
            val mac = Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(key, "HmacSHA256")) }
            mac.update(side.toByteArray())
            return mac.doFinal(MessageDigest.getInstance("SHA-256").digest(cert)).joinToString("") { "%02x".format(it) }
        }

        /** TLS 1.3 to the home PC and its certificate; with a pin, only that one is accepted. */
        private fun dial(url: String, pin: ByteArray?): Pair<Wire, ByteArray> {
            val u = URI(url)
            var seen: ByteArray? = null
            val ctx = SSLContext.getInstance("TLSv1.3")
            ctx.init(null, arrayOf(object : X509TrustManager {
                override fun checkClientTrusted(c: Array<X509Certificate>, a: String) = throw CertificateException()
                override fun checkServerTrusted(c: Array<X509Certificate>, a: String) {
                    if (pin != null && !MessageDigest.isEqual(pin, c[0].encoded)) throw CertificateException("another computer")
                    seen = c[0].encoded  // (without a pin yet, the code proves it: see connect)
                }
                override fun getAcceptedIssuers() = arrayOf<X509Certificate>()
            }), null)
            val s = ctx.socketFactory.createSocket() as SSLSocket
            try {
                s.connect(InetSocketAddress(u.host, u.port), 5000)
                s.soTimeout = 15000
                s.enabledProtocols = arrayOf("TLSv1.3")
                s.startHandshake()
                s.soTimeout = 0  // (a first answer can take long: the AI is loaded)
                return Wire(s.inputStream, s.outputStream) { s.close() } to (seen ?: throw IOException("no certificate"))
            } catch (e: Exception) {
                s.close()
                throw if (e is IOException) e else IOException(e)
            }
        }

        /** Home PCs that answer on this network. */
        fun find(ms: Int = 2000, port: Int = PORT): List<Found> {
            val out = LinkedHashMap<String, Found>()
            try {
                DatagramSocket().use { s ->
                    s.broadcast = true
                    s.soTimeout = 300
                    val hello = "mcos-home-1?".toByteArray()
                    for (to in broadcasts()) try { s.send(DatagramPacket(hello, hello.size, to, port)) } catch (e: IOException) { }
                    val end = System.currentTimeMillis() + ms
                    val p = DatagramPacket(ByteArray(2048), 2048)
                    while (System.currentTimeMillis() < end) {
                        try {
                            p.length = 2048
                            s.receive(p)
                            val d = Json.obj(String(p.data, 0, p.length))
                            if (d["mcos"].asLong() == 1L) out.putIfAbsent(d["id"].asStr(),
                                Found(d["name"].asStr().take(60), "https://${p.address.hostAddress}:${d["port"].asLong()}", d["id"].asStr()))
                        } catch (e: SocketTimeoutException) { } catch (e: Json.Error) { }
                    }
                }
            } catch (e: IOException) { }
            return out.values.toList()
        }

        private fun broadcasts(): Set<InetAddress> = (listOf("255.255.255.255", "127.0.0.1").map { InetAddress.getByName(it) } + try {
            java.net.NetworkInterface.getNetworkInterfaces().toList().flatMap { it.interfaceAddresses }.mapNotNull { it.broadcast }
        } catch (e: Exception) { emptyList() }).toSet()
    }
}
