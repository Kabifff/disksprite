package com.kabifff.disksprite

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.scale
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.kabifff.disksprite.ui.theme.*
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

private fun polar(center: Offset, radius: Float, degrees: Float): Offset {
    val a = degrees * PI.toFloat() / 180f
    return Offset(center.x + radius * cos(a), center.y + radius * sin(a))
}

private fun DrawScope.starburst(center: Offset, radius: Float, color: Color) {
    for (i in 0 until 8) {
        val r = if (i % 2 == 0) radius else radius * 0.6f
        drawLine(color, polar(center, r, i * 22.5f), polar(center, r, i * 22.5f + 180f), 1.8.dp.toPx(), StrokeCap.Round)
    }
}

private fun DrawScope.boomerang(center: Offset, size: Float, color: Color, up: Boolean) {
    val s = if (up) size else -size
    drawPath(Path().apply {
        moveTo(center.x - size, center.y + 0.5f * s)
        quadraticTo(center.x, center.y - 1.5f * s, center.x + size, center.y + 0.5f * s)
        quadraticTo(center.x, center.y - 0.4f * s, center.x - size, center.y + 0.5f * s)
        close()
    }, color)
}

private fun DrawScope.atomicBanner(sunX: Float, sunY: Float) {
    drawRect(Teal)
    val sun = Offset(sunX, sunY)
    val reach = size.width * 1.5f
    for (i in 0 until 16) {
        val start = i * 22.5f
        val a = polar(sun, reach, start)
        val b = polar(sun, reach, start + 11.25f)
        drawPath(Path().apply { moveTo(sun.x, sun.y); lineTo(a.x, a.y); lineTo(b.x, b.y); close() }, TealRay)
    }
    val u = 1.dp.toPx()
    boomerang(Offset(size.width - 46 * u, size.height - 26 * u), 24 * u, Coral, up = true)
    boomerang(Offset(size.width - 104 * u, size.height - 14 * u), 15 * u, Mustard, up = false)
    starburst(Offset(size.width - 78 * u, size.height - 38 * u), 7 * u, Paper)
    starburst(Offset(size.width - 16 * u, size.height - 50 * u), 9 * u, Mustard)
}

@Composable
fun Header(
    t: SpriteTheme,
    updateAvailable: Boolean = false,
    onSwitchTheme: () -> Unit,
    onOpenUpdates: () -> Unit = {},
) {
    val insets = WindowInsets.safeDrawing.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal)
    if (!t.retro) {
        Row(
            Modifier.fillMaxWidth().windowInsetsPadding(insets).padding(horizontal = 16.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(">> DISKSPRITE v${BuildConfig.VERSION_NAME}", color = t.fg, fontFamily = t.font, fontWeight = FontWeight.Bold, fontSize = 14.sp)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                UpdateSwitch(t, updateAvailable, onOpenUpdates)
                ThemeSwitch(t, onSwitchTheme)
            }
        }
        return
    }
    val density = LocalDensity.current
    val top = with(density) { WindowInsets.safeDrawing.getTop(this).toFloat() }
    Box(
        Modifier
            .fillMaxWidth()
            .clipToBounds()
            .drawBehind { atomicBanner(56.dp.toPx(), top + 62.dp.toPx()) }
            .windowInsetsPadding(insets)
    ) {
        Row(Modifier.padding(start = 6.dp, top = 12.dp, bottom = 14.dp), verticalAlignment = Alignment.CenterVertically) {
            Image(painterResource(R.drawable.ic_launcher_foreground), contentDescription = null, modifier = Modifier.size(104.dp).scale(1.35f))
            Column {
                Text("DiskSprite", color = Paper, fontFamily = Yellowtail, fontSize = 44.sp, lineHeight = 50.sp)
                Text("The modern way to a tidy drive", color = Paper, fontFamily = Jost, fontWeight = FontWeight.Bold, fontSize = 13.sp)
                Spacer(Modifier.height(4.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    ThemeSwitch(t, onSwitchTheme)
                    UpdateSwitch(t, updateAvailable, onOpenUpdates)
                }
            }
        }
    }
}

@Composable
private fun UpdateSwitch(t: SpriteTheme, updateAvailable: Boolean, onClick: () -> Unit) {
    val label = if (updateAvailable) "★ Update" else "Updates"
    Box(
        Modifier.heightIn(min = 48.dp).clickable(role = Role.Button, onClickLabel = "Check for updates", onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            if (t.retro) label else t.label(label),
            color = when {
                t.retro && updateAvailable -> Paper
                t.retro -> Ink
                updateAvailable -> t.warn
                else -> t.fg
            },
            fontFamily = t.font,
            fontWeight = FontWeight.Bold,
            fontSize = 12.sp,
            modifier = if (t.retro) {
                Modifier
                    .background(if (updateAvailable) Coral else Paper, CircleShape)
                    .padding(horizontal = 12.dp, vertical = 5.dp)
            } else {
                Modifier
            },
        )
    }
}

@Composable
private fun ThemeSwitch(t: SpriteTheme, onClick: () -> Unit) {
    Box(
        Modifier.heightIn(min = 48.dp).clickable(role = Role.Button, onClickLabel = "Change theme", onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            if (t.retro) "Theme: ${t.name}" else t.label(t.name),
            color = if (t.retro) Ink else t.warn,
            fontFamily = t.font,
            fontWeight = FontWeight.Bold,
            fontSize = 12.sp,
            modifier = if (t.retro) Modifier.background(Mustard, CircleShape).padding(horizontal = 12.dp, vertical = 5.dp) else Modifier,
        )
    }
}

@Composable
fun SpriteButton(
    t: SpriteTheme,
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    color: Color = t.panel,
    danger: Boolean = false,
    enabled: Boolean = true,
) {
    val fill = if (danger && t.retro) t.warn else color
    val ink = when {
        !danger -> t.fg
        t.retro -> t.onWarn
        else -> t.warn
    }
    Button(
        onClick = onClick,
        modifier = modifier.heightIn(min = 48.dp),
        enabled = enabled,
        shape = t.shape,
        border = BorderStroke(if (t.retro) 2.dp else 1.dp, if (t.retro) t.fg else ink),
        contentPadding = PaddingValues(horizontal = 14.dp, vertical = 8.dp),
        colors = ButtonDefaults.buttonColors(
            containerColor = fill, contentColor = ink,
            disabledContainerColor = t.dim, disabledContentColor = t.fg,
        ),
    ) { Text(t.label(text), fontFamily = t.font, fontWeight = FontWeight.Bold, fontSize = if (t.retro) 15.sp else 12.sp) }
}

/** Shows how full the volume is, as a car speedometer in the retro theme. */
@Composable
fun StorageCard(t: SpriteTheme, path: String, freeBytes: Long, totalBytes: Long) {
    val used = if (totalBytes > 0) 1f - freeBytes.toFloat() / totalBytes else 0f
    Column(
        Modifier.fillMaxWidth().clip(t.shape).background(t.panel).border(if (t.retro) 2.dp else 1.dp, t.fg, t.shape).padding(14.dp),
        horizontalAlignment = if (t.retro) Alignment.CenterHorizontally else Alignment.Start,
    ) {
        if (t.retro) {
            Speedometer(used)
            Text("${(used * 100).toInt()}% full", color = t.fg, fontFamily = t.font, fontWeight = FontWeight.Bold, fontSize = 22.sp)
            Text("${formatBytes(freeBytes).trim()} free of ${formatBytes(totalBytes).trim()}", color = t.fg, fontFamily = t.font, fontSize = 15.sp)
            Text(path, color = t.fg, fontFamily = t.font, fontSize = 13.sp)
        } else {
            Text("PATH: $path", color = t.fg, fontFamily = t.font, fontSize = 11.sp)
            Text("FREE: ${formatBytes(freeBytes)} / ${formatBytes(totalBytes)}", color = t.fg, fontFamily = t.font, fontWeight = FontWeight.Bold, fontSize = 12.sp)
        }
    }
}

@Composable
private fun Speedometer(used: Float) {
    val needle by animateFloatAsState(used.coerceIn(0f, 1f), tween(900), label = "needle")
    Canvas(Modifier.size(width = 220.dp, height = 118.dp)) {
        val hub = Offset(size.width / 2, size.height - 10.dp.toPx())
        val radius = 92.dp.toPx()
        val band = 16.dp.toPx()
        val box = Offset(hub.x - radius, hub.y - radius)
        listOf(Sage, Aqua, Mustard, Coral, Brick).forEachIndexed { i, color ->
            drawArc(color, 180f + i * 36f + 1f, 34f, false, box, Size(radius * 2, radius * 2), style = Stroke(band))
        }
        for (i in 0..10) {
            val angle = 180f + i * 18f
            val inner = radius - band / 2 - (if (i % 5 == 0) 13.dp else 8.dp).toPx()
            drawLine(Ink, polar(hub, radius - band / 2 - 3.dp.toPx(), angle), polar(hub, inner, angle), 2.dp.toPx(), StrokeCap.Round)
        }
        drawLine(Ink, hub, polar(hub, radius - 10.dp.toPx(), 180f + needle * 180f), 4.dp.toPx(), StrokeCap.Round)
        drawCircle(Ink, 10.dp.toPx(), hub)
        drawCircle(Coral, 5.dp.toPx(), hub)
    }
}

@Composable
fun FileRow(t: SpriteTheme, name: String, kind: String, bytes: Long, share: Float, color: Color, onClick: (() -> Unit)?) {
    Column(
        Modifier
            .fillMaxWidth()
            .clip(t.shape)
            .background(t.panel)
            .border(1.dp, t.dim, t.shape)
            .then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)
            .padding(horizontal = 14.dp, vertical = 10.dp)
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(name, Modifier.weight(1f), color = t.fg, fontFamily = t.font, fontWeight = FontWeight.Bold,
                fontSize = if (t.retro) 16.sp else 13.sp, maxLines = 1, overflow = TextOverflow.MiddleEllipsis)
            Spacer(Modifier.width(10.dp))
            Text(formatBytes(bytes).trim(), color = t.fg, fontFamily = t.font, fontSize = if (t.retro) 15.sp else 12.sp)
        }
        Spacer(Modifier.height(6.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.weight(1f).height(10.dp).clip(t.shape).background(t.bg)) {
                Box(Modifier.fillMaxHeight().fillMaxWidth(share.coerceIn(0.02f, 1f)).clip(t.shape).background(color))
            }
            Spacer(Modifier.width(10.dp))
            Text(if (t.retro) kind else "[${kind.uppercase()}]", color = t.fg, fontFamily = t.font, fontSize = 12.sp)
        }
    }
}

@Composable
fun TreeFileRow(
    t: SpriteTheme,
    row: VisibleTreeRow,
    color: Color,
    onRowClick: () -> Unit,
    onDeleteClick: () -> Unit,
) {
    val node = row.node
    val indentDp = (row.depth.coerceAtMost(6) * 14).dp
    val chevron = when {
        node.isDir && node.children.isNotEmpty() -> if (row.isExpanded) "▾ " else "▸ "
        node.isDir -> "• "
        node.isLink -> "↗ "
        else -> ""
    }
    val pct = (row.shareOfRoot * 100f).toInt().coerceIn(0, 100)
    val subtitle = when {
        node.isLink -> if (t.retro) "Link" else "[LINK]"
        node.isDir -> {
            val totalItems = node.fileCount + node.dirCount
            if (t.retro) "Folder · $totalItems items · $pct%" else "[DIR] $totalItems items ($pct%)"
        }
        else -> if (t.retro) "File · $pct%" else "[FILE] ($pct%)"
    }

    Row(
        Modifier
            .fillMaxWidth()
            .padding(start = indentDp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (row.depth > 0) {
            Box(
                Modifier
                    .width(3.dp)
                    .height(52.dp)
                    .background(if (t.retro) t.dim else t.fg.copy(alpha = 0.35f))
            )
            Spacer(Modifier.width(6.dp))
        }
        Column(
            Modifier
                .weight(1f)
                .clip(t.shape)
                .background(t.panel)
                .border(1.dp, if (row.isExpanded) t.fg else t.dim, t.shape)
                .clickable(onClick = onRowClick)
                .padding(horizontal = 12.dp, vertical = 9.dp)
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "$chevron${node.file.name.ifEmpty { node.file.path }}",
                    Modifier.weight(1f),
                    color = t.fg,
                    fontFamily = t.font,
                    fontWeight = FontWeight.Bold,
                    fontSize = if (t.retro) 15.sp else 13.sp,
                    maxLines = 1,
                    overflow = TextOverflow.MiddleEllipsis,
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    formatBytes(node.sizeBytes).trim(),
                    color = t.fg,
                    fontFamily = t.font,
                    fontSize = if (t.retro) 14.sp else 12.sp,
                )
            }
            Spacer(Modifier.height(5.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.weight(1f).height(9.dp).clip(t.shape).background(t.bg)) {
                    Box(Modifier.fillMaxHeight().fillMaxWidth(row.shareOfRoot.coerceIn(0.02f, 1f)).clip(t.shape).background(color))
                }
                Spacer(Modifier.width(8.dp))
                Text(subtitle, color = t.fg, fontFamily = t.font, fontSize = 11.sp)
            }
        }
        Spacer(Modifier.width(6.dp))
        SpriteButton(
            t = t,
            text = "Del",
            danger = true,
            onClick = onDeleteClick,
            modifier = Modifier.widthIn(min = 58.dp),
        )
    }
}

@Composable
fun TreemapCard(
    t: SpriteTheme,
    node: SpaceNode,
    onDrillDown: (SpaceNode) -> Unit,
    onSelectFile: (SpaceNode) -> Unit,
) {
    val children = if (node.isDir && node.children.isNotEmpty()) node.children else listOf(node)
    BoxWithConstraints(
        Modifier
            .fillMaxWidth()
            .height(280.dp)
            .clip(t.shape)
            .background(t.panel)
            .border(if (t.retro) 2.dp else 1.dp, t.fg, t.shape)
            .padding(4.dp)
    ) {
        val density = LocalDensity.current
        val wPx = with(density) { maxWidth.toPx() }
        val hPx = with(density) { maxHeight.toPx() }
        val rects = computeTreemapRects(children, wPx, hPx, maxItems = 30)
        rects.forEach { rect ->
            val xDp = with(density) { rect.x.toDp() }
            val yDp = with(density) { rect.y.toDp() }
            val wDp = with(density) { rect.w.toDp() }
            val hDp = with(density) { rect.h.toDp() }
            if (wDp > 4.dp && hDp > 4.dp) {
                val tileFill = if (t.retro) {
                    t.accent(rect.colorIndex)
                } else {
                    if (rect.colorIndex % 2 == 0) t.dim else t.panel
                }
                Box(
                    Modifier
                        .offset(x = xDp, y = yDp)
                        .size(width = wDp, height = hDp)
                        .padding(1.dp)
                        .clip(t.shape)
                        .background(tileFill)
                        .border(1.dp, t.fg, t.shape)
                        .clickable {
                            if (rect.node.isDir && rect.node.children.isNotEmpty()) {
                                onDrillDown(rect.node)
                            } else {
                                onSelectFile(rect.node)
                            }
                        }
                        .padding(4.dp)
                ) {
                    if (wDp >= 56.dp && hDp >= 26.dp) {
                        Column {
                            Text(
                                rect.node.file.name.ifEmpty { rect.node.file.path },
                                color = t.fg,
                                fontFamily = t.font,
                                fontWeight = FontWeight.Bold,
                                fontSize = 11.sp,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                            if (hDp >= 42.dp) {
                                Text(
                                    formatBytes(rect.node.sizeBytes).trim(),
                                    color = t.fg,
                                    fontFamily = t.font,
                                    fontSize = 10.sp,
                                    maxLines = 1,
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
fun SelectableFileRow(
    t: SpriteTheme,
    title: String,
    subtitle: String,
    bytes: Long,
    checked: Boolean,
    accentColor: Color,
    onToggle: () -> Unit,
    onInspect: (() -> Unit)? = null,
) {
    Row(
        Modifier
            .fillMaxWidth()
            .clip(t.shape)
            .background(t.panel)
            .border(1.dp, if (checked) t.warn else t.dim, t.shape)
            .clickable(onClick = onToggle)
            .padding(horizontal = 8.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Checkbox(
            checked = checked,
            onCheckedChange = { onToggle() },
            colors = CheckboxDefaults.colors(
                checkedColor = if (t.retro) t.warn else accentColor,
                uncheckedColor = t.fg,
                checkmarkColor = if (t.retro) t.onWarn else t.bg,
            ),
        )
        Column(Modifier.weight(1f).padding(horizontal = 4.dp)) {
            Text(
                title,
                color = t.fg,
                fontFamily = t.font,
                fontWeight = FontWeight.Bold,
                fontSize = if (t.retro) 14.sp else 12.sp,
                maxLines = 1,
                overflow = TextOverflow.MiddleEllipsis,
            )
            Text(
                subtitle,
                color = t.fg,
                fontFamily = t.font,
                fontSize = 11.sp,
                maxLines = 1,
                overflow = TextOverflow.MiddleEllipsis,
            )
        }
        Spacer(Modifier.width(6.dp))
        Text(
            formatBytes(bytes).trim(),
            color = t.fg,
            fontFamily = t.font,
            fontWeight = FontWeight.Bold,
            fontSize = if (t.retro) 13.sp else 11.sp,
        )
        if (onInspect != null) {
            Spacer(Modifier.width(6.dp))
            SpriteButton(
                t = t,
                text = "View",
                color = accentColor,
                onClick = onInspect,
                modifier = Modifier.widthIn(min = 56.dp),
            )
        }
    }
}


