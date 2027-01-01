import os
from pathlib import Path
import tempfile
import threading
import unittest

import space_tree as st


class SpaceTreeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _populate_sample(self):
        (self.root / "alpha" / "deep").mkdir(parents=True)
        (self.root / "beta").mkdir()
        (self.root / "alpha" / "deep" / "huge.bin").write_bytes(b"x" * 5000)
        (self.root / "alpha" / "small.txt").write_bytes(b"a" * 200)
        (self.root / "beta" / "medium.bin").write_bytes(b"b" * 1500)
        (self.root / "root_file.dat").write_bytes(b"r" * 800)

    def test_scan_tree_sizes_counts_and_sorting(self):
        self._populate_sample()
        res = st.scan_tree(self.root)
        self.assertFalse(res.cancelled)
        root = res.root
        self.assertEqual(root.size_bytes, 5000 + 200 + 1500 + 800)
        self.assertEqual(root.file_count, 4)
        self.assertEqual(root.dir_count, 3)  # alpha, deep, beta

        # Top-level sorted descending by size: alpha (5200), beta (1500), root_file.dat (800)
        self.assertEqual([c.name for c in root.children], ["alpha", "beta", "root_file.dat"])
        alpha = root.children[0]
        self.assertEqual([c.name for c in alpha.children], ["deep", "small.txt"])
        self.assertEqual(alpha.size_bytes, 5200)
        self.assertEqual(alpha.dir_count, 1)
        self.assertEqual(alpha.file_count, 2)

        all_dirs = [d.name for d in root.iter_dirs()]
        self.assertEqual(all_dirs, [self.root.name, "alpha", "deep", "beta"])

    @staticmethod
    def _create_dir_link(target: Path, link: Path):
        try:
            os.symlink(target, link, target_is_directory=True)
        except OSError:
            import _winapi
            _winapi.CreateJunction(str(target), str(link))

    def test_scan_does_not_follow_symlinks(self):
        external = Path(tempfile.mkdtemp())
        try:
            (external / "outside.bin").write_bytes(b"z" * 10000)
            (self.root / "real.bin").write_bytes(b"a" * 300)
            link = self.root / "linked_dir"
            self._create_dir_link(external, link)

            res = st.scan_tree(self.root)
            self.assertEqual(res.root.size_bytes, 300)
            link_node = next(c for c in res.root.children if c.name == "linked_dir")
            self.assertTrue(link_node.is_link)
            self.assertFalse(link_node.is_dir)
            self.assertEqual(link_node.size_bytes, 0)
        finally:
            for p in external.rglob("*"):
                if p.is_file():
                    p.unlink()
            external.rmdir()

    def test_remove_node_updates_ancestors_and_resorts(self):
        self._populate_sample()
        root = st.scan_tree(self.root).root
        huge = root.find_by_path(self.root / "alpha" / "deep" / "huge.bin")
        self.assertIsNotNone(huge)

        removed = root.remove_node(huge)
        self.assertTrue(removed)
        # alpha drops from 5200 to 200, so beta (1500) becomes the largest top-level entry.
        self.assertEqual(root.size_bytes, 200 + 1500 + 800)
        self.assertEqual(root.file_count, 3)
        self.assertEqual([c.name for c in root.children], ["beta", "root_file.dat", "alpha"])

    def test_replace_node_updates_ancestors(self):
        self._populate_sample()
        root = st.scan_tree(self.root).root
        beta_node = root.find_by_path(self.root / "beta")
        self.assertIsNotNone(beta_node)

        # Add a huge file into beta and rescan only beta.
        (self.root / "beta" / "giant.iso").write_bytes(b"g" * 9000)
        fresh_beta = st.scan_tree(self.root / "beta").root
        self.assertTrue(root.replace_node(beta_node, fresh_beta))

        self.assertEqual(root.size_bytes, 5200 + 10500 + 800)
        self.assertEqual(root.file_count, 5)
        self.assertEqual(root.children[0].name, "beta")

    def test_delete_paths_safe_dedup_dry_run_and_symlinks(self):
        self._populate_sample()
        alpha_dir = self.root / "alpha"
        nested_file = alpha_dir / "deep" / "huge.bin"

        # Dry run must not delete anything.
        dry = st.delete_paths([alpha_dir, nested_file], dry_run=True)
        self.assertTrue(dry.dry_run)
        self.assertEqual(dry.deleted, [alpha_dir])
        self.assertTrue(nested_file.exists())

        # Symlink / junction deletion must NOT delete target directory contents.
        external = Path(tempfile.mkdtemp())
        try:
            ext_file = external / "keep.txt"
            ext_file.write_text("safe", encoding="utf-8")
            link = self.root / "ext_link"
            self._create_dir_link(external, link)

            rep = st.delete_paths([alpha_dir, nested_file, link, Path(os.path.abspath(os.sep))])
            self.assertFalse(alpha_dir.exists())
            self.assertFalse(link.exists())
            self.assertTrue(ext_file.exists())
            # Drive root must be rejected.
            self.assertEqual(len(rep.failed), 1)
            self.assertIn("drive root", rep.failed[0][1].lower())
        finally:
            if (external / "keep.txt").exists():
                (external / "keep.txt").unlink()
            external.rmdir()

    def test_cancel_scan(self):
        self._populate_sample()
        cancel = threading.Event()
        cancel.set()
        res = st.scan_tree(self.root, cancel_event=cancel)
        self.assertTrue(res.cancelled)

    def test_format_tree_report_and_drives(self):
        self._populate_sample()
        root = st.scan_tree(self.root).root
        report = st.format_tree_report(root)
        self.assertIn("DISKSPRITE SPACE HOGS REPORT", report)
        self.assertIn("alpha", report)
        self.assertIn("huge.bin", report)
        drives = st.list_available_drives()
        self.assertGreaterEqual(len(drives), 1)


if __name__ == "__main__":
    unittest.main()
