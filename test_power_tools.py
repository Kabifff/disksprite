import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import power_tools as pt
import space_tree as st


class PowerToolsAndSpaceFeaturesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_filter_tree_and_top_largest_files(self):
        (self.root / "movies").mkdir()
        (self.root / "docs").mkdir()
        old_vid = self.root / "movies" / "old_clip.mp4"
        new_vid = self.root / "movies" / "new_clip.mp4"
        doc = self.root / "docs" / "notes.txt"
        old_vid.write_bytes(b"v" * 5000)
        new_vid.write_bytes(b"n" * 3000)
        doc.write_bytes(b"d" * 400)

        now = time.time()
        old_ts = now - 200 * 86400
        os.utime(old_vid, (old_ts, old_ts))

        scanned = st.scan_tree(self.root).root

        # Glob + age filter
        filtered = st.filter_tree(scanned, query="*.mp4", min_bytes=1000, min_age_days=180, now_ts=now)
        self.assertIsNotNone(filtered)
        self.assertEqual(filtered.file_count, 1)
        self.assertEqual(filtered.size_bytes, 5000)

        # Top largest files
        top = st.top_largest_files(scanned, limit=2)
        self.assertEqual([f.name for f in top], ["old_clip.mp4", "new_clip.mp4"])

    def test_treemap_rects_cover_bounds(self):
        (self.root / "a.bin").write_bytes(b"a" * 6000)
        (self.root / "b.bin").write_bytes(b"b" * 3000)
        (self.root / "c.bin").write_bytes(b"c" * 1000)
        scanned = st.scan_tree(self.root).root
        rects = st.compute_treemap_rects(scanned.children, 0, 0, 400, 200)
        self.assertEqual(len(rects), 3)
        total_area = sum(r.w * r.h for r in rects)
        self.assertAlmostEqual(total_area, 400 * 200, delta=1.0)
        for r in rects:
            self.assertGreaterEqual(r.x, 0)
            self.assertGreaterEqual(r.y, 0)
            self.assertLessEqual(r.x + r.w, 400.1)
            self.assertLessEqual(r.y + r.h, 200.1)

    def test_snapshot_save_load_and_growth_diff(self):
        (self.root / "logs").mkdir()
        (self.root / "logs" / "a.log").write_bytes(b"x" * 1000)
        first = st.scan_tree(self.root).root
        snap_path = self.root / "snap.json"
        st.save_snapshot(first, snap_path)

        # Grow logs and add a new folder
        (self.root / "logs" / "b.log").write_bytes(b"y" * 4000)
        (self.root / "cache").mkdir()
        (self.root / "cache" / "blob.bin").write_bytes(b"c" * 2000)
        second = st.scan_tree(self.root).root

        loaded = st.load_snapshot(snap_path)
        diffs = st.diff_snapshots(loaded, second)
        by_name = {Path(d.path).name: d.delta_bytes for d in diffs}
        self.assertEqual(by_name["logs"], 4000)
        self.assertEqual(by_name["cache"], 2000)

    def test_recycle_bin_dispatch_and_low_space_alerts(self):
        f = self.root / "junk.bin"
        f.write_bytes(b"1234")
        recycled_calls = []

        def fake_recycle(p: Path):
            recycled_calls.append(p)
            p.unlink()

        with patch.object(st.sys, "platform", "win32"), patch.object(st, "_recycle_path", side_effect=fake_recycle):
            rep = st.delete_paths([f], dry_run=False, use_recycle_bin=True)
        self.assertTrue(rep.recycled)
        self.assertEqual(recycled_calls, [f])
        self.assertFalse(f.exists())

        alerts = st.find_low_space_drives(
            [
                ("C:\\", Path("C:\\"), 50, 1000),  # 5% -> alert
                ("D:\\", Path("D:\\"), 500, 1000),  # 50% -> ok
            ],
            threshold_pct=10.0,
        )
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0][0], Path("C:\\"))

    def test_settings_persistence(self):
        cfg = self.root / "settings.json"
        pt.save_app_settings({"theme": "PIP-GREEN (FO3/4)", "use_recycle_bin": False, "audio_on": False}, cfg)
        loaded = pt.load_app_settings(cfg)
        self.assertEqual(loaded["theme"], "PIP-GREEN (FO3/4)")
        self.assertFalse(loaded["use_recycle_bin"])
        self.assertFalse(loaded["audio_on"])
        self.assertTrue(loaded["scanlines_on"])  # default preserved

    def test_clean_presets_scan_sizes(self):
        fake_cache = self.root / "fake_browser_cache"
        (fake_cache / "sub").mkdir(parents=True)
        (fake_cache / "sub" / "f1.bin").write_bytes(b"a" * 1200)
        (fake_cache / "f2.bin").write_bytes(b"b" * 800)

        results = pt.scan_clean_presets(["browser", "recycle"], dirs_provider=lambda k: [fake_cache] if k == "browser" else [])
        self.assertEqual(results["browser"].total_bytes, 2000)
        self.assertEqual(len(results["browser"].items), 2)
        self.assertIn("recycle", results)

    def test_grouped_duplicates_and_smart_strategies(self):
        (self.root / "short").mkdir()
        (self.root / "very" / "deep" / "nested").mkdir(parents=True)
        f1 = self.root / "short" / "a.bin"
        f2 = self.root / "very" / "deep" / "nested" / "copy.bin"
        f3 = self.root / "unique.bin"
        f1.write_bytes(b"SAME_DATA" * 100)
        f2.write_bytes(b"SAME_DATA" * 100)
        f3.write_bytes(b"DIFFERENT")

        now = time.time()
        os.utime(f1, (now - 1000, now - 1000))  # older, shorter path
        os.utime(f2, (now, now))  # newer, longer path

        groups = pt.find_duplicate_groups(self.root)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0].files), 2)

        self.assertEqual(pt.select_duplicates_by_strategy(groups, "keep_newest"), {f1})
        self.assertEqual(pt.select_duplicates_by_strategy(groups, "keep_oldest"), {f2})
        self.assertEqual(pt.select_duplicates_by_strategy(groups, "keep_shortest_path"), {f2})

    def test_warp_rollback_inspection_and_journal_archive(self):
        target = self.root / "target"
        backup = self.root / "backup"
        target.mkdir()
        backup.mkdir()
        (backup / "data.bin").write_bytes(b"x" * 777)

        statuses = pt.inspect_warp_records([{"source": str(self.root / "src"), "target": str(target), "backup": str(backup)}])
        self.assertEqual(len(statuses), 1)
        self.assertTrue(statuses[0].target_exists)
        self.assertTrue(statuses[0].backup_exists)
        self.assertEqual(statuses[0].backup_bytes, 777)

        journal = self.root / "warped_folders.pending.json"
        journal.write_text(json.dumps({"source": "C:\\A", "target": "D:\\A", "backup": "C:\\A.bak"}), encoding="utf-8")
        self.assertIsNotNone(pt.load_pending_journal(journal))
        archived = pt.archive_pending_journal(journal)
        self.assertFalse(journal.exists())
        self.assertTrue(archived.exists())


if __name__ == "__main__":
    unittest.main()
