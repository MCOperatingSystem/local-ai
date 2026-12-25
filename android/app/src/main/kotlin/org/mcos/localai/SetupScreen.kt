// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Check
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.mcos.localai.core.Models

fun openLink(context: Context, url: String) = try {
    context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
} catch (e: ActivityNotFoundException) { }

private fun openServerLink(context: Context) {
    val i = context.packageManager.getLaunchIntentForPackage(HomeNetwork.SERVER_LINK)
    if (i != null) context.startActivity(i) else openLink(context, HomeNetwork.DOWNLOAD)
}

/** Connecting to the AI at home: one thing to do at a time, and it goes on by itself once that's done. */
@Composable
fun SetupScreen(m: Mcos, back: (() -> Unit)?) {
    var code by rememberSaveable { mutableStateOf(false) }
    Column(Modifier.fillMaxSize().systemBarsPadding().imePadding()) {
        if (back != null || code) IconButton(onClick = { if (code) code = false else back?.invoke() }, Modifier.padding(4.dp)) {
            Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = c.text)
        }
        Column(Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 28.dp), Arrangement.Center) {
            Text("MCOS AI", color = c.accent, fontFamily = FontFamily.Serif, fontWeight = FontWeight.Bold, fontSize = 24.sp)
            if (code) CodeForm(m) { code = false } else Steps(m)
        }
        if (!code && m.home == null) TextButton(onClick = { code = true }, Modifier.align(Alignment.CenterHorizontally).padding(bottom = 12.dp)) {
            Text("Connect with a code instead", color = c.soft)
        }
    }
}

@Composable
private fun Title(text: String, about: String) {
    Text(text, Modifier.padding(top = 10.dp, bottom = 10.dp), fontFamily = FontFamily.Serif, fontSize = 30.sp, lineHeight = 38.sp)
    Text(about, Modifier.padding(bottom = 24.dp), color = c.soft)
}

@Composable
private fun Do(text: String, enabled: Boolean = true, act: () -> Unit) =
    Button(onClick = act, Modifier.fillMaxWidth().height(52.dp), enabled = enabled, shape = RoundedCornerShape(16.dp)) { Text(text, fontSize = 16.sp) }

@Composable
private fun ColumnScope.Steps(m: Mcos) {
    val context = LocalContext.current
    val allow = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { if (it.resultCode == Activity.RESULT_OK) m.look() }
    val home = m.home
    when (val p = m.place) {
        null -> { Title("Looking for your AI…", "One moment."); CircularProgressIndicator(Modifier.size(28.dp), color = c.accent) }
        Place.NoServerLink, Place.OldServerLink, Place.NoNetwork, Place.NeedsYes -> {
            Title("Use the AI on your home PC", "A phone is too small to run an AI like this, so your PC does the thinking and your chats stay in your home.")
            val at = when (p) { Place.NoServerLink, Place.OldServerLink -> 0; Place.NoNetwork -> 1; else -> 2 }
            Step(1, if (p == Place.OldServerLink) "Update Server Link on this phone" else "Get Server Link on this phone", at)
            Step(2, "Join your home network in it", at)
            Step(3, "Allow MCOS AI to use its AI", at)
            Spacer(Modifier.height(20.dp))
            when (p) {
                Place.NoServerLink -> Do("Get Server Link") { openLink(context, HomeNetwork.DOWNLOAD) }
                Place.OldServerLink -> Do("Update Server Link") { openLink(context, HomeNetwork.DOWNLOAD) }
                Place.NoNetwork -> Do("Open Server Link") { openServerLink(context) }
                else -> Do("Allow") { try { allow.launch(HomeNetwork.ALLOW) } catch (e: ActivityNotFoundException) { openServerLink(context) } }
            }
        }
        is Place.NoAi -> {
            Title(if (p.why.isEmpty()) "Turn on the AI on your PC" else "Almost there", p.why.ifEmpty { "This phone is in your home network. Now one of your PCs has to share its AI." })
            if (p.why.isEmpty()) {
                Step(1, "Open Server Link on the PC with the best graphics card", 0)
                Step(2, "Click Turn on next to Connected AI", 0)
            }
            Waiting("This goes on by itself once it's ready.")
        }
        is Place.Found -> {
            val pick = remember(home?.id, home?.specs) { home?.let { Models.pick(it.specs) } }
            val part = m.download
            when {
                m.trouble.isNotEmpty() -> { Title("Can't reach ${home?.name}", m.trouble); Waiting("Trying again by itself.") }
                m.models == null || home == null -> { Title("Looking for your AI…", "Asking ${home?.name ?: "your PC"}."); CircularProgressIndicator(Modifier.size(28.dp), color = c.accent) }
                part != null -> {
                    Title("Downloading AI model", "${home.name} is downloading it. Keep this screen open.")
                    LinearProgressIndicator({ part }, Modifier.fillMaxWidth(), color = c.accent, trackColor = c.bubble)
                    Row(Modifier.fillMaxWidth().padding(top = 4.dp), Arrangement.SpaceBetween, Alignment.CenterVertically) {
                        Text("${(part * 100).toInt()}%", color = c.soft)
                        TextButton(onClick = { m.stopDownload() }) { Text("Cancel") }
                    }
                }
                pick != null -> {
                    Title("${home.name} needs an AI", "It's shared, but it has no AI model yet. The best one that runs well there is %.1f GB.".format(pick.size / 1e9))
                    if (m.problem.isNotEmpty()) Text(m.problem, Modifier.padding(bottom = 16.dp), color = c.bad)
                    Do("Download it on ${home.name}") { m.get(pick) }
                }
                else -> Title("${home.name} has no AI yet", "Open MCOS AI on that PC and pick an AI there. This goes on by itself then.")
            }
        }
    }
}

@Composable
private fun Step(n: Int, text: String, at: Int) = Row(Modifier.padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
    val done = n <= at
    val now = n == at + 1
    androidx.compose.foundation.layout.Box(Modifier.size(28.dp).clip(CircleShape).background(if (done) c.accent else c.bubble)
        .border(1.5.dp, if (done || now) c.accent else c.line, CircleShape), Alignment.Center) {
        if (done) Icon(Icons.Default.Check, "Done", Modifier.size(18.dp), tint = c.on) else Text("$n", fontSize = 14.sp, color = if (now) c.text else c.soft)
    }
    Text(text, Modifier.padding(start = 14.dp), color = if (now) c.text else c.soft, fontWeight = if (now) FontWeight.Medium else null)
}

@Composable
private fun Waiting(text: String) = Row(Modifier.padding(top = 20.dp), verticalAlignment = Alignment.CenterVertically) {
    CircularProgressIndicator(Modifier.size(18.dp), color = c.accent, strokeWidth = 2.dp)
    Text(text, Modifier.padding(start = 12.dp), color = c.soft)
}

@Composable
private fun CodeForm(m: Mcos, done: () -> Unit) {
    var code by rememberSaveable { mutableStateOf("") }
    var address by rememberSaveable { mutableStateOf("") }
    var why by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    Title("Connect with a code", "On the PC, open MCOS AI, go to Settings and press \"Share this PC's AI\". It shows a code. MCOS AI has to stay open there.")
    OutlinedTextField(code, { code = it.uppercase().take(12) }, Modifier.fillMaxWidth(), label = { Text("Code, like ABCDE-FGHJK") }, singleLine = true,
        keyboardOptions = KeyboardOptions(KeyboardCapitalization.Characters, autoCorrectEnabled = false), shape = RoundedCornerShape(14.dp))
    OutlinedTextField(address, { address = it.trim() }, Modifier.fillMaxWidth().padding(top = 8.dp, bottom = 16.dp), label = { Text("The PC's address (only if it isn't found)") },
        singleLine = true, shape = RoundedCornerShape(14.dp))
    if (why.isNotEmpty()) Text(why, Modifier.padding(bottom = 16.dp), color = c.bad)
    Do(if (busy) "Connecting…" else "Connect", !busy && code.isNotBlank()) {
        busy = true
        why = ""
        m.pair(code, address) { busy = false; why = it; if (it.isEmpty()) done() }
    }
}
