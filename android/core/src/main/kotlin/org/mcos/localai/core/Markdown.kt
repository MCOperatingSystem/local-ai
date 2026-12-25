// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai.core

/** The Markdown AIs write, as blocks and styled pieces of text. Anything unfinished (an answer
 *  that's still being written) reads as plain text. */
object Markdown {
    sealed interface Block
    data class Text(val text: String) : Block
    data class Heading(val level: Int, val text: String) : Block
    data class Item(val depth: Int, val mark: String, val text: String) : Block
    data class Quote(val text: String) : Block
    data class Code(val language: String, val text: String) : Block
    data class Table(val rows: List<List<String>>) : Block
    data object Line : Block

    data class Piece(val text: String, val bold: Boolean = false, val italic: Boolean = false, val code: Boolean = false,
                     val strike: Boolean = false, val link: String? = null)

    private val fence = Regex("^\\s*(```+|~~~+)\\s*([\\w+#.-]*).*$")
    private val heading = Regex("^(#{1,6})\\s+(.*?)\\s*#*$")
    private val item = Regex("^(\\s*)([-*+•]|\\d{1,3}[.)])\\s+(.*)$")
    private val rule = Regex("^\\s*([-*_])(\\s*\\1){2,}\\s*$")
    private val divider = Regex("^\\s*\\|?\\s*:?-+:?\\s*(\\|\\s*:?-+:?\\s*)*\\|?\\s*$")

    fun blocks(md: String): List<Block> {
        val lines = md.replace("\r\n", "\n").split("\n")
        val out = ArrayList<Block>()
        val para = ArrayList<String>()
        fun flush() {
            if (para.isNotEmpty()) out += Text(para.joinToString("\n") { it.trim() })
            para.clear()
        }
        var i = 0
        while (i < lines.size) {
            val l = lines[i]
            val f = fence.find(l)
            val h = heading.find(l)
            val it = item.find(l)
            when {
                f != null -> {
                    flush()
                    val end = f.groupValues[1]
                    val indent = l.length - l.trimStart().length
                    val code = ArrayList<String>()
                    i++
                    while (i < lines.size && !(lines[i].trim().startsWith(end) && lines[i].trim().all { c -> c == end[0] })) {
                        val c = lines[i++]
                        code += c.drop(minOf(indent, c.length - c.trimStart().length))
                    }
                    out += Code(f.groupValues[2], code.joinToString("\n"))
                }
                l.isBlank() -> flush()
                h != null -> { flush(); out += Heading(h.groupValues[1].length, h.groupValues[2]) }
                rule.matches(l) -> { flush(); out += Line }
                it != null -> {
                    flush()
                    val mark = it.groupValues[2]
                    out += Item(it.groupValues[1].replace("\t", "    ").length / 2, if (mark[0].isDigit()) mark else "•", it.groupValues[3])
                }
                l.trimStart().startsWith(">") -> {
                    flush()
                    val t = l.trimStart().drop(1).trim()
                    val last = out.lastOrNull()
                    if (last is Quote && lines[i - 1].trimStart().startsWith(">")) out[out.lastIndex] = Quote(last.text + "\n" + t) else out += Quote(t)
                }
                "|" in l && i + 1 < lines.size && "-" in lines[i + 1] && "|" in lines[i + 1] && divider.matches(lines[i + 1]) -> {
                    flush()
                    val rows = arrayListOf(cells(l))
                    i += 2
                    while (i < lines.size && "|" in lines[i]) rows += cells(lines[i++])
                    i--
                    val n = rows[0].size
                    out += Table(rows.map { r -> List(n) { k -> r.getOrElse(k) { "" } } })
                }
                // the rest of a list item's text
                l.startsWith("  ") && para.isEmpty() && out.lastOrNull() is Item && lines[i - 1].isNotBlank() ->
                    (out.last() as Item).let { last -> out[out.lastIndex] = last.copy(text = last.text + "\n" + l.trim()) }
                else -> para += l
            }
            i++
        }
        flush()
        return out
    }

    private fun cells(l: String) = l.trim().removePrefix("|").removeSuffix("|").split(Regex("(?<!\\\\)\\|")).map { it.trim().replace("\\|", "|") }

    private val span = Regex("(`+)(.+?)\\1" +                                  // 1, 2 code
        "|!?\\[([^\\]\\n]+)]\\(\\s*<?((?:[^()\\s]|\\([^()\\s]*\\))+)>?(?:\\s+\"[^\"]*\")?\\s*\\)" +   // 3, 4 link
        "|(\\*\\*|__)(?=\\S)(.+?)(?<=\\S)\\5(?!\\*)" +                                // 5, 6 bold
        "|~~(?=\\S)(.+?)~~" +                                                  // 7 struck out
        "|\\*(?=[^\\s*])(.+?)(?<=[^\\s*])\\*(?!\\*)" +                         // 8 italic
        "|(?<!\\w)_(?=[^\\s_])(.+?)(?<=[^\\s_])_(?!\\w)" +                     // 9 italic
        "|(https?://[^\\s<>\"]*[^\\s<>\".,;:!?)\\]'])" +                       // 10 bare link
        "|\\\\([\\\\`*_{}\\[\\]()#+.!|~>-])",                                  // 11 escaped
        RegexOption.DOT_MATCHES_ALL)

    fun pieces(text: String, base: Piece = Piece("")): List<Piece> {
        val out = ArrayList<Piece>()
        var at = 0
        fun add(p: Piece) { if (p.text.isNotEmpty()) out += p }
        for (m in span.findAll(text)) {
            add(base.copy(text = text.substring(at, m.range.first)))
            at = m.range.last + 1
            val g = m.groups
            when {
                g[2] != null -> add(base.copy(text = g[2]!!.value.trim(), code = true))
                g[4] != null -> out += pieces(g[3]!!.value, base.copy(link = g[4]!!.value))
                g[6] != null -> out += pieces(g[6]!!.value, base.copy(bold = true))
                g[7] != null -> out += pieces(g[7]!!.value, base.copy(strike = true))
                g[8] != null -> out += pieces(g[8]!!.value, base.copy(italic = true))
                g[9] != null -> out += pieces(g[9]!!.value, base.copy(italic = true))
                g[10] != null -> add(base.copy(text = g[10]!!.value, link = base.link ?: g[10]!!.value))
                else -> add(base.copy(text = g[11]!!.value))
            }
        }
        add(base.copy(text = text.substring(at)))
        return out
    }
}
