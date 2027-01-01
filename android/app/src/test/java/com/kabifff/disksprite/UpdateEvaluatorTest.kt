package com.kabifff.disksprite

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class UpdateEvaluatorTest {
    @Test
    fun updateModeDefaultsToOptInManual() {
        assertEquals(UpdateMode.MANUAL, UpdateMode.fromPref(null))
        assertEquals(UpdateMode.MANUAL, UpdateMode.fromPref("bogus"))
        assertEquals(UpdateMode.MANUAL, UpdateMode.fromPref("manual"))
        assertEquals(UpdateMode.AUTO_CHECK, UpdateMode.fromPref("auto_check"))
        assertEquals(UpdateMode.AUTO_INSTALL, UpdateMode.fromPref("auto_install"))
    }

    @Test
    fun scheduleEvaluationCoversStartupAndSixTwelveTwentyFourHourAndWeeklyIntervals() {
        assertEquals(UpdateInterval.STARTUP_ONLY, UpdateInterval.fromPref("startup_only"))
        assertEquals(UpdateInterval.EVERY_6_HOURS, UpdateInterval.fromPref("6h"))
        assertEquals(UpdateInterval.EVERY_12_HOURS, UpdateInterval.fromPref("12h"))
        assertEquals(UpdateInterval.EVERY_24_HOURS, UpdateInterval.fromPref("24h"))
        assertEquals(UpdateInterval.WEEKLY, UpdateInterval.fromPref("weekly"))
        assertEquals(UpdateInterval.EVERY_24_HOURS, UpdateInterval.fromPref(null))

        val now = 1_800_000_000_000L
        assertFalse(UpdateEvaluator.shouldRunScheduledCheck(UpdateMode.MANUAL, true, UpdateInterval.EVERY_6_HOURS, 0L, now, true))
        assertTrue(UpdateEvaluator.shouldRunScheduledCheck(UpdateMode.AUTO_CHECK, true, UpdateInterval.STARTUP_ONLY, now - 1_000L, now, true))
        assertFalse(UpdateEvaluator.shouldRunScheduledCheck(UpdateMode.AUTO_CHECK, true, UpdateInterval.STARTUP_ONLY, 0L, now, false))
        assertFalse(UpdateEvaluator.shouldRunScheduledCheck(UpdateMode.AUTO_INSTALL, false, UpdateInterval.EVERY_6_HOURS, now - 3_600_000L, now, false))
        assertTrue(UpdateEvaluator.shouldRunScheduledCheck(UpdateMode.AUTO_INSTALL, false, UpdateInterval.EVERY_6_HOURS, now - 6L * 3_600_000L, now, false))
        assertFalse(UpdateEvaluator.shouldRunScheduledCheck(UpdateMode.AUTO_CHECK, false, UpdateInterval.EVERY_12_HOURS, now - 11L * 3_600_000L, now, false))
        assertTrue(UpdateEvaluator.shouldRunScheduledCheck(UpdateMode.AUTO_CHECK, false, UpdateInterval.EVERY_12_HOURS, now - 12L * 3_600_000L, now, false))
        assertFalse(UpdateEvaluator.shouldRunScheduledCheck(UpdateMode.AUTO_CHECK, false, UpdateInterval.EVERY_24_HOURS, now - 23L * 3_600_000L, now, false))
        assertTrue(UpdateEvaluator.shouldRunScheduledCheck(UpdateMode.AUTO_CHECK, false, UpdateInterval.EVERY_24_HOURS, now - 24L * 3_600_000L, now, false))
        assertFalse(UpdateEvaluator.shouldRunScheduledCheck(UpdateMode.AUTO_CHECK, false, UpdateInterval.WEEKLY, now - 6L * 86_400_000L, now, false))
        assertTrue(UpdateEvaluator.shouldRunScheduledCheck(UpdateMode.AUTO_CHECK, false, UpdateInterval.WEEKLY, now - 7L * 86_400_000L, now, false))
    }

    @Test
    fun evaluateUpdateComparesSemverSkipAndInstalledSha() {
        val sha = "d".repeat(64)
        val remote = ReleaseUpdateInfo(
            tagName = "v1.4.0",
            releaseName = "DiskSprite v1.4.0",
            versionLabel = "v1.4.0",
            htmlUrl = "https://github.com/Kabifff/disksprite/releases/tag/v1.4.0",
            notes = "Updater",
            assetName = "DiskSprite-Android.apk",
            downloadUrl = "https://example.com/DiskSprite-Android.apk",
            sizeBytes = 1_500_000L,
            sha256 = sha,
            updatedAtUtc = "2027-01-01T12:00:00Z",
        )

        val available = UpdateEvaluator.evaluateUpdate(remote, currentVersion = "1.3.0")
        assertTrue(available.updateAvailable)
        assertFalse(available.skipped)

        val skipped = UpdateEvaluator.evaluateUpdate(remote, currentVersion = "1.3.0", skippedId = sha)
        assertTrue(skipped.updateAvailable)
        assertTrue(skipped.skipped)

        val installed = UpdateEvaluator.evaluateUpdate(remote, currentVersion = "1.3.0", lastInstalledSha = sha)
        assertFalse(installed.updateAvailable)

        val current = UpdateEvaluator.evaluateUpdate(remote, currentVersion = "1.4.0")
        assertFalse(current.updateAvailable)
    }
}
