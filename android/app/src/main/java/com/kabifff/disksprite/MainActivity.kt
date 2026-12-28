package com.kabifff.disksprite

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.StatFs
import android.os.storage.StorageManager
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

data class StorageTarget(val label: String, val root: File)
data class DiskEntry(val file: File, val sizeBytes: Long, val isDir: Boolean)
data class TerminalTheme(val name: String, val bg: Color, val panel: Color, val fg: Color, val dim: Color, val warn: Color)

private val THEMES = listOf(
    TerminalTheme("PIP-GREEN", Color(0xFF0A120A), Color(0xFF101F10), Color(0xFF39FF14), Color(0xFF1F7A1F), Color(0xFFFFCC00)),
    TerminalTheme("AMBER", Color(0xFF140E05), Color(0xFF211608), Color(0xFFFFB642), Color(0xFF8C5D19), Color(0xFFFF5533)),
    TerminalTheme("VAULT-TEC", Color(0xFF081426), Color(0xFF0F2342), Color(0xFFFFD43B), Color(0xFF3B82F6), Color(0xFFFF6B6B)),
)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent { DiskSpriteAndroidConsole() }
    }
}

private fun detectVolumes(context: Context): List<StorageTarget> {
    val result = mutableListOf<StorageTarget>()
    val sm = context.getSystemService(Context.STORAGE_SERVICE) as StorageManager
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
        sm.storageVolumes.forEach { vol ->
            val dir = vol.directory
            if (dir != null && dir.exists()) {
                val label = when {
                    vol.isPrimary -> "INTERNAL"
                    vol.getDescription(context).contains("USB", ignoreCase = true) -> "USB OTG"
                    else -> "SD / EXT"
                }
                result.add(StorageTarget(label, dir))
            }
        }
    }
    if (result.isEmpty()) result.add(StorageTarget("INTERNAL", Environment.getExternalStorageDirectory()))
    return result
}

private fun entrySize(file: File): Long {
    if (!file.exists()) return 0L
    if (file.isFile) return file.length()
    var total = 0L
    file.listFiles()?.forEach { child ->
        total += try { if (child.isDirectory) entrySize(child) else child.length() } catch (_: Exception) { 0L }
    }
    return total
}

private fun formatBytes(bytes: Long): String {
    var value = bytes.toDouble()
    val units = arrayOf("B", "KB", "MB", "GB", "TB")
    var idx = 0
    while (value >= 1024.0 && idx < units.lastIndex) {
        value /= 1024.0
        idx++
    }
    return String.format("%6.1f %s", value, units[idx])
}

@Composable
fun DiskSpriteAndroidConsole() {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    var themeIdx by remember { mutableStateOf(0) }
    val t = THEMES[themeIdx]

    var activeTab by remember { mutableStateOf("HOGS") }
    val volumes = remember { detectVolumes(context) }
    var selectedVolume by remember { mutableStateOf(volumes.first()) }
    var currentDir by remember { mutableStateOf(selectedVolume.root) }

    var entries by remember { mutableStateOf<List<DiskEntry>>(emptyList()) }
    var junkFiles by remember { mutableStateOf<List<File>>(emptyList()) }
    var isScanning by remember { mutableStateOf(false) }
    var confirmDelete by remember { mutableStateOf<File?>(null) }

    val hasAllFilesAccess = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) Environment.isExternalStorageManager() else true

    fun scanDir(dir: File) {
        isScanning = true
        scope.launch {
            val results = withContext(Dispatchers.IO) {
                dir.listFiles()
                    ?.map { f -> DiskEntry(f, entrySize(f), f.isDirectory) }
                    ?.sortedByDescending { it.sizeBytes }
                    ?.take(40)
                    ?: emptyList()
            }
            entries = results
            isScanning = false
        }
    }

    fun scanJunk(root: File) {
        isScanning = true
        scope.launch {
            val found = withContext(Dispatchers.IO) {
                val hits = mutableListOf<File>()
                val dl = File(root, "Download")
                if (dl.exists()) {
                    dl.listFiles()?.filter { it.extension.equals("apk", ignoreCase = true) }?.let { hits.addAll(it) }
                }
                root.listFiles()?.forEach { f ->
                    if (f.isFile && f.extension.equals("tmp", ignoreCase = true)) hits.add(f)
                    if (f.isDirectory && (f.listFiles()?.isEmpty() == true)) hits.add(f)
                }
                hits
            }
            junkFiles = found
            isScanning = false
        }
    }

    val stat = remember(selectedVolume) { try { StatFs(selectedVolume.root.path) } catch (_: Exception) { null } }
    val totalBytes = stat?.let { it.blockCountLong * it.blockSizeLong } ?: 0L
    val freeBytes = stat?.let { it.availableBlocksLong * it.blockSizeLong } ?: 0L

    confirmDelete?.let { target ->
        AlertDialog(
            onDismissRequest = { confirmDelete = null },
            containerColor = t.panel,
            title = { Text("DELETE ITEM?", color = t.warn, fontFamily = FontFamily.Monospace) },
            text = { Text("Permanently remove:\n${target.name}", color = t.fg, fontFamily = FontFamily.Monospace) },
            confirmButton = {
                TextButton(onClick = {
                    target.deleteRecursively()
                    confirmDelete = null
                    scanDir(currentDir)
                }) { Text("[ DELETE ]", color = t.warn, fontFamily = FontFamily.Monospace) }
            },
            dismissButton = {
                TextButton(onClick = { confirmDelete = null }) { Text("[ CANCEL ]", color = t.fg, fontFamily = FontFamily.Monospace) }
            }
        )
    }

    Column(modifier = Modifier.fillMaxSize().background(t.bg).padding(14.dp)) {
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(">> DISKSPRITE v1.1", color = t.fg, fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold, fontSize = 15.sp)
            Text(
                "[${t.name}]",
                color = t.warn,
                fontFamily = FontFamily.Monospace,
                fontWeight = FontWeight.Bold,
                fontSize = 12.sp,
                modifier = Modifier.clickable { themeIdx = (themeIdx + 1) % THEMES.size }
            )
        }
        Spacer(Modifier.height(8.dp))

        if (!hasAllFilesAccess && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            OutlinedButton(
                onClick = {
                    context.startActivity(Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION, Uri.parse("package:${context.packageName}")))
                },
                colors = ButtonDefaults.outlinedButtonColors(containerColor = t.panel, contentColor = t.warn)
            ) { Text("[ GRANT ALL-FILES ACCESS ]", fontFamily = FontFamily.Monospace, fontSize = 11.sp) }
            Spacer(Modifier.height(8.dp))
        }

        // Volume selector
        Row(modifier = Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            volumes.forEach { vol ->
                OutlinedButton(
                    onClick = {
                        selectedVolume = vol
                        currentDir = vol.root
                        entries = emptyList()
                        junkFiles = emptyList()
                    },
                    colors = ButtonDefaults.outlinedButtonColors(containerColor = if (selectedVolume == vol) t.dim else t.panel, contentColor = t.fg)
                ) { Text("[${vol.label}]", fontFamily = FontFamily.Monospace, fontSize = 11.sp) }
            }
        }
        Spacer(Modifier.height(6.dp))

        // Mode tabs
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            listOf("HOGS" to "SPACE HOGS", "JUNK" to "JUNK / APKS").forEach { (id, label) ->
                OutlinedButton(
                    onClick = { activeTab = id },
                    colors = ButtonDefaults.outlinedButtonColors(containerColor = if (activeTab == id) t.dim else t.panel, contentColor = t.fg)
                ) { Text("[$label]", fontFamily = FontFamily.Monospace, fontSize = 11.sp) }
            }
        }
        Spacer(Modifier.height(8.dp))

        Box(modifier = Modifier.fillMaxWidth().background(t.panel).border(1.dp, t.fg).padding(10.dp)) {
            Column {
                Text("PATH: ${currentDir.path}", color = t.fg, fontFamily = FontFamily.Monospace, fontSize = 10.sp)
                Text("FREE: ${formatBytes(freeBytes)} / ${formatBytes(totalBytes)}", color = t.fg, fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold, fontSize = 11.sp)
            }
        }
        Spacer(Modifier.height(8.dp))

        if (activeTab == "HOGS") {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(
                    enabled = !isScanning,
                    onClick = { scanDir(currentDir) },
                    colors = ButtonDefaults.outlinedButtonColors(containerColor = t.panel, contentColor = t.fg)
                ) { Text(if (isScanning) "[ SCANNING... ]" else "[ SCAN ]", fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold) }

                if (currentDir != selectedVolume.root && currentDir.parentFile != null) {
                    OutlinedButton(
                        onClick = {
                            currentDir = currentDir.parentFile!!
                            scanDir(currentDir)
                        },
                        colors = ButtonDefaults.outlinedButtonColors(containerColor = t.panel, contentColor = t.warn)
                    ) { Text("[ .. UP ]", fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold) }
                }
            }
            Spacer(Modifier.height(8.dp))

            val maxSz = entries.firstOrNull()?.sizeBytes?.coerceAtLeast(1L) ?: 1L
            LazyColumn(
                modifier = Modifier.fillMaxSize().background(t.panel).border(1.dp, t.dim).padding(8.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                items(entries) { item ->
                    val bars = ((item.sizeBytes.toDouble() / maxSz) * 8).toInt().coerceIn(1, 8)
                    val gauge = "█".repeat(bars) + "░".repeat(8 - bars)
                    val tag = if (item.isDir) "DIR" else "FILE"
                    Text(
                        text = "${formatBytes(item.sizeBytes)} [$gauge] [$tag] ${item.file.name}",
                        color = t.fg,
                        fontFamily = FontFamily.Monospace,
                        fontSize = 11.sp,
                        modifier = Modifier.fillMaxWidth().clickable {
                            if (item.isDir) {
                                currentDir = item.file
                                scanDir(currentDir)
                            } else {
                                confirmDelete = item.file
                            }
                        }
                    )
                }
            }
        } else {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(
                    enabled = !isScanning,
                    onClick = { scanJunk(selectedVolume.root) },
                    colors = ButtonDefaults.outlinedButtonColors(containerColor = t.panel, contentColor = t.fg)
                ) { Text(if (isScanning) "[ SCANNING... ]" else "[ FIND JUNK/APKS ]", fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold) }

                if (junkFiles.isNotEmpty()) {
                    OutlinedButton(
                        onClick = {
                            junkFiles.forEach { it.deleteRecursively() }
                            junkFiles = emptyList()
                        },
                        colors = ButtonDefaults.outlinedButtonColors(containerColor = t.panel, contentColor = t.warn)
                    ) { Text("[ PURGE ALL (${junkFiles.size}) ]", fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold) }
                }
            }
            Spacer(Modifier.height(8.dp))

            LazyColumn(
                modifier = Modifier.fillMaxSize().background(t.panel).border(1.dp, t.dim).padding(8.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                items(junkFiles) { f ->
                    Text(
                        text = "${formatBytes(f.length())} | ${f.name}",
                        color = t.warn,
                        fontFamily = FontFamily.Monospace,
                        fontSize = 11.sp
                    )
                }
            }
        }
    }
}