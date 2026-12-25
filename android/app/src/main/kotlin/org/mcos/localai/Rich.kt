// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.mcos.localai.core.Markdown

/** An AI's answer: headings, lists, tables, code and links. */
@Composable
fun Rich(md: String, modifier: Modifier = Modifier) {
    val blocks = remember(md) { Markdown.blocks(md) }
    SelectionContainer(modifier) {
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            for (b in blocks) when (b) {
                is Markdown.Text -> Text(styled(b.text))
                is Markdown.Heading -> Text(styled(b.text), Modifier.padding(top = 6.dp), fontWeight = FontWeight.SemiBold,
                    fontSize = when (b.level) { 1 -> 22.sp; 2 -> 20.sp; else -> 17.sp }, lineHeight = 28.sp)
                is Markdown.Item -> Row(Modifier.padding(start = (b.depth * 18).dp)) {
                    Text(b.mark, Modifier.widthIn(min = 22.dp).padding(end = 6.dp), color = c.soft)
                    Text(styled(b.text), Modifier.weight(1f))
                }
                is Markdown.Quote -> Row(Modifier.height(IntrinsicSize.Min)) {
                    Box(Modifier.width(3.dp).fillMaxHeight().background(c.line, RoundedCornerShape(2.dp)))
                    Text(styled(b.text), Modifier.padding(start = 12.dp), color = c.soft)
                }
                is Markdown.Code -> CodeBox(b)
                is Markdown.Table -> TableBox(b)
                Markdown.Line -> HorizontalDivider(color = c.line)
            }
        }
    }
}

@Composable
private fun CodeBox(b: Markdown.Code) {
    val clip = LocalClipboardManager.current
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(c.code).border(1.dp, c.line, RoundedCornerShape(12.dp))) {
        Row(Modifier.fillMaxWidth().padding(start = 14.dp), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(b.language, Modifier.padding(top = 12.dp), color = c.soft, fontSize = 13.sp, lineHeight = 18.sp)
            TextButton(onClick = { clip.setText(AnnotatedString(b.text)) }) { Text("Copy", color = c.soft, fontSize = 13.sp) }
        }
        Text(b.text, Modifier.horizontalScroll(rememberScrollState()).padding(start = 14.dp, end = 14.dp, bottom = 14.dp),
            fontFamily = FontFamily.Monospace, fontSize = 13.sp, lineHeight = 19.sp, softWrap = false)
    }
}

@Composable
private fun TableBox(b: Markdown.Table) {
    val columns = b.rows[0].size
    Row(Modifier.horizontalScroll(rememberScrollState()).clip(RoundedCornerShape(10.dp)).border(1.dp, c.line, RoundedCornerShape(10.dp))) {
        for (k in 0 until columns) {
            // (each column is as wide as its longest cell; a wide table scrolls)
            Column(Modifier.width(IntrinsicSize.Max)) {
                for ((n, r) in b.rows.withIndex()) {
                    if (n > 0) HorizontalDivider(color = c.line)
                    Text(styled(r[k]), Modifier.fillMaxWidth().then(if (n == 0) Modifier.background(c.side) else Modifier)
                        .padding(horizontal = 12.dp, vertical = 8.dp), fontWeight = if (n == 0) FontWeight.SemiBold else null,
                        fontSize = 14.sp, lineHeight = 20.sp, maxLines = 1)
                }
            }
        }
    }
}

@Composable
private fun styled(text: String): AnnotatedString {
    val k = c
    return remember(text, k) {
        buildAnnotatedString {
            for (p in Markdown.pieces(text)) {
                val style = SpanStyle(
                    fontWeight = if (p.bold) FontWeight.Bold else null, fontStyle = if (p.italic) FontStyle.Italic else null,
                    textDecoration = if (p.strike) TextDecoration.LineThrough else null,
                    fontFamily = if (p.code) FontFamily.Monospace else null, background = if (p.code) k.code else androidx.compose.ui.graphics.Color.Unspecified)
                // only websites and mail: an answer must not be able to start anything else
                val link = p.link?.takeIf { Regex("^(https?://|mailto:)", RegexOption.IGNORE_CASE).containsMatchIn(it) }
                if (link == null) withStyle(style) { append(p.text) }
                else withLink(LinkAnnotation.Url(link, TextLinkStyles(SpanStyle(color = k.accent, textDecoration = TextDecoration.Underline)))) {
                    withStyle(style) { append(p.text) }
                }
            }
        }
    }
}
