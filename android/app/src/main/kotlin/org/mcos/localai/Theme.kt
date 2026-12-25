// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.LocalTextStyle
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.sp

/** The same colours as MCOS AI on the computers (ui.py). */
class Colours(val bg: Color, val side: Color, val card: Color, val text: Color, val soft: Color, val line: Color,
              val bubble: Color, val accent: Color, val on: Color, val code: Color, val bad: Color, val dark: Boolean)

private val LIGHT = Colours(Color(0xFFF8FAF5), Color(0xFFEEF3EA), Color(0xFFFFFFFF), Color(0xFF1D2A21), Color(0xFF5F6D62),
    Color(0xFFD7E0D3), Color(0xFFE3ECDE), Color(0xFF2D7A4B), Color(0xFFFFFFFF), Color(0xFFEEF3EA), Color(0xFFA4342B), false)
private val DARK = Colours(Color(0xFF1C221E), Color(0xFF151A17), Color(0xFF262D28), Color(0xFFE8EEE8), Color(0xFF9AA89D),
    Color(0xFF39433C), Color(0xFF2D3831), Color(0xFF4FB077), Color(0xFF0D1510), Color(0xFF151A17), Color(0xFFF0958C), true)

val LocalColours = staticCompositionLocalOf { LIGHT }
val c: Colours @Composable get() = LocalColours.current

@Composable
fun McosTheme(content: @Composable () -> Unit) {
    val k = if (isSystemInDarkTheme()) DARK else LIGHT
    val base = if (k.dark) darkColorScheme() else lightColorScheme()
    val colours = base.copy(primary = k.accent, onPrimary = k.on, background = k.bg, onBackground = k.text, surface = k.bg, onSurface = k.text,
        onSurfaceVariant = k.soft, outline = k.line, outlineVariant = k.line, surfaceContainer = k.card, surfaceContainerLow = k.card,
        surfaceContainerHigh = k.card, surfaceContainerHighest = k.card, secondaryContainer = k.bubble, onSecondaryContainer = k.text, error = k.bad)
    MaterialTheme(colorScheme = colours) {
        CompositionLocalProvider(LocalColours provides k,
            LocalContentColor provides k.text, LocalTextStyle provides TextStyle(fontSize = 16.sp, lineHeight = 24.sp), content = content)
    }
}
