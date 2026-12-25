// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai

import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalFocusManager
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    private val mcos get() = (application as App).mcos

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        enableEdgeToEdge()
        setContent {
            McosTheme { Root(mcos) }
            // (a sleeping phone would cut the answer off)
            LaunchedEffect(mcos.busy, mcos.download != null) {
                if (mcos.busy || mcos.download != null) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            }
        }
    }

    override fun onResume() {
        super.onResume()
        mcos.look()
    }
}

@Composable
fun Root(m: Mcos) {
    var page by rememberSaveable { mutableStateOf("chat") }
    val drawer = rememberDrawerState(DrawerValue.Closed)
    val scope = rememberCoroutineScope()
    val focus = LocalFocusManager.current
    val setup = !m.begun || page == "setup"
    // what's missing can be fixed on the PC any moment: look again by itself
    LaunchedEffect(setup, m.ready) {
        while (setup || !m.ready) { delay(if (setup) 3000 else 15000); if (!m.busy && m.download == null) m.look() }
    }
    LaunchedEffect(m.ready, page) { if (page == "setup" && m.ready) page = "chat" }
    Box(Modifier.fillMaxSize().background(c.bg)) {
        when {
            setup -> SetupScreen(m, back = if (m.begun) ({ page = "chat" }) else null)
            page == "settings" -> SettingsScreen(m, back = { page = "chat" }, connect = { page = "setup" })
            else -> {
                BackHandler(drawer.isOpen) { scope.launch { drawer.close() } }
                ModalNavigationDrawer(drawerState = drawer, drawerContent = {
                    Side(m, close = { scope.launch { drawer.close() } }, settings = { page = "settings"; scope.launch { drawer.close() } })
                }) {
                    ChatScreen(m, menu = { focus.clearFocus(); scope.launch { drawer.open() } }, fix = { page = "setup" })
                }
            }
        }
    }
    BackHandler(page != "chat" && (m.begun || page != "setup")) { page = "chat" }
}
