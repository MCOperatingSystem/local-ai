// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai

import android.graphics.BitmapFactory
import android.util.Base64
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowForward
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.Menu
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.mcos.localai.core.Attached
import org.mcos.localai.core.Call
import org.mcos.localai.core.Msg
import org.mcos.localai.core.asStr
import kotlinx.coroutines.delay
import java.util.Calendar

@Composable
fun ChatScreen(m: Mcos, menu: () -> Unit, fix: () -> Unit) {
    var box by rememberSaveable(stateSaver = TextFieldValue.Saver) { mutableStateOf(TextFieldValue("")) }
    val focus = remember { FocusRequester() }
    var picking by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxSize().systemBarsPadding().imePadding()) {
        Row(Modifier.fillMaxWidth().padding(4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = menu) { Icon(Icons.Default.Menu, "Your chats", tint = c.text) }
            Box(Modifier.weight(1f), contentAlignment = Alignment.Center) {
                Row(Modifier.clip(CircleShape).clickable(enabled = m.model != null) { picking = true }.padding(horizontal = 14.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    Text(m.model?.name ?: "MCOS AI", fontWeight = FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    if (m.model != null) Icon(Icons.Default.KeyboardArrowDown, "Pick another AI", Modifier.size(20.dp), tint = c.soft)
                }
            }
            IconButton(onClick = { m.newChat() }, enabled = m.chat.messages.isNotEmpty()) {
                Icon(Icons.Default.Add, "New chat", tint = if (m.chat.messages.isEmpty()) c.line else c.text)
            }
        }
        Box(Modifier.weight(1f).fillMaxWidth()) {
            if (m.chat.messages.isEmpty()) Welcome { start -> box = TextFieldValue(start, TextRange(start.length)); focus.requestFocus() }
            else Conversation(m)
        }
        if (!m.ready && !m.busy) Trouble(m, fix)
        Composer(m, box, { box = it; if (it.text.isNotBlank()) m.warm() }, focus)
    }
    if (picking) ModelSheet(m) { picking = false }
}

@Composable
private fun Welcome(begin: (String) -> Unit) {
    val hour = remember { Calendar.getInstance().get(Calendar.HOUR_OF_DAY) }
    Column(Modifier.fillMaxSize().padding(horizontal = 24.dp), Arrangement.Center, Alignment.CenterHorizontally) {
        Text(when (hour) { in 5..11 -> "Good morning"; in 12..17 -> "Good afternoon"; else -> "Good evening" },
            fontFamily = FontFamily.Serif, fontSize = 32.sp, lineHeight = 40.sp)
        Text("What can I help with?", Modifier.padding(top = 6.dp, bottom = 24.dp), color = c.soft)
        Row(Modifier.horizontalScroll(rememberScrollState()), Arrangement.spacedBy(8.dp)) {
            for ((name, start) in listOf("Write" to "Help me write ", "Learn" to "Explain in simple words: ", "Look up" to "Search the web for ", "Ideas" to "Give me ideas for "))
                Text(name, Modifier.clip(RoundedCornerShape(12.dp)).background(c.card).border(1.dp, c.line, RoundedCornerShape(12.dp))
                    .clickable { begin(start) }.padding(horizontal = 14.dp, vertical = 10.dp), fontSize = 15.sp)
        }
    }
}

@Composable
private fun Trouble(m: Mcos, fix: () -> Unit) {
    val text = when {
        m.trouble.isNotEmpty() -> m.trouble
        m.place == null || (m.home != null && m.models == null) -> return  // (still looking)
        else -> "The AI on your home network can't be found right now."
    }
    Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp).clip(RoundedCornerShape(14.dp)).background(c.bubble).padding(start = 14.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Text(text, Modifier.weight(1f).padding(vertical = 10.dp), fontSize = 14.sp, lineHeight = 20.sp)
        TextButton(onClick = fix) { Text("Connect") }
    }
}

// --- the conversation -----------------------------------------------------------------------------

@Composable
private fun Conversation(m: Mcos) {
    val list = rememberLazyListState()
    val all = m.chat.messages
    LaunchedEffect(m.chat.id, all.count { it.role == "user" }) { list.scrollToItem(0) }
    // upside down, so it stays at the newest line by itself while an answer grows
    LazyColumn(Modifier.fillMaxSize(), list, reverseLayout = true, verticalArrangement = Arrangement.Top) {
        item("end") {
            Column(Modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, bottom = 12.dp)) {
                if (m.busy) {
                    if (m.writing.isNotEmpty()) Rich(m.writing)
                    else Row(Modifier.padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(Modifier.size(16.dp), color = c.accent, strokeWidth = 2.dp)
                        var long by remember { mutableStateOf(false) }
                        LaunchedEffect(m.waking, m.working) { long = false; delay(20_000); long = true }
                        Text(m.working?.let { doing(it) } ?: when {
                            m.waking -> "Starting ${m.model?.name ?: "the AI"} on ${m.home?.name ?: "your PC"}. The first answer can take a minute or two."
                            long -> "Still thinking. " + if (m.models.orEmpty().any { it.speed > (m.model?.speed ?: 5) })
                                "Tap the name at the top to pick a faster AI." else "Hard questions take longer."
                            else -> "Thinking…"
                        }, Modifier.padding(start = 10.dp), color = c.soft, fontSize = 15.sp)
                    }
                } else {
                    if (m.problem.isNotEmpty()) Text(m.problem, color = c.bad, fontSize = 15.sp)
                    Actions(m)
                }
            }
        }
        itemsIndexed(all.asReversed(), key = { i, _ -> all.size - i }) { i, msg ->
            val at = all.size - 1 - i
            Box(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 5.dp)) {
                when (msg.role) {
                    "user" -> Said(msg)
                    "assistant" -> if (msg.text.isNotBlank()) Rich(msg.text)
                    // its call is the one at the same place after the last answer
                    else -> {
                        val from = (at downTo 0).first { it == 0 || all[it].role == "assistant" }
                        Done(all[from].calls.getOrNull(at - from - 1), msg)
                    }
                }
            }
        }
    }
}

@Composable
private fun Said(m: Msg) = Column(Modifier.fillMaxWidth().padding(vertical = 6.dp), horizontalAlignment = Alignment.End) {
    Files(m.files, null)
    if (m.text.isNotEmpty()) SelectionContainer {
        Text(m.text, Modifier.widthIn(max = 320.dp).clip(RoundedCornerShape(18.dp)).background(c.bubble).padding(horizontal = 16.dp, vertical = 10.dp))
    }
}

private fun doing(call: Call) = when (call.name) {
    "web_search" -> "Searching the web: ${call.args["query"].asStr()}"
    "wikipedia" -> "Reading offline Wikipedia: ${call.args["query"].asStr()}"
    "country_facts" -> "Looking up countries"
    else -> "Reading ${site(call)}"
}

private fun site(call: Call) = try { java.net.URI(call.args["url"].asStr()).host.removePrefix("www.") } catch (e: Exception) { "a page" }

@Composable
private fun Done(call: Call?, result: Msg) {
    val text = when {
        call == null -> "Used the web"
        call.name == "web_search" -> "Searched the web: ${call.args["query"].asStr()}"
        call.name == "wikipedia" -> "Read offline Wikipedia: ${call.args["query"].asStr()}"
        call.name == "country_facts" -> "Looked up countries"
        else -> "Read ${site(call)}"
    }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Icon(if (result.bad) Icons.Default.Close else Icons.Default.Search, if (result.bad) "Didn't work" else null, Modifier.size(16.dp), tint = c.soft)
        Text(text, Modifier.padding(start = 8.dp), color = c.soft, fontSize = 14.sp, lineHeight = 20.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
private fun Actions(m: Mcos) {
    val clip = LocalClipboardManager.current
    val last = m.chat.messages.lastOrNull() ?: return
    Row(Modifier.padding(top = 2.dp)) {
        if (last.role == "assistant" && last.text.isNotBlank())
            TextButton(onClick = { clip.setText(AnnotatedString(last.text)) }) { Text("Copy", color = c.soft, fontSize = 14.sp) }
        TextButton(onClick = { m.retry() }, enabled = m.ready) { Text("Try again", color = c.soft, fontSize = 14.sp) }
    }
}

@Composable
private fun Files(files: List<Attached>, remove: ((Attached) -> Unit)?) {
    if (files.isEmpty()) return
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(bottom = 8.dp), Arrangement.spacedBy(8.dp)) {
        for (f in files) Box {
            val shape = RoundedCornerShape(12.dp)
            val pic = remember(f) { if (!f.picture) null else Base64.decode(f.data, 0).let { BitmapFactory.decodeByteArray(it, 0, it.size) }?.asImageBitmap() }
            if (pic != null) Image(pic, f.name, Modifier.size(if (remove == null) 140.dp else 72.dp).clip(shape), contentScale = ContentScale.Crop)
            else Text(f.name, Modifier.widthIn(max = 200.dp).clip(shape).background(c.side).border(1.dp, c.line, shape)
                .padding(start = 12.dp, end = if (remove == null) 12.dp else 36.dp, top = 12.dp, bottom = 12.dp), fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (remove != null) Box(Modifier.align(Alignment.TopEnd).padding(4.dp).size(24.dp).clip(CircleShape).background(c.text).clickable { remove(f) }, Alignment.Center) {
                Icon(Icons.Default.Close, "Remove ${f.name}", Modifier.size(16.dp), tint = c.bg)
            }
        }
    }
}

// --- writing a message ----------------------------------------------------------------------------

@Composable
private fun Composer(m: Mcos, box: TextFieldValue, change: (TextFieldValue) -> Unit, focus: FocusRequester) {
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { if (it.isNotEmpty()) m.add(it) }
    val shape = RoundedCornerShape(24.dp)
    Column(Modifier.fillMaxWidth().padding(start = 12.dp, end = 12.dp, top = 6.dp)) {
        Column(Modifier.fillMaxWidth().clip(shape).background(c.card).border(1.dp, c.line, shape).padding(8.dp)) {
            Waiting(m) { at ->
                val w = m.waiting.removeAt(at)
                val text = listOf(w.text, box.text).filter { it.isNotEmpty() }.joinToString("\n")
                m.adding.addAll(0, w.files)
                change(TextFieldValue(text, TextRange(text.length)))
                focus.requestFocus()
            }
            if (m.adding.isNotEmpty()) Box(Modifier.padding(start = 6.dp, top = 6.dp)) { Files(m.adding) { m.adding.remove(it) } }
            BasicTextField(box, change, Modifier.fillMaxWidth().heightIn(min = 40.dp, max = 160.dp).padding(horizontal = 10.dp, vertical = 8.dp).focusRequester(focus),
                textStyle = TextStyle(color = c.text, fontSize = 16.sp, lineHeight = 24.sp), cursorBrush = SolidColor(c.accent),
                keyboardOptions = KeyboardOptions(KeyboardCapitalization.Sentences),
                decorationBox = { inner -> Box { if (box.text.isEmpty()) Text("Ask MCOS AI anything", color = c.soft); inner() } })
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = { pick.launch(arrayOf("*/*")) }) { Icon(Icons.Default.Add, "Add pictures or text files", tint = c.soft) }
                Spacer(Modifier.weight(1f))
                val some = box.text.isNotBlank() || m.adding.isNotEmpty()
                val can = some && (m.busy || m.ready)
                if (m.busy) Box(Modifier.size(40.dp).clip(CircleShape).background(c.accent).clickable { m.stop() }, Alignment.Center) {
                    Box(Modifier.size(14.dp).clip(RoundedCornerShape(3.dp)).background(c.on).semantics { contentDescription = "Stop" })
                }
                if (some || !m.busy) Box(Modifier.padding(start = 8.dp).size(40.dp).clip(CircleShape).background(if (can) c.accent else c.bubble).clickable(can) {
                    m.send(box.text); change(TextFieldValue(""))
                }, Alignment.Center) {
                    Icon(Icons.AutoMirrored.Filled.ArrowForward, "Send", Modifier.size(22.dp).rotate(-90f), tint = if (can) c.on else c.soft)
                }
            }
        }
        Text(m.home?.let { "Runs on ${it.name}. AI can make mistakes." } ?: "AI can make mistakes.",
            Modifier.fillMaxWidth().padding(vertical = 6.dp), color = c.soft, fontSize = 12.sp, lineHeight = 16.sp, textAlign = TextAlign.Center)
    }
}

/** What was sent while the AI was still busy. A tap on one takes it back to change it. */
@Composable
private fun Waiting(m: Mcos, change: (Int) -> Unit) {
    if (m.waiting.isEmpty()) return
    Column(Modifier.fillMaxWidth().heightIn(max = 150.dp).verticalScroll(rememberScrollState())) {
        m.waiting.forEachIndexed { at, w ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(w.text.ifEmpty { w.files.joinToString { it.name } }, Modifier.weight(1f).clickable(onClickLabel = "Change it") { change(at) }
                    .padding(horizontal = 10.dp, vertical = 12.dp), color = c.soft, fontSize = 15.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                TextButton(onClick = { m.sendNow(at) }, enabled = m.ready) { Text("Send now", fontSize = 14.sp) }
                IconButton(onClick = { m.waiting.removeAt(at) }) { Icon(Icons.Default.Close, "Don't send it", Modifier.size(18.dp), tint = c.soft) }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ModelSheet(m: Mcos, close: () -> Unit) = ModalBottomSheet(onDismissRequest = close, containerColor = c.card) { ModelList(m, close) }

@Composable
internal fun ModelList(m: Mcos, close: () -> Unit) {
    LazyColumn(Modifier.navigationBarsPadding()) {
        item { Text("Pick an AI", Modifier.padding(start = 24.dp, bottom = 6.dp), fontFamily = FontFamily.Serif, fontSize = 22.sp, lineHeight = 30.sp) }
        itemsIndexed(m.models.orEmpty()) { _, x ->
            Row(Modifier.fillMaxWidth().clickable { m.use(x); close() }.padding(horizontal = 24.dp, vertical = 14.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(x.name, Modifier.weight(1f, false), fontWeight = FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        if (x.best.isNotEmpty()) Text(x.best, Modifier.padding(start = 10.dp).clip(CircleShape).background(c.bubble)
                            .padding(horizontal = 9.dp, vertical = 2.dp), color = c.accent, fontSize = 12.sp, lineHeight = 16.sp)
                    }
                    if (x.speed > 0 || x.smart > 0) Row(Modifier.padding(vertical = 5.dp), Arrangement.spacedBy(20.dp)) {
                        if (x.speed > 0) Rating("Speed", x.speed)
                        if (x.smart > 0) Rating("Smart", x.smart)
                    }
                    if (x.about.isNotEmpty()) Text(x.about, color = c.soft, fontSize = 14.sp, lineHeight = 20.sp)
                }
                if (x.tag == m.model?.tag) Icon(Icons.Default.Check, "In use", Modifier.padding(start = 12.dp), tint = c.accent)
            }
        }
    }
}

/** "Speed" or "Smart" with 1 to 5 filled dots. */
@Composable
private fun Rating(name: String, dots: Int) = Row(Modifier.clearAndSetSemantics { contentDescription = "$name: $dots of 5" },
    Arrangement.spacedBy(4.dp), Alignment.CenterVertically) {
    Text(name, Modifier.padding(end = 3.dp), fontSize = 13.sp, lineHeight = 18.sp)
    repeat(5) { Box(Modifier.size(9.dp).clip(CircleShape).background(if (it < dots) c.accent else c.line)) }
}
