// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.mcos.localai.core.Entry

/** The panel from the left: new chat, search, the chats, settings. */
@Composable
fun Side(m: Mcos, close: () -> Unit, settings: () -> Unit) {
    var words by remember { mutableStateOf("") }
    var naming by remember { mutableStateOf<Entry?>(null) }
    var deleting by remember { mutableStateOf<Entry?>(null) }
    val shown = remember(words, m.entries) { if (words.isBlank()) m.entries else m.find(words) }
    Column(Modifier.width(312.dp).fillMaxHeight().background(c.side).systemBarsPadding().padding(horizontal = 12.dp)) {
        Text("MCOS AI", Modifier.padding(start = 12.dp, top = 16.dp, bottom = 12.dp), color = c.accent, fontFamily = FontFamily.Serif,
            fontWeight = FontWeight.Bold, fontSize = 26.sp, lineHeight = 32.sp)
        Line(Icons.Default.Add, "New chat") { m.newChat(); close() }
        val shape = RoundedCornerShape(12.dp)
        Row(Modifier.fillMaxWidth().padding(vertical = 8.dp).clip(shape).background(c.card).border(1.dp, c.line, shape).padding(12.dp),
            verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Default.Search, null, Modifier.size(20.dp), tint = c.soft)
            BasicTextField(words, { words = it }, Modifier.weight(1f).padding(start = 10.dp), singleLine = true,
                textStyle = TextStyle(color = c.text, fontSize = 16.sp), cursorBrush = SolidColor(c.accent),
                decorationBox = { inner -> Box { if (words.isEmpty()) Text("Search chats", color = c.soft); inner() } })
        }
        Text(if (words.isBlank()) "Recents" else if (shown.isEmpty()) "Nothing found" else "Found", Modifier.padding(start = 12.dp, top = 8.dp, bottom = 4.dp), color = c.soft, fontSize = 13.sp)
        LazyColumn(Modifier.weight(1f)) {
            items(shown, key = { it.id }) { e -> One(m, e, { m.open(e.id); close() }, { naming = e }, { deleting = e }) }
        }
        Line(Icons.Default.Settings, "Settings", settings)
    }
    naming?.let { e ->
        var name by remember(e) { mutableStateOf(e.title) }
        AlertDialog(onDismissRequest = { naming = null }, title = { Text("Rename chat") },
            text = { OutlinedTextField(name, { name = it.take(100) }, singleLine = true) },
            confirmButton = { TextButton(onClick = { m.rename(e.id, name); naming = null }) { Text("Save") } },
            dismissButton = { TextButton(onClick = { naming = null }) { Text("Cancel") } })
    }
    deleting?.let { e ->
        AlertDialog(onDismissRequest = { deleting = null }, title = { Text("Delete this chat?") }, text = { Text("\"${e.title}\" will be gone for good.") },
            confirmButton = { TextButton(onClick = { m.delete(e.id); deleting = null }) { Text("Delete", color = c.bad) } },
            dismissButton = { TextButton(onClick = { deleting = null }) { Text("Cancel") } })
    }
}

@Composable
private fun Line(icon: ImageVector, text: String, act: () -> Unit) =
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).clickable(onClick = act).padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, null, Modifier.size(22.dp), tint = c.text)
        Text(text, Modifier.padding(start = 12.dp))
    }

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun One(m: Mcos, e: Entry, open: () -> Unit, rename: () -> Unit, delete: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    val here = e.id == m.chat.id
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(if (here) c.bubble else c.side)
        .combinedClickable(onLongClick = { menu = true }, onClick = open).padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(e.title, Modifier.weight(1f).padding(vertical = 12.dp), maxLines = 1, overflow = TextOverflow.Ellipsis)
        Box {
            IconButton(onClick = { menu = true }) { Icon(Icons.Default.MoreVert, "More", Modifier.size(20.dp), tint = c.soft) }
            DropdownMenu(menu, { menu = false }) {
                DropdownMenuItem({ Text("Rename") }, { menu = false; rename() })
                DropdownMenuItem({ Text("Delete", color = c.bad) }, { menu = false; delete() })
            }
        }
    }
}
