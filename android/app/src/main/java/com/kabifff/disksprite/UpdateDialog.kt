package com.kabifff.disksprite

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.RadioButton
import androidx.compose.material3.RadioButtonDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.kabifff.disksprite.ui.theme.SpriteTheme

@Composable
fun DiskSpriteUpdateDialog(
    t: SpriteTheme,
    updateMode: UpdateMode,
    checkOnStartup: Boolean,
    updateInterval: UpdateInterval,
    isChecking: Boolean,
    isDownloading: Boolean,
    downloadFraction: Float,
    statusText: String,
    updateAvailable: Boolean,
    latestRelease: ReleaseUpdateInfo?,
    onSelectMode: (UpdateMode) -> Unit,
    onSetCheckOnStartup: (Boolean) -> Unit,
    onSelectInterval: (UpdateInterval) -> Unit,
    onCheckNow: () -> Unit,
    onDownloadAndInstall: () -> Unit,
    onSkipBuild: () -> Unit,
    onOpenReleaseUrl: (String) -> Unit,
    onDismiss: () -> Unit,
) {
    val autoEnabled = updateMode != UpdateMode.MANUAL
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = t.panel,
        shape = t.shape,
        title = {
            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(
                    text = if (t.retro) "DiskSprite Updates" else ">> SOFTWARE UPDATES",
                    color = t.fg,
                    fontFamily = t.font,
                    fontWeight = FontWeight.Bold,
                    fontSize = 18.sp,
                )
                Text(
                    text = "Installed: v${BuildConfig.VERSION_NAME}",
                    color = t.fg.copy(alpha = 0.78f),
                    fontFamily = t.font,
                    fontSize = 12.sp,
                )
            }
        },
        text = {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(t.shape)
                        .background(t.bg)
                        .border(1.dp, t.dim, t.shape)
                        .padding(10.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text(
                        text = if (t.retro) "Update preference (auto is opt-in)" else "UPDATE PREFERENCE (AUTO IS OPT-IN)",
                        color = t.fg,
                        fontFamily = t.font,
                        fontWeight = FontWeight.Bold,
                        fontSize = 12.sp,
                    )
                    UpdateMode.entries.forEach { mode ->
                        val selected = mode == updateMode
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clip(t.shape)
                                .clickable { onSelectMode(mode) }
                                .padding(vertical = 2.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            RadioButton(
                                selected = selected,
                                onClick = { onSelectMode(mode) },
                                colors = RadioButtonDefaults.colors(
                                    selectedColor = t.accent(0),
                                    unselectedColor = t.fg.copy(alpha = 0.7f),
                                ),
                            )
                            Text(
                                text = mode.label,
                                color = t.fg,
                                fontFamily = t.font,
                                fontSize = 13.sp,
                            )
                        }
                    }

                    if (autoEnabled) {
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = if (t.retro) "Automatic check schedule" else "AUTOMATIC CHECK SCHEDULE",
                            color = t.fg,
                            fontFamily = t.font,
                            fontWeight = FontWeight.Bold,
                            fontSize = 12.sp,
                        )
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clip(t.shape)
                                .clickable { onSetCheckOnStartup(!checkOnStartup) },
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Checkbox(
                                checked = checkOnStartup,
                                onCheckedChange = onSetCheckOnStartup,
                                colors = CheckboxDefaults.colors(
                                    checkedColor = t.accent(3),
                                    uncheckedColor = t.fg.copy(alpha = 0.7f),
                                    checkmarkColor = t.fg,
                                ),
                            )
                            Text(
                                text = "Check on startup",
                                color = t.fg,
                                fontFamily = t.font,
                                fontSize = 13.sp,
                            )
                        }
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(4.dp),
                        ) {
                            UpdateInterval.entries.forEach { interval ->
                                val sel = interval == updateInterval
                                Box(
                                    modifier = Modifier
                                        .weight(1f)
                                        .clip(t.shape)
                                        .background(if (sel) t.accent(3) else t.panel)
                                        .border(if (sel) 1.5.dp else 1.dp, if (sel) t.fg else t.dim, t.shape)
                                        .clickable { onSelectInterval(interval) }
                                        .padding(horizontal = 3.dp, vertical = 6.dp),
                                    contentAlignment = Alignment.Center,
                                ) {
                                    Text(
                                        text = interval.shortLabel,
                                        color = t.fg,
                                        fontFamily = t.font,
                                        fontWeight = if (sel) FontWeight.Bold else FontWeight.Normal,
                                        fontSize = 11.sp,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                }
                            }
                        }
                    }
                }

                if (statusText.isNotBlank()) {
                    Text(
                        text = statusText,
                        color = if (updateAvailable) t.warn else t.fg,
                        fontFamily = t.font,
                        fontWeight = FontWeight.Bold,
                        fontSize = 13.sp,
                    )
                }

                if (isChecking) {
                    LinearProgressIndicator(
                        modifier = Modifier.fillMaxWidth(),
                        color = t.accent(0),
                        trackColor = t.dim,
                    )
                } else if (isDownloading) {
                    LinearProgressIndicator(
                        progress = { downloadFraction.coerceIn(0f, 1f) },
                        modifier = Modifier.fillMaxWidth(),
                        color = t.accent(0),
                        trackColor = t.dim,
                    )
                }

                if (latestRelease != null) {
                    val mb = if (latestRelease.sizeBytes > 0L) {
                        "${"%.2f".format(latestRelease.sizeBytes / (1024f * 1024f))} MB"
                    } else {
                        "Unknown size"
                    }
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(t.shape)
                            .background(t.bg)
                            .border(1.dp, t.dim, t.shape)
                            .padding(10.dp),
                        verticalArrangement = Arrangement.spacedBy(3.dp),
                    ) {
                        Text(
                            text = "${latestRelease.releaseName} (${latestRelease.tagName})",
                            color = t.fg,
                            fontFamily = t.font,
                            fontWeight = FontWeight.Bold,
                            fontSize = 13.sp,
                        )
                        Text(
                            text = "${latestRelease.assetName} ($mb)",
                            color = t.fg.copy(alpha = 0.8f),
                            fontFamily = t.font,
                            fontSize = 12.sp,
                        )
                        if (latestRelease.sha256.isNotBlank()) {
                            Text(
                                text = "SHA-256: ${latestRelease.sha256.take(24)}…",
                                color = t.fg.copy(alpha = 0.8f),
                                fontFamily = t.font,
                                fontSize = 11.sp,
                            )
                        }
                    }
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    SpriteButton(
                        t = t,
                        text = if (isChecking) "Checking…" else "Check Now",
                        onClick = onCheckNow,
                        enabled = !isChecking && !isDownloading,
                        color = t.accent(3),
                        modifier = Modifier.weight(1f),
                    )
                    if (updateAvailable && latestRelease != null) {
                        SpriteButton(
                            t = t,
                            text = if (isDownloading) "Downloading…" else "Install",
                            onClick = onDownloadAndInstall,
                            enabled = !isChecking && !isDownloading,
                            color = t.accent(0),
                            modifier = Modifier.weight(1f),
                        )
                    }
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    TextButton(
                        onClick = { onOpenReleaseUrl(latestRelease?.htmlUrl ?: UpdateEvaluator.RELEASES_PAGE_URL) },
                    ) {
                        Text("GitHub Releases ↗", color = t.fg, fontFamily = t.font)
                    }
                    if (updateAvailable && latestRelease != null) {
                        TextButton(onClick = onSkipBuild) {
                            Text("Skip Build", color = t.warn, fontFamily = t.font)
                        }
                    }
                }
            }
        },
        confirmButton = {
            SpriteButton(t, "Close", onClick = onDismiss, color = t.accent(1))
        },
    )
}
