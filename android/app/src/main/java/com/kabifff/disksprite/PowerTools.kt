package com.kabifff.disksprite

import java.io.File
import java.io.FileInputStream
import java.security.MessageDigest
import java.util.Locale

data class DuplicateFileEntry(
    val file: File,
    val sizeBytes: Long,
    val lastModifiedMs: Long,
)

data class DuplicateGroup(
    val sizeBytes: Long,
    val sha256: String,
    val files: List<DuplicateFileEntry>,
) {
    val reclaimableBytes: Long
        get() = sizeBytes * (files.size - 1).coerceAtLeast(0)
}

data class JunkItem(
    val file: File,
    val sizeBytes: Long,
    val reason: String,
    val isDir: Boolean,
)

fun sha256File(file: File): String {
    val md = MessageDigest.getInstance("SHA-256")
    val buf = ByteArray(64 * 1024)
    FileInputStream(file).use { input ->
        while (true) {
            val read = input.read(buf)
            if (read <= 0) break
            md.update(buf, 0, read)
        }
    }
    return md.digest().joinToString("") { "%02x".format(it) }
}

fun findDuplicateGroups(
    root: File,
    isCancelled: () -> Boolean = { false },
    onProgress: (String) -> Unit = {},
): List<DuplicateGroup> {
    val bySize = HashMap<Long, MutableList<DuplicateFileEntry>>()
    val stack = ArrayDeque<File>()
    stack.add(root)
    var scanned = 0
    var lastEmit = 0L

    fun emit(msg: String, force: Boolean = false) {
        val now = System.currentTimeMillis()
        if (force || now - lastEmit >= 140L) {
            lastEmit = now
            onProgress(msg)
        }
    }

    emit("Pass 1/2: Grouping files by size...", force = true)
    while (stack.isNotEmpty()) {
        if (isCancelled()) return emptyList()
        val cur = stack.removeLast()
        val children = try { cur.listFiles() } catch (_: Exception) { null } ?: continue
        for (child in children) {
            if (isCancelled()) return emptyList()
            if (isSymbolicLinkSafe(child)) continue
            val isDir = try { child.isDirectory } catch (_: Exception) { false }
            if (isDir) {
                stack.add(child)
            } else {
                val len = try { child.length() } catch (_: Exception) { 0L }
                if (len > 0L) {
                    val mtime = try { child.lastModified() } catch (_: Exception) { 0L }
                    bySize.getOrPut(len) { ArrayList() }.add(DuplicateFileEntry(child, len, mtime))
                }
                scanned++
                emit("Pass 1/2: Scanned $scanned files...")
            }
        }
    }

    val candidates = bySize.entries.filter { it.value.size >= 2 }
    val totalHash = candidates.sumOf { it.value.size }
    emit("Pass 2/2: Hashing $totalHash candidate files (SHA-256)...", force = true)

    val byHash = HashMap<Pair<Long, String>, MutableList<DuplicateFileEntry>>()
    var hashed = 0
    for ((sz, entries) in candidates) {
        for (entry in entries) {
            if (isCancelled()) return emptyList()
            try {
                val digest = sha256File(entry.file)
                byHash.getOrPut(sz to digest) { ArrayList() }.add(entry)
            } catch (_: Exception) {
                // Ignore unreadable files
            }
            hashed++
            emit("Pass 2/2: Hashed $hashed / $totalHash files...")
        }
    }

    return byHash.entries
        .filter { it.value.size > 1 }
        .map { (key, list) ->
            list.sortWith(compareByDescending<DuplicateFileEntry> { it.lastModifiedMs }.thenBy { it.file.absolutePath })
            DuplicateGroup(sizeBytes = key.first, sha256 = key.second, files = list)
        }
        .sortedWith(compareByDescending<DuplicateGroup> { it.reclaimableBytes }.thenByDescending { it.sizeBytes })
}

fun selectDuplicatesByStrategy(
    groups: List<DuplicateGroup>,
    keepNewest: Boolean,
): Set<String> {
    val toDelete = LinkedHashSet<String>()
    for (grp in groups) {
        if (grp.files.size < 2) continue
        val keeper = if (keepNewest) {
            grp.files.maxWithOrNull(compareBy<DuplicateFileEntry> { it.lastModifiedMs }.thenByDescending { -it.file.absolutePath.length })
        } else {
            grp.files.minWithOrNull(compareBy<DuplicateFileEntry> { it.lastModifiedMs }.thenBy { it.file.absolutePath.length })
        } ?: grp.files.first()
        for (f in grp.files) {
            if (f.file.absolutePath != keeper.file.absolutePath) {
                toDelete.add(f.file.absolutePath)
            }
        }
    }
    return toDelete
}

private val junkExtensions = setOf("tmp", "log", "bak")
private val protectedAndroidDirs = setOf("android", "dcim", "pictures", "music", "movies", "documents", "download")

fun scanJunkRecursive(
    root: File,
    isCancelled: () -> Boolean = { false },
    onProgress: (String) -> Unit = {},
): List<JunkItem> {
    val hits = ArrayList<JunkItem>()
    var visitedDirs = 0
    var lastEmit = 0L

    fun emit(msg: String, force: Boolean = false) {
        val now = System.currentTimeMillis()
        if (force || now - lastEmit >= 140L) {
            lastEmit = now
            onProgress(msg)
        }
    }

    fun walk(dir: File, isRoot: Boolean): Boolean {
        if (isCancelled()) return false
        visitedDirs++
        emit("Scanning junk... $visitedDirs folders (${hits.size} items found)")

        val children = try { dir.listFiles() } catch (_: Exception) { null } ?: return false
        if (children.isEmpty()) {
            val lowerName = dir.name.lowercase(Locale.US)
            if (!isRoot && lowerName !in protectedAndroidDirs && !dir.name.startsWith(".")) {
                hits.add(JunkItem(dir, 0L, "Empty folder", isDir = true))
                return true
            }
            return false
        }

        var remaining = 0
        for (child in children) {
            if (isCancelled()) return false
            if (isSymbolicLinkSafe(child)) {
                remaining++
                continue
            }
            val isSub = try { child.isDirectory } catch (_: Exception) { false }
            if (isSub) {
                // Avoid traversing into Android/data or Android/obb protected app sandboxes
                if (dir.name.equals("Android", ignoreCase = true) &&
                    (child.name.equals("data", ignoreCase = true) || child.name.equals("obb", ignoreCase = true))
                ) {
                    remaining++
                    continue
                }
                val emptySub = walk(child, isRoot = false)
                if (!emptySub) remaining++
            } else {
                val ext = child.extension.lowercase(Locale.US)
                val len = try { child.length().coerceAtLeast(0L) } catch (_: Exception) { 0L }
                when {
                    ext == "apk" -> hits.add(JunkItem(child, len, "APK installer", isDir = false))
                    ext in junkExtensions -> hits.add(JunkItem(child, len, "Temp / Log (.$ext)", isDir = false))
                    else -> remaining++
                }
            }
        }
        return remaining == 0 && !isRoot
    }

    walk(root, isRoot = true)
    emit("Junk scan complete: ${hits.size} items found", force = true)
    hits.sortWith(compareByDescending<JunkItem> { it.sizeBytes }.thenBy { it.file.name.lowercase(Locale.US) })
    return hits
}
