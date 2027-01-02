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
import android.webkit.MimeTypeMap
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
import androidx.core.content.FileProvider
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.kabifff.disksprite.ui.theme.THEMES
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.util.Locale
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

private fun previewFile(context: Context, file: File): String? = runCatching {
    val uri = FileProvider.getUriForFile(context, "${context.packageName}.updateprovider", file)
    val ext = file.extension.lowercase(Locale.US)
    val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext) ?: "*/*"
    val intent = Intent(Intent.ACTION_VIEW).apply {
        setDataAndType(uri, mime)
        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }
    context.startActivity(Intent.createChooser(intent, "Open ${file.name}"))
    null
}.getOrElse { err ->
    "Could not open ${file.name}: ${err.message}"
}

fun formatBytes(bytes: Long): String {
    var value = bytes.toDouble()
    val units = arrayOf("B", "KB", "MB", "GB", "TB")
    var idx = 0
    while (value >= 1024.0 && idx < units.lastIndex) {
        value /= 1024.0
        idx++
    }
    return String.format(Locale.US, "%6.1f %s", value, units[idx])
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
    var hogsSubView by remember { mutableStateOf("TREE") }
    val volumes = remember { detectVolumes(context) }
    var selectedVolume by remember { mutableStateOf(volumes.first()) }
    var storageRefreshTick by remember { mutableIntStateOf(0) }

    // Space Hogs state
    var spaceRoot by remember { mutableStateOf<SpaceNode?>(null) }
    var treemapStack by remember { mutableStateOf<List<SpaceNode>>(emptyList()) }
    var expandedPaths by remember { mutableStateOf<Set<String>>(emptySet()) }
    var searchQuery by remember { mutableStateOf("") }
    var minSizeBytes by remember { mutableLongStateOf(0L) }
    var selectedCategory by remember { mutableStateOf<FileCategory?>(null) }
    var lastScanCancelled by remember { mutableStateOf(false) }
    var scanProgressText by remember { mutableStateOf("") }
    var statusMessage by remember { mutableStateOf("") }
    var isScanning by remember { mutableStateOf(false) }
    var cancelFlag by remember { mutableStateOf<AtomicBoolean?>(null) }
    var activeScanJob by remember { mutableStateOf<Job?>(null) }
    var confirmDeleteNode by remember { mutableStateOf<SpaceNode?>(null) }

    // Smarter Junk Cleaner state
    var junkItems by remember { mutableStateOf<List<JunkItem>>(emptyList()) }
    var selectedJunkPaths by remember { mutableStateOf<Set<String>>(emptySet()) }

    // Duplicate File Hunter state
    var dupeGroups by remember { mutableStateOf<List<DuplicateGroup>>(emptyList()) }
    var selectedDupePaths by remember { mutableStateOf<Set<String>>(emptySet()) }

    // Software updater state (opt-in automatic checks with startup + 6h / 12h / 24h / weekly intervals)
    val updateStore = remember { DiskSpriteUpdateStore(context.applicationContext) }
    val updateManager = remember { DiskSpriteUpdateManager(context.applicationContext) }
    var updateMode by remember { mutableStateOf(updateStore.loadMode()) }
    var checkOnStartup by remember { mutableStateOf(updateStore.loadCheckOnStartup()) }
    var updateInterval by remember { mutableStateOf(updateStore.loadInterval()) }
    var isCheckingUpdate by remember { mutableStateOf(false) }
    var isDownloadingUpdate by remember { mutableStateOf(false) }
    var downloadFraction by remember { mutableFloatStateOf(0f) }
    var updateStatus by remember { mutableStateOf("") }
    var updateAvailable by remember { mutableStateOf(false) }
    var latestRelease by remember { mutableStateOf<ReleaseUpdateInfo?>(null) }
    var showUpdateDialog by remember { mutableStateOf(false) }

    suspend fun performApkDownloadAndInstall(release: ReleaseUpdateInfo) {
        isDownloadingUpdate = true
        downloadFraction = 0f
        updateStatus = "Downloading ${release.assetName}…"
        runCatching {
            updateManager.downloadAndVerifyApk(release) { frac ->
                downloadFraction = frac
            }
        }.onSuccess { apkFile ->
            if (release.sha256.isNotBlank()) {
                updateStore.saveLastInstalledSha(release.sha256)
            }
            updateStore.saveSkippedId("")
            isDownloadingUpdate = false
            downloadFraction = 1f
            updateStatus = "Verified ${release.assetName} (SHA-256 OK) — opening installer…"
            runCatching {
                context.startActivity(updateManager.buildInstallApkIntent(apkFile))
            }.onFailure { err ->
                updateStatus = "Installer failed to launch: ${err.message}"
            }
        }.onFailure { err ->
            isDownloadingUpdate = false
            updateStatus = "Download failed: ${err.message}"
        }
    }

    fun runUpdateCheck(interactive: Boolean) {
        if (isCheckingUpdate || isDownloadingUpdate) return
        scope.launch {
            isCheckingUpdate = true
            if (interactive) updateStatus = "Checking GitHub Releases…"
            runCatching {
                updateManager.checkForUpdates(
                    currentVersion = BuildConfig.VERSION_NAME,
                    skippedId = updateStore.loadSkippedId(),
                    lastInstalledSha = updateStore.loadLastInstalledSha(),
                )
            }.onSuccess { result ->
                updateStore.saveLastCheckMs(System.currentTimeMillis())
                isCheckingUpdate = false
                latestRelease = result.release
                updateAvailable = result.updateAvailable && (interactive || !result.skipped)
                updateStatus = result.summary
                val rel = result.release
                if (!interactive &&
                    result.updateAvailable &&
                    !result.skipped &&
                    rel != null &&
                    updateMode == UpdateMode.AUTO_INSTALL &&
                    !isScanning
                ) {
                    performApkDownloadAndInstall(rel)
                }
            }.onFailure { err ->
                isCheckingUpdate = false
                if (interactive) updateStatus = "Update check failed: ${err.message}"
            }
        }
    }

    LaunchedEffect(Unit) {
        val startupDue = UpdateEvaluator.shouldRunScheduledCheck(
            mode = updateMode,
            checkOnStartup = checkOnStartup,
            interval = updateInterval,
            lastCheckEpochMs = updateStore.loadLastCheckMs(),
            nowEpochMs = System.currentTimeMillis(),
            isStartup = true,
        )
        if (startupDue) runUpdateCheck(interactive = false)
        while (true) {
            delay(15L * 60_000L)
            val periodicDue = UpdateEvaluator.shouldRunScheduledCheck(
                mode = updateMode,
                checkOnStartup = checkOnStartup,
                interval = updateInterval,
                lastCheckEpochMs = updateStore.loadLastCheckMs(),
                nowEpochMs = System.currentTimeMillis(),
                isStartup = false,
            )
            if (periodicDue) runUpdateCheck(interactive = false)
        }
    }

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
        selectedCategory = null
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
            treemapStack = listOf(result.root)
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
            val updated = replaceSubtreeByPath(currentRoot, node.file.absolutePath, res.root)
            spaceRoot = updated
            treemapStack = listOf(updated)
            isScanning = false
            scanProgressText = ""
            storageRefreshTick++
        }
    }

    fun scanDupes(root: File) {
        cancelFlag?.set(true)
        activeScanJob?.cancel()
        val flag = AtomicBoolean(false)
        cancelFlag = flag
        isScanning = true
        statusMessage = ""
        scanProgressText = "Scanning duplicates in ${root.path}..."

        activeScanJob = scope.launch {
            val found = withContext(Dispatchers.IO) {
                findDuplicateGroups(
                    root = root,
                    isCancelled = { flag.get() },
                    onProgress = { msg -> scope.launch { scanProgressText = msg } },
                )
            }
            dupeGroups = found
            selectedDupePaths = selectDuplicatesByStrategy(found, keepNewest = true)
            isScanning = false
            cancelFlag = null
            scanProgressText = ""
        }
    }

    fun scanJunk(root: File) {
        cancelFlag?.set(true)
        activeScanJob?.cancel()
        val flag = AtomicBoolean(false)
        cancelFlag = flag
        isScanning = true
        statusMessage = ""
        scanProgressText = "Scanning junk recursively..."

        activeScanJob = scope.launch {
            val found = withContext(Dispatchers.IO) {
                scanJunkRecursive(
                    root = root,
                    isCancelled = { flag.get() },
                    onProgress = { msg -> scope.launch { scanProgressText = msg } },
                )
            }
            junkItems = found
            selectedJunkPaths = found.map { it.file.absolutePath }.toSet()
            isScanning = false
            cancelFlag = null
            scanProgressText = ""
        }
    }

    val stat = remember(selectedVolume, storageRefreshTick) {
        try { StatFs(selectedVolume.root.path) } catch (_: Exception) { null }
    }
    val totalBytes = stat?.let { it.blockCountLong * it.blockSizeLong } ?: 0L
    val freeBytes = stat?.let { it.availableBlocksLong * it.blockSizeLong } ?: 0L

    if (showUpdateDialog) {
        DiskSpriteUpdateDialog(
            t = t,
            updateMode = updateMode,
            checkOnStartup = checkOnStartup,
            updateInterval = updateInterval,
            isChecking = isCheckingUpdate,
            isDownloading = isDownloadingUpdate,
            downloadFraction = downloadFraction,
            statusText = updateStatus,
            updateAvailable = updateAvailable,
            latestRelease = latestRelease,
            onSelectMode = { mode ->
                updateMode = mode
                updateStore.saveMode(mode)
                if (mode != UpdateMode.MANUAL && latestRelease == null && checkOnStartup) {
                    runUpdateCheck(interactive = false)
                } else if (mode == UpdateMode.AUTO_INSTALL && updateAvailable && latestRelease != null && !isScanning) {
                    scope.launch { performApkDownloadAndInstall(latestRelease!!) }
                }
            },
            onSetCheckOnStartup = { enabled ->
                checkOnStartup = enabled
                updateStore.saveCheckOnStartup(enabled)
            },
            onSelectInterval = { interval ->
                updateInterval = interval
                updateStore.saveInterval(interval)
            },
            onCheckNow = { runUpdateCheck(interactive = true) },
            onDownloadAndInstall = {
                val rel = latestRelease
                if (rel != null && !isCheckingUpdate && !isDownloadingUpdate) {
                    scope.launch { performApkDownloadAndInstall(rel) }
                }
            },
            onSkipBuild = {
                val rel = latestRelease
                if (rel != null) {
                    updateStore.saveSkippedId(rel.sha256.ifBlank { rel.tagName })
                    updateAvailable = false
                    updateStatus = "Skipped ${rel.versionLabel} — tap Check Now anytime to install."
                }
            },
            onOpenReleaseUrl = { url ->
                runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) }
            },
            onDismiss = { showUpdateDialog = false },
        )
    }

    val filteredRoot = remember(spaceRoot, searchQuery, minSizeBytes) {
        val root = spaceRoot ?: return@remember null
        if (searchQuery.isBlank() && minSizeBytes <= 0L) root
        else filterSpaceTree(root, query = searchQuery, minBytes = minSizeBytes)
    }

    val visibleRows = remember(filteredRoot, expandedPaths, searchQuery, minSizeBytes) {
        val root = filteredRoot ?: return@remember emptyList()
        val effectiveExpanded = if (searchQuery.isNotBlank() || minSizeBytes > 0L) allFolderPaths(root) else expandedPaths
        flattenSpaceTree(root, effectiveExpanded)
    }

    val largestFiles = remember(spaceRoot, searchQuery, minSizeBytes) {
        spaceRoot?.let { topLargestFiles(it, limit = 100, query = searchQuery, minBytes = minSizeBytes) } ?: emptyList()
    }

    val categories = remember(spaceRoot) {
        spaceRoot?.let { categorizeSpaceTree(it) } ?: emptyList()
    }

    confirmDeleteNode?.let { target ->
        val rootBytes = spaceRoot?.sizeBytes?.coerceAtLeast(1L) ?: 1L
        val pct = (target.sizeBytes * 100.0 / rootBytes)
        val kindDetail = when {
            target.isLink -> "Symbolic link (target untouched)"
            target.isDir -> "Folder containing ${target.dirCount} subfolder(s) and ${target.fileCount} file(s)"
            else -> "File (${classifyFileCategory(target.file).label})"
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
                        "$kindDetail\nSize: ${formatBytes(target.sizeBytes).trim()} (${String.format(Locale.US, "%.1f", pct)}% of scan)",
                        color = t.fg,
                        fontFamily = t.font,
                        fontSize = 13.sp,
                    )
                    Spacer(Modifier.height(4.dp))
                    if (target.isDir) {
                        SpriteButton(t, "Rescan this folder", color = t.accent(1), onClick = {
                            confirmDeleteNode = null
                            rescanFolder(target)
                        })
                    } else if (!target.isLink) {
                        SpriteButton(t, "Preview file", color = t.accent(3), onClick = {
                            val err = previewFile(context, target.file)
                            if (err != null) statusMessage = err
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
                            val nextRoot = spaceRoot?.let { removeNodeByPath(it, target.file.absolutePath) }
                            spaceRoot = nextRoot
                            treemapStack = if (nextRoot != null) listOf(nextRoot) else emptyList()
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

    LazyColumn(
        modifier = Modifier.fillMaxSize().background(t.bg),
        contentPadding = WindowInsets.safeDrawing.only(WindowInsetsSides.Bottom).add(WindowInsets(bottom = 16.dp)).asPaddingValues(),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Header(
                t = t,
                updateAvailable = updateAvailable,
                onSwitchTheme = { themeIdx = (themeIdx + 1) % THEMES.size },
                onOpenUpdates = { showUpdateDialog = true },
            )
        }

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
                        treemapStack = emptyList()
                        expandedPaths = emptySet()
                        selectedCategory = null
                        junkItems = emptyList()
                        selectedJunkPaths = emptySet()
                        dupeGroups = emptyList()
                        selectedDupePaths = emptySet()
                        statusMessage = ""
                    })
                }
            }
        }

        item { Box(side) { StorageCard(t, selectedVolume.root.path, freeBytes, totalBytes) } }

        item {
            Row(side, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                listOf("HOGS" to "Space hogs", "DUPES" to "Duplicates", "JUNK" to "Junk").forEachIndexed { i, (id, label) ->
                    SpriteButton(
                        t,
                        label,
                        modifier = Modifier.weight(1f),
                        color = if (activeTab == id) t.accent(i * 2 + 1) else t.panel,
                        onClick = { activeTab = id },
                    )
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
                    Column(side, verticalArrangement = Arrangement.spacedBy(8.dp)) {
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

                        // Sub-view switcher: Tree | Top files | Categories | Treemap
                        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            listOf("TREE" to "Tree", "TOP" to "Top files", "CATS" to "Categories", "MAP" to "Treemap").forEachIndexed { idx, (id, lbl) ->
                                SpriteButton(
                                    t,
                                    lbl,
                                    color = if (hogsSubView == id) t.accent(idx + 2) else t.panel,
                                    onClick = { hogsSubView = id },
                                )
                            }
                        }

                        // Search & Min-size filters for Tree and Top files
                        if (hogsSubView == "TREE" || hogsSubView == "TOP") {
                            OutlinedTextField(
                                value = searchQuery,
                                onValueChange = { searchQuery = it },
                                modifier = Modifier.fillMaxWidth(),
                                singleLine = true,
                                label = { Text("Filter name or glob (e.g. *.mp4)", fontFamily = t.font, color = t.fg) },
                                colors = OutlinedTextFieldDefaults.colors(
                                    focusedTextColor = t.fg,
                                    unfocusedTextColor = t.fg,
                                    focusedBorderColor = t.fg,
                                    unfocusedBorderColor = t.dim,
                                    focusedContainerColor = t.panel,
                                    unfocusedContainerColor = t.panel,
                                ),
                            )
                            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                listOf(
                                    "Any" to 0L,
                                    "10 MB+" to 10L * 1024 * 1024,
                                    "100 MB+" to 100L * 1024 * 1024,
                                    "500 MB+" to 500L * 1024 * 1024,
                                ).forEach { (lbl, threshold) ->
                                    SpriteButton(
                                        t,
                                        lbl,
                                        color = if (minSizeBytes == threshold) t.accent(1) else t.panel,
                                        onClick = { minSizeBytes = threshold },
                                    )
                                }
                            }
                        }

                        if (hogsSubView == "TREE") {
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                SpriteButton(
                                    t,
                                    "Expand all",
                                    modifier = Modifier.weight(1f),
                                    color = t.accent(2),
                                    onClick = { expandedPaths = allFolderPaths(filteredRoot ?: root) },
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

                when (hogsSubView) {
                    "TREE" -> {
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
                    }
                    "TOP" -> {
                        val rootTotal = root.sizeBytes.coerceAtLeast(1L).toFloat()
                        itemsIndexed(largestFiles, key = { _, f -> f.file.absolutePath }) { i, fileNode ->
                            Box(side) {
                                val row = VisibleTreeRow(
                                    node = fileNode,
                                    depth = 0,
                                    isExpanded = false,
                                    shareOfRoot = (fileNode.sizeBytes / rootTotal).coerceIn(0f, 1f),
                                )
                                TreeFileRow(
                                    t = t,
                                    row = row,
                                    color = if (t.retro) t.accent(i) else t.fg,
                                    onRowClick = { confirmDeleteNode = fileNode },
                                    onDeleteClick = { confirmDeleteNode = fileNode },
                                )
                            }
                        }
                    }
                    "CATS" -> {
                        val rootTotal = root.sizeBytes.coerceAtLeast(1L).toFloat()
                        itemsIndexed(categories) { i, cat ->
                            val isSelected = selectedCategory == cat.category
                            Box(side) {
                                FileRow(
                                    t = t,
                                    name = "${if (isSelected) "▾ " else "▸ "}${cat.category.label}",
                                    kind = "${cat.fileCount} files",
                                    bytes = cat.sizeBytes,
                                    share = (cat.sizeBytes / rootTotal).coerceIn(0.02f, 1f),
                                    color = if (t.retro) t.accent(i) else t.fg,
                                    onClick = { selectedCategory = if (isSelected) null else cat.category },
                                )
                            }
                        }
                        selectedCategory?.let { chosen ->
                            val filesInCat = categories.firstOrNull { it.category == chosen }?.files?.take(60) ?: emptyList()
                            itemsIndexed(filesInCat, key = { _, f -> "cat_${f.file.absolutePath}" }) { i, fNode ->
                                Box(side) {
                                    TreeFileRow(
                                        t = t,
                                        row = VisibleTreeRow(fNode, depth = 1, isExpanded = false, shareOfRoot = (fNode.sizeBytes / rootTotal).coerceIn(0f, 1f)),
                                        color = if (t.retro) t.accent(i) else t.fg,
                                        onRowClick = { confirmDeleteNode = fNode },
                                        onDeleteClick = { confirmDeleteNode = fNode },
                                    )
                                }
                            }
                        }
                    }
                    "MAP" -> {
                        val activeNode = treemapStack.lastOrNull() ?: root
                        item {
                            Column(side, verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Text(
                                        "${activeNode.file.name.ifEmpty { activeNode.file.path }} (${formatBytes(activeNode.sizeBytes).trim()})",
                                        Modifier.weight(1f),
                                        color = t.fg,
                                        fontFamily = t.font,
                                        fontWeight = FontWeight.Bold,
                                        fontSize = 13.sp,
                                    )
                                    if (treemapStack.size > 1) {
                                        SpriteButton(t, "Up", color = t.accent(1), onClick = {
                                            treemapStack = treemapStack.dropLast(1)
                                        })
                                    }
                                }
                                TreemapCard(
                                    t = t,
                                    node = activeNode,
                                    onDrillDown = { folder -> treemapStack = treemapStack + folder },
                                    onSelectFile = { fileNode -> confirmDeleteNode = fileNode },
                                )
                            }
                        }
                    }
                }
            }
        } else if (activeTab == "DUPES") {
            item {
                Column(side, verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        SpriteButton(
                            t,
                            if (isScanning) "Scanning..." else "Find duplicates",
                            modifier = Modifier.weight(1f),
                            color = t.accent(0),
                            enabled = !isScanning,
                            onClick = { scanDupes(selectedVolume.root) },
                        )
                        if (isScanning) {
                            SpriteButton(t, "Stop", danger = true, onClick = { stopScan() })
                        }
                    }
                    if (scanProgressText.isNotEmpty()) {
                        Text(scanProgressText, color = t.fg, fontFamily = t.font, fontSize = 12.sp)
                    }
                    if (statusMessage.isNotEmpty()) {
                        Text(statusMessage, color = t.warn, fontFamily = t.font, fontSize = 12.sp)
                    }
                    if (dupeGroups.isNotEmpty()) {
                        val markedSize = dupeGroups.flatMap { it.files }
                            .filter { it.file.absolutePath in selectedDupePaths }
                            .sumOf { it.sizeBytes }
                        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            SpriteButton(t, "Keep newest", color = t.accent(2), onClick = {
                                selectedDupePaths = selectDuplicatesByStrategy(dupeGroups, keepNewest = true)
                            })
                            SpriteButton(t, "Keep oldest", color = t.accent(3), onClick = {
                                selectedDupePaths = selectDuplicatesByStrategy(dupeGroups, keepNewest = false)
                            })
                            SpriteButton(t, "Clear", color = t.panel, onClick = { selectedDupePaths = emptySet() })
                        }
                        if (selectedDupePaths.isNotEmpty()) {
                            SpriteButton(
                                t,
                                "Delete marked (${selectedDupePaths.size} · ${formatBytes(markedSize).trim()})",
                                modifier = Modifier.fillMaxWidth(),
                                danger = true,
                                onClick = {
                                    val targets = selectedDupePaths.toList()
                                    scope.launch {
                                        var freed = 0L
                                        val deletedSet = HashSet<String>()
                                        withContext(Dispatchers.IO) {
                                            for (p in targets) {
                                                val f = File(p)
                                                val sz = f.length()
                                                if (deleteNodeSafely(f, selectedVolume.root)) {
                                                    deletedSet.add(p)
                                                    freed += sz
                                                }
                                            }
                                        }
                                        dupeGroups = dupeGroups.mapNotNull { g ->
                                            val rem = g.files.filter { it.file.absolutePath !in deletedSet }
                                            if (rem.size > 1) g.copy(files = rem) else null
                                        }
                                        selectedDupePaths = selectedDupePaths - deletedSet
                                        statusMessage = "Deleted ${deletedSet.size} duplicate(s) (${formatBytes(freed).trim()} freed)"
                                        storageRefreshTick++
                                    }
                                },
                            )
                        }
                    }
                }
            }
            dupeGroups.forEachIndexed { gIdx, grp ->
                item(key = "grp_${grp.sha256}_${grp.sizeBytes}") {
                    Text(
                        "Group #${gIdx + 1} · ${grp.files.size} copies · ${formatBytes(grp.sizeBytes).trim()} each",
                        modifier = side,
                        color = t.fg,
                        fontFamily = t.font,
                        fontWeight = FontWeight.Bold,
                        fontSize = 13.sp,
                    )
                }
                itemsIndexed(grp.files, key = { _, df -> "dup_${df.file.absolutePath}" }) { i, df ->
                    val path = df.file.absolutePath
                    val checked = path in selectedDupePaths
                    Box(side) {
                        SelectableFileRow(
                            t = t,
                            title = df.file.name,
                            subtitle = df.file.parent ?: path,
                            bytes = df.sizeBytes,
                            checked = checked,
                            accentColor = if (t.retro) t.accent(i) else t.fg,
                            onToggle = {
                                selectedDupePaths = if (checked) selectedDupePaths - path else selectedDupePaths + path
                            },
                            onInspect = {
                                val err = previewFile(context, df.file)
                                if (err != null) statusMessage = err
                            },
                        )
                    }
                }
            }
        } else {
            item {
                Column(side, verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        SpriteButton(
                            t,
                            if (isScanning) "Scanning..." else "Find junk",
                            modifier = Modifier.weight(1f),
                            color = t.accent(0),
                            enabled = !isScanning,
                            onClick = { scanJunk(selectedVolume.root) },
                        )
                        if (isScanning) {
                            SpriteButton(t, "Stop", danger = true, onClick = { stopScan() })
                        }
                    }
                    if (scanProgressText.isNotEmpty()) {
                        Text(scanProgressText, color = t.fg, fontFamily = t.font, fontSize = 12.sp)
                    }
                    if (statusMessage.isNotEmpty()) {
                        Text(statusMessage, color = t.warn, fontFamily = t.font, fontSize = 12.sp)
                    }
                    if (junkItems.isNotEmpty()) {
                        val selBytes = junkItems.filter { it.file.absolutePath in selectedJunkPaths }.sumOf { it.sizeBytes }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            SpriteButton(t, "Select all", modifier = Modifier.weight(1f), color = t.accent(2), onClick = {
                                selectedJunkPaths = junkItems.map { it.file.absolutePath }.toSet()
                            })
                            SpriteButton(t, "Clear", modifier = Modifier.weight(1f), color = t.panel, onClick = {
                                selectedJunkPaths = emptySet()
                            })
                        }
                        if (selectedJunkPaths.isNotEmpty()) {
                            SpriteButton(
                                t,
                                "Delete selected (${selectedJunkPaths.size} · ${formatBytes(selBytes).trim()})",
                                modifier = Modifier.fillMaxWidth(),
                                danger = true,
                                onClick = {
                                    val targets = junkItems.filter { it.file.absolutePath in selectedJunkPaths }
                                    scope.launch {
                                        var freed = 0L
                                        val deletedSet = HashSet<String>()
                                        withContext(Dispatchers.IO) {
                                            for (item in targets) {
                                                if (deleteNodeSafely(item.file, selectedVolume.root)) {
                                                    deletedSet.add(item.file.absolutePath)
                                                    freed += item.sizeBytes
                                                }
                                            }
                                        }
                                        junkItems = junkItems.filter { it.file.absolutePath !in deletedSet }
                                        selectedJunkPaths = selectedJunkPaths - deletedSet
                                        statusMessage = "Removed ${deletedSet.size} junk item(s) (${formatBytes(freed).trim()} freed)"
                                        storageRefreshTick++
                                    }
                                },
                            )
                        }
                    }
                }
            }
            itemsIndexed(junkItems, key = { _, j -> "junk_${j.file.absolutePath}" }) { i, item ->
                val path = item.file.absolutePath
                val checked = path in selectedJunkPaths
                Box(side) {
                    SelectableFileRow(
                        t = t,
                        title = item.file.name,
                        subtitle = "${item.reason} · ${item.file.parent ?: ""}",
                        bytes = item.sizeBytes,
                        checked = checked,
                        accentColor = if (t.retro) t.accent(i) else t.warn,
                        onToggle = {
                            selectedJunkPaths = if (checked) selectedJunkPaths - path else selectedJunkPaths + path
                        },
                        onInspect = if (!item.isDir) {
                            {
                                val err = previewFile(context, item.file)
                                if (err != null) statusMessage = err
                            }
                        } else null,
                    )
                }
            }
        }
    }
}
