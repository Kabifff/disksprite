package com.kabifff.disksprite

import java.io.File
import java.nio.file.Files
import java.util.Locale

data class SpaceNode(
    val file: File,
    val isDir: Boolean,
    val isLink: Boolean = false,
    val sizeBytes: Long = 0L,
    val fileCount: Int = 0,
    val dirCount: Int = 0,
    val lastModifiedMs: Long = 0L,
    val children: List<SpaceNode> = emptyList(),
)

data class VisibleTreeRow(
    val node: SpaceNode,
    val depth: Int,
    val isExpanded: Boolean,
    val shareOfRoot: Float,
)

data class TreeScanResult(
    val root: SpaceNode,
    val cancelled: Boolean,
)

enum class FileCategory(val label: String) {
    VIDEOS("Videos"),
    PHOTOS("Photos"),
    AUDIO("Audio"),
    APKS("APKs"),
    ARCHIVES("Archives"),
    DOCUMENTS("Documents"),
    OTHER("Other"),
}

data class CategorySummary(
    val category: FileCategory,
    val sizeBytes: Long,
    val fileCount: Int,
    val files: List<SpaceNode>,
)

data class TreemapRect(
    val node: SpaceNode,
    val x: Float,
    val y: Float,
    val w: Float,
    val h: Float,
    val colorIndex: Int,
)

fun isSymbolicLinkSafe(file: File): Boolean = try {
    Files.isSymbolicLink(file.toPath())
} catch (_: Exception) {
    false
}

private val spaceNodeComparator = Comparator<SpaceNode> { a, b ->
    val bySize = b.sizeBytes.compareTo(a.sizeBytes)
    if (bySize != 0) return@Comparator bySize
    val byDir = b.isDir.compareTo(a.isDir)
    if (byDir != 0) return@Comparator byDir
    a.file.name.lowercase(Locale.US).compareTo(b.file.name.lowercase(Locale.US))
}

fun scanSpaceTree(
    root: File,
    isCancelled: () -> Boolean = { false },
    onProgress: (dirs: Int, files: Int, bytes: Long) -> Unit = { _, _, _ -> },
    progressIntervalMs: Long = 120L,
): TreeScanResult {
    var scannedDirs = 0
    var scannedFiles = 0
    var scannedBytes = 0L
    var lastEmit = 0L
    var cancelled = false

    fun emit(force: Boolean = false) {
        val now = System.currentTimeMillis()
        if (force || now - lastEmit >= progressIntervalMs) {
            lastEmit = now
            onProgress(scannedDirs, scannedFiles, scannedBytes)
        }
    }

    fun walk(dir: File): SpaceNode {
        scannedDirs++
        emit()

        val rawChildren = try {
            dir.listFiles()
        } catch (_: Exception) {
            null
        } ?: emptyArray()

        val childNodes = ArrayList<SpaceNode>(rawChildren.size)
        var totalSize = 0L
        var totalFiles = 0
        var totalDirs = 0

        for (child in rawChildren) {
            if (isCancelled()) {
                cancelled = true
                break
            }
            if (isSymbolicLinkSafe(child)) {
                childNodes.add(
                    SpaceNode(
                        file = child,
                        isDir = false,
                        isLink = true,
                        sizeBytes = 0L,
                    )
                )
                continue
            }
            val childIsDir = try {
                child.isDirectory
            } catch (_: Exception) {
                false
            }
            if (childIsDir) {
                val sub = walk(child)
                childNodes.add(sub)
                totalSize += sub.sizeBytes
                totalFiles += sub.fileCount
                totalDirs += 1 + sub.dirCount
            } else {
                val len = try {
                    child.length().coerceAtLeast(0L)
                } catch (_: Exception) {
                    0L
                }
                val mtime = try {
                    child.lastModified()
                } catch (_: Exception) {
                    0L
                }
                childNodes.add(
                    SpaceNode(
                        file = child,
                        isDir = false,
                        sizeBytes = len,
                        fileCount = 1,
                        lastModifiedMs = mtime,
                    )
                )
                totalSize += len
                totalFiles += 1
                scannedFiles++
                scannedBytes += len
                emit()
            }
        }

        childNodes.sortWith(spaceNodeComparator)
        val dirMtime = try { dir.lastModified() } catch (_: Exception) { 0L }
        return SpaceNode(
            file = dir,
            isDir = true,
            sizeBytes = totalSize,
            fileCount = totalFiles,
            dirCount = totalDirs,
            lastModifiedMs = dirMtime,
            children = childNodes,
        )
    }

    val rootNode = if (root.isDirectory && !isSymbolicLinkSafe(root)) {
        walk(root)
    } else {
        val link = isSymbolicLinkSafe(root)
        val len = if (link) 0L else try { root.length().coerceAtLeast(0L) } catch (_: Exception) { 0L }
        val mtime = try { root.lastModified() } catch (_: Exception) { 0L }
        SpaceNode(
            file = root,
            isDir = false,
            isLink = link,
            sizeBytes = len,
            fileCount = if (link) 0 else 1,
            lastModifiedMs = mtime,
        )
    }
    emit(force = true)
    return TreeScanResult(root = rootNode, cancelled = cancelled)
}

private fun matchesNameQuery(name: String, query: String): Boolean {
    val q = query.trim().lowercase(Locale.US)
    if (q.isEmpty()) return true
    val lower = name.lowercase(Locale.US)
    if (q.contains('*') || q.contains('?')) {
        val regexStr = buildString {
            append('^')
            for (ch in q) {
                when (ch) {
                    '*' -> append(".*")
                    '?' -> append('.')
                    '.', '+', '(', ')', '[', ']', '{', '}', '^', '$', '|', '\\' -> append('\\').append(ch)
                    else -> append(ch)
                }
            }
            append('$')
        }
        return Regex(regexStr).matches(lower)
    }
    return lower.contains(q)
}

private fun matchesAgeMs(lastModifiedMs: Long, minAgeDays: Int, nowMs: Long): Boolean {
    if (minAgeDays <= 0) return true
    if (lastModifiedMs <= 0L) return false
    return (nowMs - lastModifiedMs) >= minAgeDays.toLong() * 86_400_000L
}

fun filterSpaceTree(
    root: SpaceNode,
    query: String = "",
    minBytes: Long = 0L,
    minAgeDays: Int = 0,
    nowMs: Long = System.currentTimeMillis(),
): SpaceNode? {
    val q = query.trim()
    if (q.isEmpty() && minBytes <= 0L && minAgeDays <= 0) return root

    fun clone(node: SpaceNode, ancestorMatched: Boolean, isRoot: Boolean): SpaceNode? {
        val hit = if (q.isNotEmpty()) matchesNameQuery(node.file.name, q) else true
        if (!node.isDir) {
            if (node.isLink) {
                if ((q.isNotEmpty() && !(hit || ancestorMatched)) || minBytes > 0L || minAgeDays > 0) return null
                return node
            }
            if (!(hit || ancestorMatched)) return null
            if (node.sizeBytes < minBytes) return null
            if (!matchesAgeMs(node.lastModifiedMs, minAgeDays, nowMs)) return null
            return node
        }
        val dirMatched = q.isNotEmpty() && hit
        val kept = ArrayList<SpaceNode>()
        for (child in node.children) {
            val sub = clone(child, ancestorMatched || dirMatched, isRoot = false)
            if (sub != null) kept.add(sub)
        }
        if (kept.isNotEmpty()) {
            kept.sortWith(spaceNodeComparator)
            return rebuildDirStats(node, kept)
        }
        if (dirMatched && node.sizeBytes >= minBytes && matchesAgeMs(node.lastModifiedMs, minAgeDays, nowMs)) {
            return node.copy(children = emptyList(), sizeBytes = 0L, fileCount = 0, dirCount = 0)
        }
        if (isRoot) {
            return node.copy(children = emptyList(), sizeBytes = 0L, fileCount = 0, dirCount = 0)
        }
        return null
    }

    return clone(root, ancestorMatched = false, isRoot = true)
}

fun collectAllFiles(root: SpaceNode): List<SpaceNode> {
    val out = ArrayList<SpaceNode>()
    fun visit(node: SpaceNode) {
        if (!node.isDir) {
            if (!node.isLink) out.add(node)
            return
        }
        node.children.forEach { visit(it) }
    }
    visit(root)
    return out
}

fun topLargestFiles(
    root: SpaceNode,
    limit: Int = 100,
    query: String = "",
    minBytes: Long = 0L,
    minAgeDays: Int = 0,
    nowMs: Long = System.currentTimeMillis(),
): List<SpaceNode> {
    val q = query.trim()
    return collectAllFiles(root)
        .filter { f ->
            (q.isEmpty() || matchesNameQuery(f.file.name, q) || matchesNameQuery(f.file.absolutePath, q)) &&
                f.sizeBytes >= minBytes &&
                matchesAgeMs(f.lastModifiedMs, minAgeDays, nowMs)
        }
        .sortedWith(spaceNodeComparator)
        .take(limit.coerceAtLeast(1))
}

fun classifyFileCategory(file: File): FileCategory {
    val ext = file.extension.lowercase(Locale.US)
    return when (ext) {
        "mp4", "mkv", "mov", "avi", "webm", "3gp", "m4v", "wmv", "flv" -> FileCategory.VIDEOS
        "jpg", "jpeg", "png", "webp", "gif", "heic", "heif", "bmp", "dng", "raw", "svg" -> FileCategory.PHOTOS
        "mp3", "wav", "flac", "aac", "ogg", "m4a", "opus", "wma" -> FileCategory.AUDIO
        "apk", "apks", "xapk", "aab" -> FileCategory.APKS
        "zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso" -> FileCategory.ARCHIVES
        "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "md", "csv", "epub", "json", "xml" -> FileCategory.DOCUMENTS
        else -> FileCategory.OTHER
    }
}

fun categorizeSpaceTree(root: SpaceNode): List<CategorySummary> {
    val buckets = HashMap<FileCategory, MutableList<SpaceNode>>()
    for (fileNode in collectAllFiles(root)) {
        val cat = classifyFileCategory(fileNode.file)
        buckets.getOrPut(cat) { ArrayList() }.add(fileNode)
    }
    return buckets.entries.map { (cat, list) ->
        list.sortWith(spaceNodeComparator)
        CategorySummary(
            category = cat,
            sizeBytes = list.sumOf { it.sizeBytes },
            fileCount = list.size,
            files = list,
        )
    }.sortedByDescending { it.sizeBytes }
}

fun computeTreemapRects(
    nodes: List<SpaceNode>,
    width: Float,
    height: Float,
    maxItems: Int = 36,
): List<TreemapRect> {
    if (width <= 1f || height <= 1f) return emptyList()
    val items = nodes.filter { it.sizeBytes > 0L }
        .sortedByDescending { it.sizeBytes }
        .take(maxItems.coerceAtLeast(1))
    val total = items.sumOf { it.sizeBytes }.toDouble()
    if (total <= 0.0) return emptyList()

    val totalArea = width.toDouble() * height.toDouble()
    val scaled = items.mapIndexed { idx, n -> Triple(n, (n.sizeBytes / total) * totalArea, idx) }
    val rects = ArrayList<TreemapRect>(scaled.size)

    var rx = 0.0
    var ry = 0.0
    var rw = width.toDouble()
    var rh = height.toDouble()

    fun worstAspect(row: List<Triple<SpaceNode, Double, Int>>, side: Double): Double {
        if (row.isEmpty() || side <= 0.0) return Double.POSITIVE_INFINITY
        val s = row.sumOf { it.second }
        if (s <= 0.0) return Double.POSITIVE_INFINITY
        val maxA = row.maxOf { it.second }
        val minA = row.minOf { it.second }
        if (minA <= 0.0) return Double.POSITIVE_INFINITY
        val sideSq = side * side
        val sSq = s * s
        return maxOf((sideSq * maxA) / sSq, sSq / (sideSq * minA))
    }

    fun layoutRow(row: List<Triple<SpaceNode, Double, Int>>) {
        val rowArea = row.sumOf { it.second }
        if (rowArea <= 0.0 || rw <= 0.0 || rh <= 0.0) return
        if (rw >= rh) {
            val colW = minOf(rw, rowArea / rh)
            var cy = ry
            for ((node, area, cidx) in row) {
                val boxH = if (colW > 0.0) area / colW else 0.0
                rects.add(TreemapRect(node, rx.toFloat(), cy.toFloat(), colW.toFloat(), boxH.toFloat(), cidx))
                cy += boxH
            }
            rx += colW
            rw = (rw - colW).coerceAtLeast(0.0)
        } else {
            val rowH = minOf(rh, rowArea / rw)
            var cx = rx
            for ((node, area, cidx) in row) {
                val boxW = if (rowH > 0.0) area / rowH else 0.0
                rects.add(TreemapRect(node, cx.toFloat(), ry.toFloat(), boxW.toFloat(), rowH.toFloat(), cidx))
                cx += boxW
            }
            ry += rowH
            rh = (rh - rowH).coerceAtLeast(0.0)
        }
    }

    var currentRow = ArrayList<Triple<SpaceNode, Double, Int>>()
    for (entry in scaled) {
        val shortSide = minOf(rw, rh)
        if (currentRow.isEmpty()) {
            currentRow.add(entry)
            continue
        }
        val candidate = ArrayList(currentRow).apply { add(entry) }
        if (worstAspect(candidate, shortSide) <= worstAspect(currentRow, shortSide)) {
            currentRow = candidate
        } else {
            layoutRow(currentRow)
            currentRow = arrayListOf(entry)
        }
    }
    if (currentRow.isNotEmpty()) layoutRow(currentRow)
    return rects
}

fun allFolderPaths(root: SpaceNode): Set<String> {
    val result = LinkedHashSet<String>()
    fun visit(node: SpaceNode) {
        if (node.isDir && node.children.isNotEmpty()) {
            result.add(node.file.absolutePath)
            node.children.forEach { if (it.isDir) visit(it) }
        }
    }
    visit(root)
    return result
}

fun flattenSpaceTree(
    root: SpaceNode,
    expandedPaths: Set<String>,
): List<VisibleTreeRow> {
    val total = root.sizeBytes.coerceAtLeast(1L).toFloat()
    val rows = ArrayList<VisibleTreeRow>()

    fun appendChildren(parent: SpaceNode, depth: Int) {
        for (child in parent.children) {
            val expanded = child.isDir && child.file.absolutePath in expandedPaths
            rows.add(
                VisibleTreeRow(
                    node = child,
                    depth = depth,
                    isExpanded = expanded,
                    shareOfRoot = (child.sizeBytes / total).coerceIn(0f, 1f),
                )
            )
            if (expanded) {
                appendChildren(child, depth + 1)
            }
        }
    }

    appendChildren(root, 0)
    return rows
}

fun removeNodeByPath(root: SpaceNode, targetPath: String): SpaceNode? {
    if (root.file.absolutePath == targetPath) return null
    if (!root.isDir || root.children.isEmpty()) return root

    var changed = false
    val updatedChildren = ArrayList<SpaceNode>(root.children.size)
    for (child in root.children) {
        if (child.file.absolutePath == targetPath) {
            changed = true
            continue
        }
        val next = if (child.isDir) removeNodeByPath(child, targetPath) else child
        if (next !== child) changed = true
        if (next != null) updatedChildren.add(next)
    }
    if (!changed) return root

    updatedChildren.sortWith(spaceNodeComparator)
    return rebuildDirStats(root, updatedChildren)
}

fun replaceSubtreeByPath(root: SpaceNode, targetPath: String, replacement: SpaceNode): SpaceNode {
    if (root.file.absolutePath == targetPath) return replacement
    if (!root.isDir || root.children.isEmpty()) return root

    var changed = false
    val updatedChildren = ArrayList<SpaceNode>(root.children.size)
    for (child in root.children) {
        val next = if (child.file.absolutePath == targetPath) {
            changed = true
            replacement
        } else if (child.isDir) {
            val sub = replaceSubtreeByPath(child, targetPath, replacement)
            if (sub !== child) changed = true
            sub
        } else {
            child
        }
        updatedChildren.add(next)
    }
    if (!changed) return root

    updatedChildren.sortWith(spaceNodeComparator)
    return rebuildDirStats(root, updatedChildren)
}

private fun rebuildDirStats(dir: SpaceNode, children: List<SpaceNode>): SpaceNode {
    var totalSize = 0L
    var totalFiles = 0
    var totalDirs = 0
    for (child in children) {
        totalSize += child.sizeBytes
        totalFiles += child.fileCount
        if (child.isDir) totalDirs += 1 + child.dirCount
    }
    return dir.copy(
        sizeBytes = totalSize,
        fileCount = totalFiles,
        dirCount = totalDirs,
        children = children,
    )
}

fun deleteNodeSafely(target: File, volumeRoot: File): Boolean {
    if (target.absolutePath == volumeRoot.absolutePath) return false
    if (!target.exists() && !isSymbolicLinkSafe(target)) return true
    if (isSymbolicLinkSafe(target)) {
        return target.delete()
    }
    if (target.isDirectory) {
        val children = try {
            target.listFiles()
        } catch (_: Exception) {
            null
        } ?: emptyArray()
        var allOk = true
        for (child in children) {
            if (!deleteNodeSafely(child, volumeRoot)) {
                allOk = false
            }
        }
        return target.delete() && allOk
    }
    return target.delete()
}
