package com.kabifff.disksprite.ui.theme

import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp

/** Everything a screen needs to draw itself. [retro] selects the 1950s styling over the terminal one. */
data class SpriteTheme(
    val name: String,
    val bg: Color,
    val panel: Color,
    val fg: Color,
    val dim: Color,
    val warn: Color,
    val onWarn: Color,
    val accents: List<Color>,
    val retro: Boolean = false,
) {
    val font: FontFamily get() = if (retro) Jost else FontFamily.Monospace
    val shape: Shape get() = RoundedCornerShape(if (retro) 14.dp else 2.dp)

    fun accent(index: Int) = accents[index % accents.size]
    fun label(text: String) = if (retro) text else "[ ${text.uppercase()} ]"
}

private fun terminal(name: String, bg: Long, panel: Long, fg: Long, dim: Long, warn: Long) =
    SpriteTheme(name, Color(bg), Color(panel), Color(fg), Color(dim), Color(warn), Color(bg), listOf(Color(dim)))

val THEMES = listOf(
    SpriteTheme(
        name = "Atomic Age",
        bg = Cream, panel = Paper, fg = Ink, dim = Khaki, warn = Brick, onWarn = Paper,
        accents = listOf(Coral, Mustard, Sage, Aqua, PowderBlue, Lilac, Rose),
        retro = true,
    ),
    terminal("PIP-GREEN", 0xFF0A120A, 0xFF101F10, 0xFF39FF14, 0xFF1F7A1F, 0xFFFFCC00),
    terminal("AMBER", 0xFF140E05, 0xFF211608, 0xFFFFB642, 0xFF8C5D19, 0xFFFF5533),
    terminal("VAULT-TEC", 0xFF081426, 0xFF0F2342, 0xFFFFD43B, 0xFF3B82F6, 0xFFFF6B6B),
)
