# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for DiskSprite Windows updater, opt-in schedules, and SHA-256 verification."""

from __future__ import annotations

import hashlib
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from updater import (
    LocalBuildInfo,
    ReleaseUpdateInfo,
    UPDATE_INTERVAL_6H,
    UPDATE_INTERVAL_12H,
    UPDATE_INTERVAL_24H,
    UPDATE_INTERVAL_STARTUP_ONLY,
    UPDATE_INTERVAL_WEEKLY,
    UPDATE_MODE_AUTO_CHECK,
    UPDATE_MODE_AUTO_INSTALL,
    UPDATE_MODE_MANUAL,
    UpdateError,
    build_installer_update_script,
    build_portable_swap_script,
    download_update_asset,
    evaluate_update_availability,
    launch_windows_update_install,
    load_update_config,
    normalize_update_interval,
    normalize_update_mode,
    parse_release_document,
    parse_semver,
    parse_sha256sums,
    save_update_config,
    should_run_scheduled_check,
)


class DiskSpriteUpdaterTests(unittest.TestCase):
    def test_modes_intervals_and_schedule_logic(self) -> None:
        # Opt-in default is manual
        self.assertEqual(normalize_update_mode(None), UPDATE_MODE_MANUAL)
        self.assertEqual(normalize_update_mode("unknown"), UPDATE_MODE_MANUAL)
        self.assertEqual(normalize_update_mode("manual"), UPDATE_MODE_MANUAL)
        self.assertEqual(normalize_update_mode("auto_check"), UPDATE_MODE_AUTO_CHECK)
        self.assertEqual(normalize_update_mode("auto_install"), UPDATE_MODE_AUTO_INSTALL)

        self.assertEqual(normalize_update_interval("startup_only"), UPDATE_INTERVAL_STARTUP_ONLY)
        self.assertEqual(normalize_update_interval("6h"), UPDATE_INTERVAL_6H)
        self.assertEqual(normalize_update_interval("12h"), UPDATE_INTERVAL_12H)
        self.assertEqual(normalize_update_interval("24h"), UPDATE_INTERVAL_24H)
        self.assertEqual(normalize_update_interval("weekly"), UPDATE_INTERVAL_WEEKLY)
        self.assertEqual(normalize_update_interval("bad"), UPDATE_INTERVAL_24H)

        now = 1_800_000_000.0
        self.assertFalse(should_run_scheduled_check(UPDATE_MODE_MANUAL, True, UPDATE_INTERVAL_6H, 0.0, now, True))
        self.assertTrue(should_run_scheduled_check(UPDATE_MODE_AUTO_CHECK, True, UPDATE_INTERVAL_STARTUP_ONLY, now - 5, now, True))
        self.assertFalse(should_run_scheduled_check(UPDATE_MODE_AUTO_CHECK, True, UPDATE_INTERVAL_STARTUP_ONLY, 0.0, now, False))
        self.assertFalse(should_run_scheduled_check(UPDATE_MODE_AUTO_INSTALL, False, UPDATE_INTERVAL_6H, now - 3600, now, False))
        self.assertTrue(should_run_scheduled_check(UPDATE_MODE_AUTO_INSTALL, False, UPDATE_INTERVAL_6H, now - 6 * 3600, now, False))
        self.assertFalse(should_run_scheduled_check(UPDATE_MODE_AUTO_CHECK, False, UPDATE_INTERVAL_12H, now - 11 * 3600, now, False))
        self.assertTrue(should_run_scheduled_check(UPDATE_MODE_AUTO_CHECK, False, UPDATE_INTERVAL_12H, now - 12 * 3600, now, False))
        self.assertFalse(should_run_scheduled_check(UPDATE_MODE_AUTO_CHECK, False, UPDATE_INTERVAL_24H, now - 23 * 3600, now, False))
        self.assertTrue(should_run_scheduled_check(UPDATE_MODE_AUTO_CHECK, False, UPDATE_INTERVAL_24H, now - 24 * 3600, now, False))
        self.assertFalse(should_run_scheduled_check(UPDATE_MODE_AUTO_CHECK, False, UPDATE_INTERVAL_WEEKLY, now - 6 * 86400, now, False))
        self.assertTrue(should_run_scheduled_check(UPDATE_MODE_AUTO_CHECK, False, UPDATE_INTERVAL_WEEKLY, now - 7 * 86400, now, False))

    def test_config_persistence_and_release_evaluation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "update_config.json"
            default_cfg = load_update_config(cfg_path)
            self.assertEqual(default_cfg["update_mode"], UPDATE_MODE_MANUAL)
            self.assertTrue(default_cfg["update_check_on_startup"])
            self.assertEqual(default_cfg["update_check_interval"], UPDATE_INTERVAL_24H)

            default_cfg["update_mode"] = UPDATE_MODE_AUTO_INSTALL
            default_cfg["update_check_interval"] = UPDATE_INTERVAL_WEEKLY
            save_update_config(default_cfg, cfg_path)
            reloaded = load_update_config(cfg_path)
            self.assertEqual(reloaded["update_mode"], UPDATE_MODE_AUTO_INSTALL)
            self.assertEqual(reloaded["update_check_interval"], UPDATE_INTERVAL_WEEKLY)

        self.assertEqual(parse_semver("v1.3.1"), (1, 3, 1))
        good_sha = "a" * 64
        setup_sha = "b" * 64
        sums = parse_sha256sums(f"{good_sha}  DiskSprite.exe\n{setup_sha} *DiskSprite-Setup.exe\n")
        self.assertEqual(sums["DiskSprite.exe"], good_sha)
        self.assertEqual(sums["DiskSprite-Setup.exe"], setup_sha)

        doc = {
            "tag_name": "v1.4.0",
            "name": "DiskSprite v1.4.0",
            "html_url": "https://github.com/Kabifff/disksprite/releases/tag/v1.4.0",
            "body": "Adds in-app updater.",
            "published_at": "2027-01-01T12:00:00Z",
            "assets": [
                {
                    "name": "DiskSprite.exe",
                    "browser_download_url": "https://example.com/DiskSprite.exe",
                    "size": 12000000,
                    "digest": f"sha256:{good_sha}",
                    "updated_at": "2027-01-01T12:00:00Z",
                },
                {
                    "name": "DiskSprite-Setup.exe",
                    "browser_download_url": "https://example.com/DiskSprite-Setup.exe",
                    "size": 14000000,
                    "digest": f"sha256:{setup_sha}",
                    "updated_at": "2027-01-01T12:00:00Z",
                },
            ],
        }
        portable_rel = parse_release_document(doc, is_installed=False)
        setup_rel = parse_release_document(doc, is_installed=True)
        self.assertEqual(portable_rel.asset_name, "DiskSprite.exe")
        self.assertEqual(setup_rel.asset_name, "DiskSprite-Setup.exe")

        local_old = LocalBuildInfo("1.3.0", False, True, Path("/tmp/DiskSprite.exe"), "c" * 64)
        res = evaluate_update_availability(local_old, portable_rel)
        self.assertTrue(res.update_available)
        self.assertFalse(res.skipped)

        res_skipped = evaluate_update_availability(local_old, portable_rel, config={"skipped_update_id": good_sha})
        self.assertTrue(res_skipped.update_available)
        self.assertTrue(res_skipped.skipped)

        res_same_sha = evaluate_update_availability(
            LocalBuildInfo("1.3.0", False, True, Path("/tmp/DiskSprite.exe"), good_sha),
            portable_rel,
        )
        self.assertFalse(res_same_sha.update_available)

        res_same_ver = evaluate_update_availability(
            LocalBuildInfo("1.4.0", True, True, Path("/tmp/DiskSprite.exe"), ""),
            setup_rel,
        )
        self.assertFalse(res_same_ver.update_available)

    def test_download_sha256_verification_and_scripts(self) -> None:
        payload = b"MZ_FAKE_DISKSPRITE_BINARY" * 128
        payload_sha = hashlib.sha256(payload).hexdigest()

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                pass

        server = HTTPServer(("127.0.0.1", 0), _Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                upd_dir = Path(tmp) / "updates"
                ok_rel = ReleaseUpdateInfo(
                    tag_name="v1.4.0",
                    release_name="DiskSprite v1.4.0",
                    version_label="v1.4.0",
                    html_url="https://example.com",
                    notes="",
                    asset_name="DiskSprite.exe",
                    download_url=f"http://127.0.0.1:{port}/DiskSprite.exe",
                    size_bytes=len(payload),
                    sha256=payload_sha,
                    updated_at="2027-01-01T12:00:00Z",
                )
                downloaded = download_update_asset(ok_rel, upd_dir)
                self.assertEqual(downloaded.read_bytes(), payload)

                bad_rel = ReleaseUpdateInfo(
                    tag_name="v1.4.0",
                    release_name="DiskSprite v1.4.0",
                    version_label="v1.4.0",
                    html_url="https://example.com",
                    notes="",
                    asset_name="DiskSprite-Bad.exe",
                    download_url=f"http://127.0.0.1:{port}/DiskSprite-Bad.exe",
                    size_bytes=len(payload),
                    sha256="0" * 64,
                    updated_at="2027-01-01T12:00:00Z",
                )
                with self.assertRaises(UpdateError):
                    download_update_asset(bad_rel, upd_dir)
                self.assertFalse((upd_dir / "DiskSprite-Bad.exe.part").exists())

                p_cmd = build_portable_swap_script(7777, downloaded, Path(tmp) / "DiskSprite.exe")
                self.assertIn("set PID=7777", p_cmd)
                self.assertIn("move /y", p_cmd)

                s_cmd = build_installer_update_script(7777, downloaded, Path(tmp) / "DiskSprite.exe", silent=True)
                self.assertIn("/VERYSILENT /SP- /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS", s_cmd)

                non_frozen = LocalBuildInfo("1.3.0", False, False, None, "")
                self.assertEqual(launch_windows_update_install(downloaded, non_frozen, upd_dir), "downloaded_only")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
