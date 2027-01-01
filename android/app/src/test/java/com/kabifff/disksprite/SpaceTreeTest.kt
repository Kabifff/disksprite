package com.kabifff.disksprite

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.nio.file.Files

class SpaceTreeTest {

    @get:Rule
    val tempFolder = TemporaryFolder()

    private fun populateSample(root: File) {
        val deep = File(root, "alpha/deep").apply { mkdirs() }
        val beta = File(root, "beta").apply { mkdirs() }
        File(deep, "huge.bin").writeBytes(ByteArray(5000))
        File(File(root, "alpha"), "small.txt").writeBytes(ByteArray(200))
        File(beta, "medium.bin").writeBytes(ByteArray(1500))
        File(root, "root_file.dat").writeBytes(ByteArray(800))
    }

    @Test
    fun scanExpandFlattenAndRemoveUpdatesAncestors() {
        val rootDir = tempFolder.newFolder("drive")
        populateSample(rootDir)

        val scan = scanSpaceTree(rootDir)
        assertFalse(scan.cancelled)
        assertEquals(7500L, scan.root.sizeBytes)
        assertEquals(4, scan.root.fileCount)
        assertEquals(3, scan.root.dirCount)
        assertEquals(listOf("alpha", "beta", "root_file.dat"), scan.root.children.map { it.file.name })

        // Collapsed shows only top-level entries.
        val collapsed = flattenSpaceTree(scan.root, emptySet())
        assertEquals(listOf("alpha", "beta", "root_file.dat"), collapsed.map { it.node.file.name })

        // Expand all exposes every nested folder and file.
        val allExpanded = allFolderPaths(scan.root)
        val expandedRows = flattenSpaceTree(scan.root, allExpanded)
        assertEquals(
            listOf("alpha", "deep", "huge.bin", "small.txt", "beta", "medium.bin", "root_file.dat"),
            expandedRows.map { it.node.file.name }
        )
        assertEquals(listOf(0, 1, 2, 1, 0, 1, 0), expandedRows.map { it.depth })

        // Removing huge.bin recalculates alpha & root sizes and re-sorts top level.
        val hugePath = File(rootDir, "alpha/deep/huge.bin").absolutePath
        val updated = removeNodeByPath(scan.root, hugePath)
        assertNotNull(updated)
        assertEquals(2500L, updated!!.sizeBytes)
        assertEquals(3, updated.fileCount)
        assertEquals(listOf("beta", "root_file.dat", "alpha"), updated.children.map { it.file.name })
    }

    @Test
    fun deleteNodeSafelyProtectsVolumeRootAndSymlinkTargets() {
        val volumeRoot = tempFolder.newFolder("volume")
        val externalDir = tempFolder.newFolder("external")
        val externalFile = File(externalDir, "keep.txt").apply { writeText("do not touch") }
        val innerDir = File(volumeRoot, "trash").apply { mkdirs() }
        val innerFile = File(innerDir, "old.tmp").apply { writeBytes(ByteArray(100)) }
        val symLink = File(volumeRoot, "ext_link")
        Files.createSymbolicLink(symLink.toPath(), externalDir.toPath())

        // Scanning must not count external symlink target bytes.
        val scanned = scanSpaceTree(volumeRoot).root
        assertEquals(100L, scanned.sizeBytes)

        // Volume root itself cannot be deleted.
        assertFalse(deleteNodeSafely(volumeRoot, volumeRoot))
        assertTrue(volumeRoot.exists())

        // Deleting symlink removes only link, not external target.
        assertTrue(deleteNodeSafely(symLink, volumeRoot))
        assertFalse(Files.isSymbolicLink(symLink.toPath()))
        assertTrue(externalFile.exists())

        // Deleting regular folder removes it and its contents.
        assertTrue(deleteNodeSafely(innerDir, volumeRoot))
        assertFalse(innerDir.exists())
        assertFalse(innerFile.exists())
    }
}
