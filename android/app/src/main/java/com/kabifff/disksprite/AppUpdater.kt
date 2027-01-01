package com.kabifff.disksprite

import android.content.Context
import android.content.Intent
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

enum class UpdateMode(
    val prefValue: String,
    val label: String,
    val shortLabel: String,
) {
    MANUAL("manual", "Manual only (check on demand)", "Manual"),
    AUTO_CHECK("auto_check", "Opt-in: Check for updates automatically", "Auto Check"),
    AUTO_INSTALL("auto_install", "Opt-in: Check, download & install automatically", "Auto Install"),
    ;

    companion object {
        fun fromPref(raw: String?): UpdateMode =
            entries.firstOrNull { it.prefValue.equals(raw?.trim(), ignoreCase = true) }
                ?: MANUAL
    }
}

enum class UpdateInterval(
    val prefValue: String,
    val label: String,
    val shortLabel: String,
    val intervalMs: Long,
) {
    STARTUP_ONLY("startup_only", "Startup only (no timer)", "Startup", 0L),
    EVERY_6_HOURS("6h", "Every 6 hours", "6h", 6L * 3_600_000L),
    EVERY_12_HOURS("12h", "Every 12 hours", "12h", 12L * 3_600_000L),
    EVERY_24_HOURS("24h", "Every 24 hours", "24h", 24L * 3_600_000L),
    WEEKLY("weekly", "Once a week", "Weekly", 7L * 24L * 3_600_000L),
    ;

    companion object {
        fun fromPref(raw: String?): UpdateInterval =
            entries.firstOrNull { it.prefValue.equals(raw?.trim(), ignoreCase = true) }
                ?: EVERY_24_HOURS
    }
}

data class ReleaseUpdateInfo(
    val tagName: String,
    val releaseName: String,
    val versionLabel: String,
    val htmlUrl: String,
    val notes: String,
    val assetName: String,
    val downloadUrl: String,
    val sizeBytes: Long,
    val sha256: String,
    val updatedAtUtc: String,
)

data class UpdateCheckResult(
    val updateAvailable: Boolean,
    val skipped: Boolean,
    val release: ReleaseUpdateInfo?,
    val summary: String,
)

object UpdateEvaluator {
    const val RELEASES_API_URL = "https://api.github.com/repos/Kabifff/disksprite/releases/latest"
    const val RELEASES_PAGE_URL = "https://github.com/Kabifff/disksprite/releases/latest"

    private val semverRegex = Regex("""(\d+)\.(\d+)(?:\.(\d+))?""")
    private val shaHexRegex = Regex("""^[0-9a-f]{64}$""")

    fun shouldRunScheduledCheck(
        mode: UpdateMode,
        checkOnStartup: Boolean,
        interval: UpdateInterval,
        lastCheckEpochMs: Long,
        nowEpochMs: Long,
        isStartup: Boolean,
    ): Boolean {
        if (mode == UpdateMode.MANUAL) return false
        val period = interval.intervalMs
        if (isStartup) {
            if (checkOnStartup) return true
            return period > 0L && (lastCheckEpochMs <= 0L || (nowEpochMs - lastCheckEpochMs) >= period)
        }
        if (period <= 0L) return false
        return lastCheckEpochMs <= 0L || (nowEpochMs - lastCheckEpochMs) >= period
    }

    fun parseSemver(raw: String): Triple<Int, Int, Int>? {
        val m = semverRegex.find(raw) ?: return null
        return Triple(
            m.groupValues[1].toIntOrNull() ?: return null,
            m.groupValues[2].toIntOrNull() ?: return null,
            m.groupValues[3].toIntOrNull() ?: 0,
        )
    }

    fun compareSemver(a: Triple<Int, Int, Int>, b: Triple<Int, Int, Int>): Int {
        if (a.first != b.first) return a.first.compareTo(b.first)
        if (a.second != b.second) return a.second.compareTo(b.second)
        return a.third.compareTo(b.third)
    }

    fun parseReleaseDocument(jsonText: String): ReleaseUpdateInfo {
        val doc = JSONObject(jsonText)
        val assets = doc.optJSONArray("assets") ?: JSONArray()
        var matched: JSONObject? = null
        for (i in 0 until assets.length()) {
            val item = assets.optJSONObject(i) ?: continue
            val name = item.optString("name", "")
            if (name.equals("DiskSprite-Android.apk", ignoreCase = true)) {
                matched = item
                break
            }
        }
        if (matched == null) {
            for (i in 0 until assets.length()) {
                val item = assets.optJSONObject(i) ?: continue
                if (item.optString("name", "").lowercase().endsWith(".apk")) {
                    matched = item
                    break
                }
            }
        }
        val asset = matched ?: throw IOException("Latest GitHub release does not contain an Android APK.")
        val downloadUrl = asset.optString("browser_download_url", "")
        if (downloadUrl.isBlank()) throw IOException("Release APK is missing a download URL.")

        val tagName = doc.optString("tag_name", "latest")
        val releaseName = doc.optString("name", tagName).ifBlank { tagName }
        val sem = parseSemver(tagName) ?: parseSemver(releaseName)
        val versionLabel = if (sem != null) "v${sem.first}.${sem.second}.${sem.third}" else tagName

        val rawDigest = asset.optString("digest", "")
        val sha256 = if (rawDigest.startsWith("sha256:", ignoreCase = true)) {
            rawDigest.substringAfter(":").trim().lowercase().takeIf { shaHexRegex.matches(it) }.orEmpty()
        } else {
            ""
        }

        return ReleaseUpdateInfo(
            tagName = tagName,
            releaseName = releaseName,
            versionLabel = versionLabel,
            htmlUrl = doc.optString("html_url", RELEASES_PAGE_URL),
            notes = doc.optString("body", "").trim(),
            assetName = asset.optString("name", "DiskSprite-Android.apk"),
            downloadUrl = downloadUrl,
            sizeBytes = asset.optLong("size", 0L),
            sha256 = sha256,
            updatedAtUtc = asset.optString("updated_at", doc.optString("published_at", "")),
        )
    }

    fun evaluateUpdate(
        remote: ReleaseUpdateInfo,
        currentVersion: String,
        skippedId: String = "",
        lastInstalledSha: String = "",
    ): UpdateCheckResult {
        val remoteId = (remote.sha256.ifBlank { remote.tagName }).lowercase()
        val isSkipped = skippedId.isNotBlank() && remoteId == skippedId.lowercase()

        if (remote.sha256.isNotBlank() && lastInstalledSha.equals(remote.sha256, ignoreCase = true)) {
            return UpdateCheckResult(false, false, remote, "Up to date — installed ${remote.versionLabel}.")
        }

        val localSem = parseSemver(currentVersion)
        val remoteSem = parseSemver(remote.tagName) ?: parseSemver(remote.releaseName)
        if (localSem != null && remoteSem != null) {
            if (compareSemver(remoteSem, localSem) > 0) {
                return UpdateCheckResult(
                    updateAvailable = true,
                    skipped = isSkipped,
                    release = remote,
                    summary = "Update available: ${remote.versionLabel} (current: v$currentVersion).",
                )
            }
            return UpdateCheckResult(false, false, remote, "Up to date — DiskSprite v$currentVersion is current.")
        }
        return UpdateCheckResult(false, false, remote, "Up to date (v$currentVersion).")
    }
}

class DiskSpriteUpdateStore(context: Context) {
    private val prefs = context.getSharedPreferences("disksprite_updates_v1", Context.MODE_PRIVATE)

    fun loadMode(): UpdateMode = UpdateMode.fromPref(prefs.getString("update_mode", null))
    fun saveMode(mode: UpdateMode) {
        prefs.edit().putString("update_mode", mode.prefValue).apply()
    }

    fun loadCheckOnStartup(): Boolean = prefs.getBoolean("check_on_startup", true)
    fun saveCheckOnStartup(enabled: Boolean) {
        prefs.edit().putBoolean("check_on_startup", enabled).apply()
    }

    fun loadInterval(): UpdateInterval = UpdateInterval.fromPref(prefs.getString("check_interval", null))
    fun saveInterval(interval: UpdateInterval) {
        prefs.edit().putString("check_interval", interval.prefValue).apply()
    }

    fun loadLastCheckMs(): Long = prefs.getLong("last_check_ms", 0L)
    fun saveLastCheckMs(epochMs: Long) {
        prefs.edit().putLong("last_check_ms", epochMs).apply()
    }

    fun loadSkippedId(): String = prefs.getString("skipped_id", "") ?: ""
    fun saveSkippedId(id: String) {
        prefs.edit().putString("skipped_id", id.trim()).apply()
    }

    fun loadLastInstalledSha(): String = prefs.getString("last_installed_sha", "") ?: ""
    fun saveLastInstalledSha(sha: String) {
        prefs.edit().putString("last_installed_sha", sha.trim()).apply()
    }
}

class DiskSpriteUpdateManager(private val context: Context) {
    suspend fun checkForUpdates(
        currentVersion: String,
        skippedId: String,
        lastInstalledSha: String,
        apiUrl: String = UpdateEvaluator.RELEASES_API_URL,
    ): UpdateCheckResult = withContext(Dispatchers.IO) {
        val conn = (URL(apiUrl).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 15_000
            readTimeout = 20_000
            setRequestProperty("User-Agent", "DiskSprite-Android/$currentVersion")
            setRequestProperty("Accept", "application/vnd.github+json")
        }
        try {
            val code = conn.responseCode
            if (code !in 200..299) {
                throw IOException("GitHub release check failed (HTTP $code)")
            }
            val body = conn.inputStream.bufferedReader().use { it.readText() }
            val release = UpdateEvaluator.parseReleaseDocument(body)
            UpdateEvaluator.evaluateUpdate(
                remote = release,
                currentVersion = currentVersion,
                skippedId = skippedId,
                lastInstalledSha = lastInstalledSha,
            )
        } finally {
            conn.disconnect()
        }
    }

    suspend fun downloadAndVerifyApk(
        release: ReleaseUpdateInfo,
        onProgress: (Float) -> Unit,
    ): File = withContext(Dispatchers.IO) {
        val updatesDir = File(context.cacheDir, "updates").apply { mkdirs() }
        val partFile = File(updatesDir, "${release.assetName}.part")
        val finalFile = File(updatesDir, release.assetName)

        var currentUrl = release.downloadUrl
        var redirects = 0
        var conn: HttpURLConnection
        while (true) {
            conn = (URL(currentUrl).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 15_000
                readTimeout = 60_000
                instanceFollowRedirects = false
                setRequestProperty("User-Agent", "DiskSprite-Android-Updater")
            }
            val code = conn.responseCode
            if (code in listOf(301, 302, 303, 307, 308) && redirects < 6) {
                val loc = conn.getHeaderField("Location") ?: throw IOException("Redirect without Location header.")
                conn.disconnect()
                currentUrl = URL(URL(currentUrl), loc).toString()
                redirects++
                continue
            }
            if (code !in 200..299) {
                conn.disconnect()
                throw IOException("APK download failed (HTTP $code)")
            }
            break
        }

        val digest = MessageDigest.getInstance("SHA-256")
        try {
            val total = conn.contentLengthLong.takeIf { it > 0L } ?: release.sizeBytes
            var readTotal = 0L
            val buf = ByteArray(16_384)
            conn.inputStream.use { input ->
                FileOutputStream(partFile).use { output ->
                    while (true) {
                        val n = input.read(buf)
                        if (n < 0) break
                        output.write(buf, 0, n)
                        digest.update(buf, 0, n)
                        readTotal += n
                        if (total > 0L) {
                            onProgress((readTotal.toFloat() / total.toFloat()).coerceIn(0f, 0.99f))
                        }
                    }
                }
            }
        } catch (e: Exception) {
            partFile.delete()
            throw e
        } finally {
            conn.disconnect()
        }

        val actualSha = digest.digest().joinToString("") { "%02x".format(it) }
        if (release.sha256.isNotBlank() && !actualSha.equals(release.sha256, ignoreCase = true)) {
            partFile.delete()
            throw IOException("APK SHA-256 mismatch! Expected ${release.sha256.take(12)}…, got ${actualSha.take(12)}…")
        }

        if (finalFile.exists()) finalFile.delete()
        if (!partFile.renameTo(finalFile)) {
            partFile.copyTo(finalFile, overwrite = true)
            partFile.delete()
        }
        onProgress(1f)
        finalFile
    }

    fun buildInstallApkIntent(apkFile: File): Intent {
        val uri = FileProvider.getUriForFile(
            context,
            "${context.packageName}.updateprovider",
            apkFile,
        )
        return Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
    }
}
