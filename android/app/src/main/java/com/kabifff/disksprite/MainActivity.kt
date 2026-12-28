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
data class FolderHog(val name: String, val sizeBytes: Long)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            DiskSpriteAndroidConsole()
        }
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
    if (result.isEmpty()) {
        result.add(StorageTarget("INTERNAL", Environment.getExternalStorageDirectory()))
    }
    return result
}

private fun folderSize(file: File): Long {
    if (!file.exists()) return 0L
    if (file.isFile) return file.length()
    var total = 0L
    file.listFiles()?.forEach { child ->
        total += try {
            if (child.isDirectory) folderSize(child) else child.length()
        } catch (_: Exception) {
            0L
        }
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

    val bg = Color(0xFF0A120A)
    val panel = Color(0xFF101F10)
    val phosphor = Color(0xFF39FF14)
    val dim = Color(0xFF1F7A1F)
    val warn = Color(0xFFFFCC00)

    val volumes = remember { detectVolumes(context) }
    var selectedVolume by remember { mutableStateOf(volumes.first()) }
    var hogs by remember { mutableStateOf<List<FolderHog>>(emptyList()) }
    var isScanning by remember { mutableStateOf(false) }

    val hasAllFilesAccess = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
        Environment.isExternalStorageManager()
    } else true

    val stat = remember(selectedVolume) {
        try { StatFs(selectedVolume.root.path) } catch (_: Exception) { null }
    }
    val totalBytes = stat?.let { it.blockCountLong * it.blockSizeLong } ?: 0L
    val freeBytes = stat?.let { it.availableBlocksLong * it.blockSizeLong } ?: 0L

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(bg)
            .padding(16.dp)
    ) {
        Text(
            text = ">> DISKSPRITE MOBILE // SPACE HOGS",
            color = phosphor,
            fontFamily = FontFamily.Monospace,
            fontWeight = FontWeight.Bold,
            fontSize = 15.sp
        )
        Spacer(Modifier.height(10.dp))

        if (!hasAllFilesAccess && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            OutlinedButton(
                onClick = {
                    val intent = Intent(
                        Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                        Uri.parse("package:${context.packageName}")
                    )
                    context.startActivity(intent)
                },
                colors = ButtonDefaults.outlinedButtonColors(containerColor = panel, contentColor = warn)
            ) {
                Text("[ GRANT ALL-FILES ACCESS ]", fontFamily = FontFamily.Monospace, fontSize = 11.sp)
            }
            Spacer(Modifier.height(10.dp))
        }

        Row(
            modifier = Modifier.horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            volumes.forEach { vol ->
                OutlinedButton(
                    onClick = {
                        selectedVolume = vol
                        hogs = emptyList()
                    },
                    colors = ButtonDefaults.outlinedButtonColors(
                        containerColor = if (selectedVolume == vol) dim else panel,
                        contentColor = phosphor
                    )
                ) {
                    Text("[${vol.label}]", fontFamily = FontFamily.Monospace, fontSize = 11.sp)
                }
            }
        }

        Spacer(Modifier.height(12.dp))

        Box(
            modifier = Modifier
                .fillMaxWidth()
                .background(panel)
                .border(1.dp, phosphor)
                .padding(12.dp)
        ) {
            Column {
                Text("MOUNT: ${selectedVolume.root.path}", color = phosphor, fontFamily = FontFamily.Monospace, fontSize = 11.sp)
                Text("FREE:  ${formatBytes(freeBytes)} /${formatBytes(totalBytes)}", color = phosphor, fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold, fontSize = 12.sp)
            }
        }

        Spacer(Modifier.height(12.dp))

        OutlinedButton(
            enabled = !isScanning,
            onClick = {
                isScanning = true
                scope.launch {
                    val results = withContext(Dispatchers.IO) {
                        selectedVolume.root.listFiles()
                            ?.filter { it.isDirectory }
                            ?.map { dir -> FolderHog(dir.name, folderSize(dir)) }
                            ?.sortedByDescending { it.sizeBytes }
                            ?.take(25)
                            ?: emptyList()
                    }
                    hogs = results
                    isScanning = false
                }
            },
            colors = ButtonDefaults.outlinedButtonColors(containerColor = panel, contentColor = phosphor)
        ) {
            Text(
                if (isScanning) "[ SCANNING VOLUME... ]" else "[ SCAN SPACE HOGS ]",
                fontFamily = FontFamily.Monospace,
                fontWeight = FontWeight.Bold
            )
        }

        Spacer(Modifier.height(12.dp))

        val maxHog = hogs.firstOrNull()?.sizeBytes?.coerceAtLeast(1L) ?: 1L

        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .background(panel)
                .border(1.dp, dim)
                .padding(10.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp)
        ) {
            items(hogs) { hog ->
                val bars = ((hog.sizeBytes.toDouble() / maxHog) * 10).toInt().coerceIn(1, 10)
                val gauge = "█".repeat(bars) + "░".repeat(10 - bars)
                Text(
                    text = "${formatBytes(hog.sizeBytes)} [$gauge] ${hog.name}",
                    color = phosphor,
                    fontFamily = FontFamily.Monospace,
                    fontSize = 11.sp
                )
            }
        }
    }
}