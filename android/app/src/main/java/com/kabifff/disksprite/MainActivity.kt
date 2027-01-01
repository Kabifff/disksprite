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
import androidx.activity.SystemBarStyle
import androidx.activity.compose.LocalActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.kabifff.disksprite.ui.theme.THEMES
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.util.concurrent.atomic.AtomicBoolean

data class StorageTarget(val label: String, val root: File)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent { DiskSpriteAndroidConsole() }
    }
}

private fun hasAllFilesAccess() =
    Build.VERSION.SDK_INT < Build.VERSION_CODES.R || Environment.isExternalStorageManager()

private fun detectVolumes(context: Context): List<StorageTarget> {
    val result = mutableListOf<StorageTarget>()
    val sm = context.getSystemService(Context.STORAGE_SERVICE) as StorageManager
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
        sm.storageVolumes.forEach { vol ->
            val dir = vol.directory
            if (dir != null && dir.exists()) {
                val label = when {
                    vol.isPrimary -> "Internal"
                    vol.getDescription(context).contains("USB", ignoreCase = true) -> "USB OTG"
                    else -> "SD / Ext"
                }
                result.add(StorageTarget(label, dir))
            }
        }
    }
    if (result.isEmpty()) result.add(StorageTarget("Internal", Environment.getExternalStorageDirectory()))
    return result
}

fun formatBytes(bytes: Long): String {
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

    var themeIdx by rememberSaveable { mutableIntStateOf(0) }
    val t = THEMES[themeIdx]

    val activity = LocalActivity.current as? ComponentActivity
    LaunchedEffect(t.retro) {
        activity?.enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT),
            navigationBarStyle = if (t.retro) {
                SystemBarStyle.light(android.graphics.Color.TRANSPARENT, android.graphics.Color.TRANSPARENT)
            } else {
                SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
            },
        )
    }

    var activeTab by remember { mutableStateOf("HOGS") }
    val volumes = remember { detectVolumes(context) }
    var selectedVolume by remember { mutableStateOf(volumes.first()) }
    var storageRefreshTick by remember { mutableIntStateOf(0) }

    var spaceRoot by remember { mutableStateOf<SpaceNode?>(null) }
    var expandedPaths by remember { mutableStateOf<Set<String>>(emptySet()) }
    var lastScanCancelled by remember { mutableStateOf(false) }
    var scanProgressText by remember { mutableStateOf("") }
    var statusMessage by remember { mutableStateOf("") }
    var junkFiles by remember { mutableStateOf<List<File>>(emptyList()) }
    var isScanning by remember { mutableStateOf(false) }
    var cancelFlag by remember { mutableStateOf<AtomicBoolean?>(null) }
    var activeScanJob by remember { mutableStateOf<Job?>(null) }
    var confirmDeleteNode by remember { mutableStateOf<SpaceNode?>(null) }

    // Checked again on every return to the app, because access is granted on a settings screen.
    var allFilesAccess by remember { mutableStateOf(hasAllFilesAccess()) }
    LifecycleResumeEffect(Unit) {
        allFilesAccess = hasAllFilesAccess()
        onPauseOrDispose { }
    }

    fun stopScan() {
        cancelFlag?.set(true)
    }

    fun scanDrive(root: File, expandAll: Boolean) {
        cancelFlag?.set(true)
        activeScanJob?.cancel()
        val flag = AtomicBoolean(false)
        cancelFlag = flag
        isScanning = true
        lastScanCancelled = false
        statusMessage = ""
        scanProgressText = "Scanning ${root.path}..."

        activeScanJob = scope.launch {
            val result = withContext(Dispatchers.IO) {
                scanSpaceTree(
                    root = root,
                    isCancelled = { flag.get() },
                    onProgress = { dirs, files, bytes ->
                        scope.launch {
                            scanProgressText = "Scanning... $dirs folders · $files files · ${formatBytes(bytes).trim()}"
                        }
                    },
                )
            }
            spaceRoot = result.root
            lastScanCancelled = result.cancelled
            expandedPaths = if (expandAll) allFolderPaths(result.root) else emptySet()
            isScanning = false
            cancelFlag = null
            scanProgressText = ""
            storageRefreshTick++
        }
    }

    fun rescanFolder(node: SpaceNode) {
        val currentRoot = spaceRoot ?: return
        if (node.file.absolutePath == currentRoot.file.absolutePath) {
            scanDrive(currentRoot.file, expandAll = false)
            return
        }
        isScanning = true
        scanProgressText = "Rescanning ${node.file.name}..."
        scope.launch {
            val res = withContext(Dispatchers.IO) { scanSpaceTree(node.file) }
            spaceRoot = replaceSubtreeByPath(currentRoot, node.file.absolutePath, res.root)
            isScanning = false
            scanProgressText = ""
            storageRefreshTick++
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

    val stat = remember(selectedVolume, storageRefreshTick) {
        try { StatFs(selectedVolume.root.path) } catch (_: Exception) { null }
    }
    val totalBytes = stat?.let { it.blockCountLong * it.blockSizeLong } ?: 0L
    val freeBytes = stat?.let { it.availableBlocksLong * it.blockSizeLong } ?: 0L

    val visibleRows = remember(spaceRoot, expandedPaths) {
        spaceRoot?.let { flattenSpaceTree(it, expandedPaths) } ?: emptyList()
    }

    confirmDeleteNode?.let { target ->
        val rootBytes = spaceRoot?.sizeBytes?.coerceAtLeast(1L) ?: 1L
        val pct = (target.sizeBytes * 100.0 / rootBytes)
        val kindDetail = when {
            target.isLink -> "Symbolic link (target untouched)"
            target.isDir -> "Folder containing ${target.dirCount} subfolder(s) and ${target.fileCount} file(s)"
            else -> "File"
        }
        AlertDialog(
            onDismissRequest = { confirmDeleteNode = null },
            containerColor = t.panel,
            shape = t.shape,
            title = {
                Text(
                    if (t.retro) "Analyze & delete?" else "ANALYZE & DELETE?",
                    color = t.warn,
                    fontFamily = t.font,
                    fontWeight = FontWeight.Bold,
                )
            },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(target.file.name, color = t.fg, fontFamily = t.font, fontWeight = FontWeight.Bold)
                    Text(target.file.absolutePath, color = t.fg, fontFamily = t.font, fontSize = 12.sp)
                    Text(
                        "$kindDetail\nSize: ${formatBytes(target.sizeBytes).trim()} (${String.format("%.1f", pct)}% of scan)",
                        color = t.fg,
                        fontFamily = t.font,
                        fontSize = 13.sp,
                    )
                    if (target.isDir) {
                        Spacer(Modifier.height(4.dp))
                        SpriteButton(t, "Rescan this folder", color = t.accent(1), onClick = {
                            confirmDeleteNode = null
                            rescanFolder(target)
                        })
                    }
                }
            },
            confirmButton = {
                SpriteButton(t, "Delete", danger = true, onClick = {
                    confirmDeleteNode = null
                    scope.launch {
                        val deleted = withContext(Dispatchers.IO) {
                            deleteNodeSafely(target.file, selectedVolume.root)
                        }
                        if (deleted) {
                            spaceRoot = spaceRoot?.let { removeNodeByPath(it, target.file.absolutePath) }
                            expandedPaths = expandedPaths - target.file.absolutePath
                            statusMessage = "Deleted ${target.file.name} (${formatBytes(target.sizeBytes).trim()} freed)"
                        } else {
                            if (target.file.exists() && target.isDir) {
                                val refreshed = withContext(Dispatchers.IO) { scanSpaceTree(target.file).root }
                                spaceRoot = spaceRoot?.let { replaceSubtreeByPath(it, target.file.absolutePath, refreshed) }
                            }
                            statusMessage = "Could not delete ${target.file.name} (check permissions or open files)"
                        }
                        storageRefreshTick++
                    }
                })
            },
            dismissButton = { SpriteButton(t, "Cancel", onClick = { confirmDeleteNode = null }) },
        )
    }

    val side = Modifier.padding(horizontal = 16.dp)
    val junkMax = junkFiles.maxOfOrNull { it.length() }?.coerceAtLeast(1L) ?: 1L

    LazyColumn(
        modifier = Modifier.fillMaxSize().background(t.bg),
        contentPadding = WindowInsets.safeDrawing.only(WindowInsetsSides.Bottom).add(WindowInsets(bottom = 16.dp)).asPaddingValues(),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item { Header(t) { themeIdx = (themeIdx + 1) % THEMES.size } }

        if (!allFilesAccess && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            item {
                SpriteButton(t, "Grant all-files access", modifier = side.fillMaxWidth(), color = t.accent(1), onClick = {
                    context.startActivity(Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION, Uri.parse("package:${context.packageName}")))
                })
            }
        }

        item {
            Row(side.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                volumes.forEach { vol ->
                    SpriteButton(t, vol.label, color = if (selectedVolume == vol) t.accent(4) else t.panel, onClick = {
                        stopScan()
                        selectedVolume = vol
                        spaceRoot = null
                        expandedPaths = emptySet()
                        junkFiles = emptyList()
                        statusMessage = ""
                    })
                }
            }
        }

        item { Box(side) { StorageCard(t, selectedVolume.root.path, freeBytes, totalBytes) } }

        item {
            Row(side, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                listOf("HOGS" to "Space hogs", "JUNK" to "Junk / APKs").forEachIndexed { i, (id, label) ->
                    SpriteButton(t, label, modifier = Modifier.weight(1f), color = if (activeTab == id) t.accent(3 + 2 * i) else t.panel, onClick = { activeTab = id })
                }
            }
        }

        if (activeTab == "HOGS") {
            item {
                Row(side, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    SpriteButton(
                        t,
                        if (isScanning) "Scanning..." else "Scan drive",
                        modifier = Modifier.weight(1f),
                        color = t.accent(0),
                        enabled = !isScanning,
                        onClick = { scanDrive(selectedVolume.root, expandAll = false) },
                    )
                    if (isScanning) {
                        SpriteButton(t, "Stop", danger = true, onClick = { stopScan() })
                    } else {
                        SpriteButton(
                            t,
                            "Scan & expand",
                            modifier = Modifier.weight(1f),
                            color = t.accent(1),
                            onClick = { scanDrive(selectedVolume.root, expandAll = true) },
                        )
                    }
                }
            }

            if (scanProgressText.isNotEmpty()) {
                item {
                    Text(scanProgressText, modifier = side, color = t.fg, fontFamily = t.font, fontSize = 12.sp)
                }
            }

            spaceRoot?.let { root ->
                item {
                    Column(side, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        val stateLabel = if (lastScanCancelled) "Partial scan" else "Scanned"
                        Text(
                            "$stateLabel: ${formatBytes(root.sizeBytes).trim()} · ${root.dirCount} folders · ${root.fileCount} files",
                            color = t.fg,
                            fontFamily = t.font,
                            fontWeight = FontWeight.Bold,
                            fontSize = 13.sp,
                        )
                        if (statusMessage.isNotEmpty()) {
                            Text(statusMessage, color = t.warn, fontFamily = t.font, fontSize = 12.sp)
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            SpriteButton(
                                t,
                                "Expand all",
                                modifier = Modifier.weight(1f),
                                color = t.accent(2),
                                onClick = { expandedPaths = allFolderPaths(root) },
                            )
                            SpriteButton(
                                t,
                                "Collapse all",
                                modifier = Modifier.weight(1f),
                                color = t.panel,
                                onClick = { expandedPaths = emptySet() },
                            )
                        }
                    }
                }
            }

            itemsIndexed(visibleRows, key = { _, r -> r.node.file.absolutePath }) { i, row ->
                Box(side) {
                    TreeFileRow(
                        t = t,
                        row = row,
                        color = if (t.retro) t.accent(i) else t.fg,
                        onRowClick = {
                            if (row.node.isDir && row.node.children.isNotEmpty()) {
                                val path = row.node.file.absolutePath
                                expandedPaths = if (path in expandedPaths) expandedPaths - path else expandedPaths + path
                            } else {
                                confirmDeleteNode = row.node
                            }
                        },
                        onDeleteClick = { confirmDeleteNode = row.node },
                    )
                }
            }
        } else {
            item {
                Row(side, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    SpriteButton(t, if (isScanning) "Scanning..." else "Find junk", modifier = Modifier.weight(1f), color = t.accent(0), enabled = !isScanning, onClick = { scanJunk(selectedVolume.root) })
                    if (junkFiles.isNotEmpty()) {
                        SpriteButton(t, "Purge all (${junkFiles.size})", danger = true, onClick = {
                            junkFiles.forEach { it.deleteRecursively() }
                            junkFiles = emptyList()
                            storageRefreshTick++
                        })
                    }
                }
            }
            itemsIndexed(junkFiles) { i, f ->
                Box(side) { FileRow(t, f.name, if (f.isDirectory) "Empty folder" else "File", f.length(), f.length().toFloat() / junkMax, if (t.retro) t.accent(i) else t.warn, onClick = null) }
            }
        }
    }
}
