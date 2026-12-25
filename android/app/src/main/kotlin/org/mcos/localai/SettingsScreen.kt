// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Check
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

@Composable
fun SettingsScreen(m: Mcos, back: () -> Unit, connect: () -> Unit) {
    val context = LocalContext.current
    val homes = (m.place as? Place.Found)?.homes.orEmpty()
    Column(Modifier.fillMaxSize().systemBarsPadding()) {
        Row(Modifier.padding(4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = back) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = c.text) }
            Text("Settings", Modifier.padding(start = 8.dp), fontFamily = FontFamily.Serif, fontSize = 24.sp)
        }
        Column(Modifier.verticalScroll(rememberScrollState()).padding(horizontal = 16.dp)) {
            Card("AI at home") {
                if (homes.isEmpty()) Text("Not connected right now.", Modifier.padding(horizontal = 16.dp, vertical = 8.dp), color = c.soft)
                for (h in homes) Row(Modifier.fillMaxWidth().clickable { m.use(h) }.padding(horizontal = 16.dp, vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(h.name)
                        Text(if (h.id == m.home?.id && m.trouble.isNotEmpty()) "Not answering" else if (h.id == "code") "Connected with a code" else "Through Server Link",
                            color = c.soft, fontSize = 14.sp, lineHeight = 20.sp)
                    }
                    if (h.id == "code") TextButton(onClick = { m.unpair() }) { Text("Disconnect") }
                    if (h.id == m.home?.id) Icon(Icons.Default.Check, "In use", tint = c.accent)
                }
                if (!m.ready) TextButton(onClick = connect, Modifier.padding(horizontal = 4.dp)) { Text("Connect") }
            }
            Card("About") {
                val version = try { context.packageManager.getPackageInfo(context.packageName, 0).versionName } catch (e: Exception) { null }
                Text("MCOS AI ${version.orEmpty()}", Modifier.padding(horizontal = 16.dp, vertical = 8.dp))
                Text("Your chats are saved on this phone. The AI runs on your own PC; only web searches and pages it opens go to the internet.",
                    Modifier.padding(horizontal = 16.dp), color = c.soft, fontSize = 14.sp, lineHeight = 20.sp)
                TextButton(onClick = { openLink(context, "https://github.com/MCOperatingSystem/local-ai") }, Modifier.padding(horizontal = 4.dp)) { Text("Source code") }
            }
        }
    }
}

@Composable
private fun Card(title: String, content: @Composable ColumnScope.() -> Unit) {
    val shape = RoundedCornerShape(18.dp)
    Column(Modifier.fillMaxWidth().padding(vertical = 8.dp).clip(shape).background(c.card).border(1.dp, c.line, shape).padding(vertical = 8.dp)) {
        Text(title, Modifier.padding(horizontal = 16.dp, vertical = 6.dp), fontWeight = FontWeight.SemiBold)
        content()
    }
}
