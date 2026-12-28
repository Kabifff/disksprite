import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import folder_move as move


class FolderMoveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.src, self.dst, self.journal = root/'old', root/'new', root/'log'
        self.src.mkdir()
        (self.src/'data').write_text("original")

    def run_move(self, undo=False):
        return move.transfer(self.src, self.dst, self.journal, undo)

    def test_nested(self):
        self.dst = self.src/'nested'
        with self.assertRaises(ValueError):
            self.run_move()

    def test_roundtrip(self):
        saved = self.run_move()
        self.assertTrue(self.src.is_junction())
        self.journal.unlink()
        (self.src/'data').write_text("edited")
        self.run_move(True)
        self.assertFalse(self.src.is_junction())
        self.assertEqual((self.src/'data').read_text(), 'edited')
        self.assertEqual((saved/'data').read_text(), 'original')
        self.assertTrue((self.dst/'data').exists())

    def test_failed_link(self):
        with patch('_winapi.CreateJunction', side_effect=OSError('failed')), self.assertRaises(OSError):
            self.run_move()
        self.assertEqual((self.src/'data').read_text(), 'original')
        self.assertFalse(self.src.is_junction())
        self.assertTrue((self.dst/'data').exists())

    def test_late_write(self):
        copy = move.copy_verified
        def concurrent(src, dst):
            expected = copy(src, dst)
            (src/'late').write_text('new')
            return expected
        with patch.object(move, 'copy_verified', concurrent), self.assertRaises(OSError):
            self.run_move()
        self.assertTrue((self.src/'late').exists())
