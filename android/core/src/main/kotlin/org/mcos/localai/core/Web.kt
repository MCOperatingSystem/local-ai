// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai.core

import java.io.IOException
import java.net.HttpURLConnection
import java.net.Inet6Address
import java.net.InetAddress
import java.net.URI
import java.net.URL
import java.net.URLDecoder
import java.net.URLEncoder

/** Searches the web and reads pages as plain text, like web.py on the computers. Only the search
 *  words and the page's address are sent. Addresses on the home network are never opened. */
class Web(private val get: (String, String?) -> Pair<String, String> = ::fetch) {
    fun run(call: Call): Pair<String, Boolean> = try {
        when (call.name) {
            "web_search" -> search(call.args["query"].asStr().trim()) to false
            "open_page" -> page(call.args["url"].asStr().trim(), call.args["page"].asDouble(1.0).toInt().coerceAtLeast(1)) to false
            else -> "There is no tool called ${call.name}." to true
        }
    } catch (e: Exception) {
        "That didn't work: ${e.message ?: e}" to true
    }

    private fun search(q: String): String {
        if (q.isEmpty()) throw IOException("the search was empty")
        val words = "q=" + URLEncoder.encode(q, "UTF-8")
        for ((url, post) in ENGINES) {
            val markup = try { if (post) get(url, words).second else get("$url?$words", null).second } catch (e: Exception) { continue }
            val found = results(markup)
            if (found.isNotEmpty()) return found.withIndex().joinToString("\n\n") { (i, r) -> "${i + 1}. ${r.title}\n${r.url}\n${r.about}" }
        }
        throw IOException("the search engines didn't answer. Is the phone online?")
    }

    private fun page(url: String, n: Int): String {
        if (!url.startsWith("http://") && !url.startsWith("https://")) throw IOException("only http(s) links can be opened")
        val (kind, body) = get(url, null)
        val html = "html" in kind || body.trimStart().startsWith("<")
        val title = if (html) clean(TITLE.find(body)?.groupValues?.get(1).orEmpty()) else ""
        val text = if (html) pageText(body) else body
        val pages = maxOf(1, (text.length + MAX - 1) / MAX)
        return "$title\n$url (page $n of $pages)\n\n" + text.drop((n - 1) * MAX).take(MAX).ifEmpty { "(no more text)" }
    }

    class Result(val title: String, val url: String, val about: String)

    companion object {
        const val MAX = 12000
        private val ENGINES = listOf("https://html.duckduckgo.com/html/" to true, "https://lite.duckduckgo.com/lite/" to true,
            "https://www.mojeek.com/search" to false)
        private val OWN = listOf("duckduckgo.com", "mojeek.com", "mojeek.co.uk")
        private val X = setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL)
        private val TITLE = Regex("<title[^>]*>(.*?)</title>", X)
        private val DROP = Regex("<!--.*?-->|<(script|style|noscript|svg|head|nav|footer|template)\\b.*?</\\1\\s*>", X)
        private val BLOCK = Regex("</?(p|div|br|li|tr|h[1-6]|pre|section|article|table|ul|ol|dt|dd|blockquote)\\b[^>]*>", X)
        private val TAG = Regex("<[^>]+>", X)
        private val LINK = Regex("<a\\b([^>]*)href=[\"']([^\"']+)[\"']([^>]*)>(.*?)</a>", X)
        private val SNIPPET = Regex("class=[\"'](?:result__snippet|result-snippet|s)[\"'][^>]*>(.*?)</(?:a|td|p)>", X)
        private val NAMED = mapOf("amp" to "&", "lt" to "<", "gt" to ">", "quot" to "\"", "apos" to "'", "nbsp" to " ",
            "ndash" to "–", "mdash" to "—", "hellip" to "…", "rsquo" to "’", "lsquo" to "‘", "rdquo" to "”", "ldquo" to "“",
            "euro" to "€", "pound" to "£", "deg" to "°", "copy" to "©", "eacute" to "é", "middot" to "·", "bull" to "•", "times" to "×")

        val TOOLS: List<Any> = listOf(
            tool("web_search", "Search the web. Returns titles, links and short texts. Use it for anything that may have " +
                "changed or that you aren't sure about.", "query", mapOf("query" to mapOf("type" to "string", "description" to "What to search for"))),
            tool("open_page", "Read a web page as plain text (a search result or any http(s) link).", "url",
                mapOf("url" to mapOf("type" to "string", "description" to "The address"),
                    "page" to mapOf("type" to "integer", "description" to "Part of a long page, from 1"))))

        internal fun tool(name: String, about: String, required: String?, props: Map<String, Any>) = mapOf("type" to "function",
            "function" to mapOf("name" to name, "description" to about,
                "parameters" to mapOf("type" to "object", "required" to listOfNotNull(required), "properties" to props)))

        fun unescape(s: String) = Regex("&(#x?[0-9a-fA-F]+|\\w+);").replace(s) { m ->
            val v = m.groupValues[1]
            try {
                if (v.startsWith("#x", true)) String(Character.toChars(v.substring(2).toInt(16)))
                else if (v.startsWith("#")) String(Character.toChars(v.substring(1).toInt()))
                else NAMED[v] ?: m.value
            } catch (e: IllegalArgumentException) { m.value }
        }

        private fun clean(markup: String) = unescape(TAG.replace(markup, "")).replace(Regex("\\s+"), " ").trim()

        fun pageText(markup: String): String =
            unescape(TAG.replace(BLOCK.replace(DROP.replace(markup, " "), "\n"), ""))
                .replace(Regex("[ \\t\\r\\u000c\\u00a0]+"), " ").replace(Regex("\\s*\\n\\s*\\n\\s*"), "\n\n").trim()

        fun results(markup: String, limit: Int = 8): List<Result> {
            val links = LINK.findAll(markup).toList()
            // (DuckDuckGo marks its results; elsewhere every link that leads outside counts)
            val marked = links.filter { "result__a" in it.value.substringBefore('>') || "result-link" in it.value.substringBefore('>') }
            val use = marked.ifEmpty { links }
            val out = LinkedHashMap<String, Result>()
            for ((i, m) in use.withIndex()) {
                val url = target(unescape(m.groupValues[2]))
                val host = try { URI(url).host.orEmpty().lowercase() } catch (e: Exception) { "" }
                val title = clean(m.groupValues[4])
                if (host.isEmpty() || "duckduckgo.com/y.js" in url || OWN.any { host.endsWith(it) } || title.length < 4 || url in out) continue
                val until = use.getOrNull(i + 1)?.range?.first ?: markup.length
                val about = SNIPPET.find(markup.substring(m.range.last, until))?.let { clean(it.groupValues[1]) }.orEmpty()
                out[url] = Result(title, url, about)
                if (out.size >= limit) break
            }
            return out.values.toList()
        }

        /** DuckDuckGo's links go through its own address; this is where they end. */
        private fun target(href: String): String {
            val real = Regex("[?&]uddg=([^&]+)").find(href)?.let { URLDecoder.decode(it.groupValues[1], "UTF-8") } ?: href
            return if (real.startsWith("//")) "https:$real" else real
        }

        /** On this phone or the home network (a router, a NAS…)? */
        fun atHome(a: InetAddress): Boolean {
            val b = a.address
            return a.isAnyLocalAddress || a.isLoopbackAddress || a.isLinkLocalAddress || a.isSiteLocalAddress || a.isMulticastAddress ||
                (b.size == 4 && b[0].toInt() == 100 && (b[1].toInt() and 0xC0) == 64) ||      // 100.64/10
                (b.size == 4 && b[0].toInt() == 0) ||
                (a is Inet6Address && ((b[0].toInt() and 0xFE) == 0xFC || a.isIPv4CompatibleAddress))
        }

        private fun fetch(address: String, post: String?): Pair<String, String> {
            var url = address
            var data = post
            repeat(6) {
                if (Knowledge.isWikipedia(url)) throw IOException(Knowledge.NOT_ONLINE)
                val u = URL(url)
                if (u.protocol != "http" && u.protocol != "https") throw IOException("only http(s) links can be opened")
                val host = u.host.trim('[', ']')
                if (InetAddress.getAllByName(host).any(::atHome)) throw IOException("addresses on the home network aren't opened")
                val c = u.openConnection() as HttpURLConnection
                try {
                    c.instanceFollowRedirects = false  // (each address is checked)
                    c.connectTimeout = 15000
                    c.readTimeout = 30000
                    c.setRequestProperty("User-Agent", "Mozilla/5.0 (Android; Mobile) mcos-local-ai")
                    c.setRequestProperty("Accept-Language", "en")
                    data?.let { c.doOutput = true; c.outputStream.use { o -> o.write(it.toByteArray()) } }
                    val status = c.responseCode
                    if (status in 300..399) {
                        url = URL(u, c.getHeaderField("Location") ?: throw IOException("it leads nowhere")).toString()
                        data = null
                        return@repeat
                    }
                    if (status >= 400) throw IOException("the site answered with error $status")
                    val kind = c.contentType.orEmpty()
                    if (!Regex("^$|text|json|xml|javascript").containsMatchIn(kind)) throw IOException("it isn't a page with text ($kind)")
                    val raw = c.inputStream.use { inp ->
                        val out = java.io.ByteArrayOutputStream()
                        val buf = ByteArray(65536)
                        while (out.size() < 3_000_000) { val n = inp.read(buf); if (n < 0) break; out.write(buf, 0, n) }
                        out.toByteArray()
                    }
                    val set = Regex("charset=\"?([\\w-]+)").find(kind)?.groupValues?.get(1) ?: "UTF-8"
                    return kind to String(raw, try { charset(set) } catch (e: Exception) { Charsets.UTF_8 })
                } finally {
                    c.disconnect()
                }
            }
            throw IOException("it sends you on and on")
        }
    }
}
