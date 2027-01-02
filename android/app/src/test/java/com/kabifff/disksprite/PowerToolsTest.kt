package com.kabifff.disksprite

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

class PowerToolsTest {

    @get:Rule
    val tempFolder = TemporaryFolder()

    @Test
    fun filtersTopFilesCategoriesAndTreemap() {
        val root = tempFolder.newFolder("storage")
        val media = File(root, "Media").apply { mkdirs() }
        val docs = File(root, "Docs").apply { mkdirs() }
        File(media, "movie.mp4").writeBytes(ByteArray(6000))
        File(media, "photo.jpg").writeBytes(ByteArray(2000))
        File(docs, "manual.pdf").writeBytes(ByteArray(1000))

        val scanned = scanSpaceTree(root).root

        val mp4Only = filterSpaceTree(scanned, query = "*.mp4", minBytes = 1000L)
        assertEquals(6000L, mp4Only?.sizeBytes)
        assertEquals(1, mp4Only?.fileCount)

        val top = topLargestFiles(scanned, limit = 2)
        assertEquals(listOf("movie.mp4", "photo.jpg"), top.map { it.file.name })

        val cats = categorizeSpaceTree(scanned)
        assertEquals(FileCategory.VIDEOS, cats[0].category)
        assertEquals(6000L, cats[0].sizeBytes)
        assertEquals(FileCategory.PHOTOS, cats[1].category)
        assertEquals(FileCategory.DOCUMENTS, cats[2].category)

        val rects = computeTreemapRects(scanned.children, 400f, 200f)
        assertEquals(2, rects.size)
        val totalArea = rects.sumOf { (it.w * it.h).toDouble() }
        assertEquals(80000.0, totalArea, 2.0)
    }

    @Test
    fun duplicateFinderAndRecursiveJunkScanner() {
        val root = tempFolder.newFolder("vol")
        val sub = File(root, "sub").apply { mkdirs() }
        val emptyDir = File(root, "empty_junk_dir").apply { mkdirs() }
        val dupA = File(root, "copyA.bin").apply { writeBytes("DUPLICATE_BYTES".repeat(50).toByteArray()) }
        val dupB = File(sub, "copyB.bin").apply { writeBytes("DUPLICATE_BYTES".repeat(50).toByteArray()) }
        dupA.setLastModified(1_000_000L)
        dupB.setLastModified(2_000_000L)

        val apk = File(sub, "installer.apk").apply { writeBytes(ByteArray(512)) }
        val log = File(sub, "debug.log").apply { writeBytes(ByteArray(128)) }

        val groups = findDuplicateGroups(root)
        assertEquals(1, groups.size)
        assertEquals(2, groups[0].files.size)
        assertEquals(setOf(dupA.absolutePath), selectDuplicatesByStrategy(groups, keepNewest = true))
        assertEquals(setOf(dupB.absolutePath), selectDuplicatesByStrategy(groups, keepNewest = false))

        val junk = scanJunkRecursive(root)
        val junkPaths = junk.map { it.file.absolutePath }.toSet()
        assertTrue(apk.absolutePath in junkPaths)
        assertTrue(log.absolutePath in junkPaths)
        assertTrue(emptyDir.absolutePath in junkPaths)
    }
}
