package com.kabifff.disksprite

import java.io.File
import java.nio.file.Files

data class SpaceNode(
    val file: File,
    val isDir: Boolean,
    val isLink: Boolean = false,
    val sizeBytes: Long = 0L,
    val fileCount: Int = 0,
    val dirCount: Int = 0,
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
    a.file.name.lowercase().compareTo(b.file.name.lowercase())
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
                childNodes.add(
                    SpaceNode(
                        file = child,
                        isDir = false,
                        sizeBytes = len,
                        fileCount = 1,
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
        return SpaceNode(
            file = dir,
            isDir = true,
            sizeBytes = totalSize,
            fileCount = totalFiles,
            dirCount = totalDirs,
            children = childNodes,
        )
    }

    val rootNode = if (root.isDirectory && !isSymbolicLinkSafe(root)) {
        walk(root)
    } else {
        val link = isSymbolicLinkSafe(root)
        val len = if (link) 0L else try { root.length().coerceAtLeast(0L) } catch (_: Exception) { 0L }
        SpaceNode(
            file = root,
            isDir = false,
            isLink = link,
            sizeBytes = len,
            fileCount = if (link) 0 else 1,
        )
    }
    emit(force = true)
    return TreeScanResult(root = rootNode, cancelled = cancelled)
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
