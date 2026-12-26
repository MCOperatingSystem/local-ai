// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai

import android.graphics.Bitmap
import androidx.activity.ComponentActivity
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshots.Snapshot
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.mcos.localai.core.Call
import org.mcos.localai.core.Chat
import org.mcos.localai.core.Entry
import org.mcos.localai.core.Home
import org.mcos.localai.core.Installed
import org.mcos.localai.core.Models
import org.mcos.localai.core.Msg
import org.mcos.localai.core.Problem
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/** Pictures of every screen (build/screenshots), to look at the app without a phone. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w400dp-h860dp-xxhdpi")
class Screenshots {
    @get:Rule
    val rule = createAndroidComposeRule<ComponentActivity>()

    private class Pc(override val name: String, override val specs: Map<String, Any?>) : Home {
        override val id = "x"
        override fun open() = throw Problem("not in the pictures")
    }

    private val answer = """Here's a small plan for **Saturday**:

1. Buy bread and cheese
2. Pick up the parcel, it's at the [post office](https://example.org)

| Shop | Opens |
|---|---|
| Bakery | 7:00 |
| Post office | 9:00 |

And the script you asked for:

```bash
echo "hello from MCOS AI"
```"""

    @Test
    fun light() = screens("")

    @Test
    @Config(qualifiers = "w400dp-h860dp-night-xxhdpi")
    fun dark() = screens("-dark")

    private fun screens(mode: String) {
        val m = (RuntimeEnvironment.getApplication() as App).mcos
        var screen by mutableStateOf("")
        rule.mainClock.autoAdvance = false
        rule.setContent {
            McosTheme {
                Box(Modifier.fillMaxSize().background(c.bg)) {
                    key(screen) {
                        when (screen.substringBefore('-')) {
                            "setup" -> SetupScreen(m, null)
                            "chat" -> ChatScreen(m, {}, {})
                            "models" -> ModelList(m) {}
                            "side" -> Side(m, {}, {})
                            "settings" -> SettingsScreen(m, {}, {})
                        }
                    }
                }
            }
        }
        var n = 0
        fun shot(name: String, set: () -> Unit) {
            rule.runOnUiThread { set(); screen = name; Snapshot.sendApplyNotifications() }
            repeat(2) { rule.mainClock.advanceTimeBy(1000) }  // (once to take the change in, once to draw it)
            var bmp: Bitmap? = null
            rule.runOnUiThread {
                val v = rule.activity.window.decorView
                bmp = Bitmap.createBitmap(v.width.coerceAtLeast(1), v.height.coerceAtLeast(1), Bitmap.Config.ARGB_8888)
                v.draw(android.graphics.Canvas(bmp!!))
            }
            val dir = File("build/screenshots").apply { mkdirs() }
            File(dir, "%02d-$name$mode.png".format(++n)).outputStream().use { bmp!!.compress(Bitmap.CompressFormat.PNG, 100, it) }
        }
        val pc = Pc("Gaming PC", mapOf("ram_total" to (32L shl 30), "disk_free" to (400L shl 30), "gpus" to listOf(mapOf("vram" to (8L shl 30), "vendor" to "nvidia", "dedicated" to true))))
        shot("setup-1") { m.place = Place.NoServerLink }
        shot("setup-2") { m.place = Place.NeedsYes }
        shot("setup-3") { m.place = Place.NoAi("") }
        shot("setup-4") { m.place = Place.Found(listOf(pc)); m.home = pc; m.models = emptyList() }
        shot("setup-5") { m.download = 0.42f }
        shot("chat-new") {
            m.download = null
            m.models = Models.shown(listOf("gpt-oss:20b", "hf.co/unsloth/gemma-4-E4B-it-GGUF:Q4_K_M", "hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:Q4_K_M")
                .map { Installed(it) }, pc.specs, emptyMap())
            m.model = m.models!![0]
        }
        shot("models") { }
        shot("chat-waking") {
            m.chat = Chat("w", "Hello", "today", listOf(Msg("user", "Hello?")))
            m.busy = true
            m.waking = true
        }
        shot("chat-answer") {
            m.busy = false
            m.waking = false
            m.chat = Chat("a", "Plan my Saturday", "today", listOf(Msg("user", "Plan my Saturday and write me a small script"),
                Msg("assistant", "", calls = listOf(Call("web_search", mapOf("query" to "post office opening hours")))), Msg("tool", "x", name = "web_search"), Msg("assistant", answer)))
        }
        shot("chat-busy") { m.chat = m.chat.copy(messages = m.chat.messages + Msg("user", "And on Sunday?")); m.busy = true }
        shot("chat-waiting") { m.waiting += listOf(Msg("user", "Then make it a table with the times next to each thing, please"), Msg("user", "And is the bakery open on Sunday?")) }
        shot("chat-off") { m.busy = false; m.waiting.clear(); m.problem = "Lost the connection to Gaming PC. Is it on, and is the phone on the home Wi-Fi?"; m.trouble = "Gaming PC can't be reached right now." }
        shot("side") { m.problem = ""; m.trouble = ""; m.entries = listOf(Entry("a", "Plan my Saturday", 3), Entry("b", "Why is the sky blue?", 2), Entry("c", "A birthday poem for grandma, not too long", 1)) }
        shot("settings") {}
    }
}
