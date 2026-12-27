import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import offload as o


class Test(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name).resolve()
        m = patch.multiple(
            o, records={}, S=root, LOG=root / "events", DB=root / "db", OUT=root
        )
        m.start()
        self.addCleanup(m.stop)
        self.path = root / "test.mp4"
        self.path.write_bytes(b"abc")
        self.r = o.item(o.sha(self.path), 3, [str(self.path)], "Test", "note")
        self.r.update(release_ok=True, release_until=o.time.time() + 3600)
        self.meta = {
            "ID": "123456789abcdef",
            "Size": 3,
            "Hashes": {"sha256": self.r["sha256"]},
        }
        loc = patch.object(o.Path, "home", return_value=root)
        loc.start()
        self.addCleanup(loc.stop)

    def tearDown(self):
        self.assertTrue(self.path.exists())

    def test_copy_only(self):
        with patch.object(o, "upload"), patch.object(o, "readback"):
            o.transfer(self.r)
        self.assertTrue(self.r["s3"])
        self.assertTrue(o.pending(self.r))
        self.assertFalse(self.r["removed"])
        self.assertFalse(hasattr(o, "reclaim"))

    def test_changed(self):
        self.path.write_bytes(b"xyz")
        with self.assertRaises(ValueError):
            o.transfer(self.r)

    def test_bad_readback(self):
        with (
            patch.object(o, "upload"),
            patch.object(o, "readback", side_effect=ValueError("bad")),
            self.assertRaises(ValueError),
        ):
            o.transfer(self.r)
        self.assertFalse(self.r["s3"])

    def test_no_overwrite(self):
        self.r["s3"] = o.ROOT + "x"
        with self.assertRaises(FileExistsError):
            o.restore(self.r, o.S)

    def test_drive_error(self):
        self.r["s3"] = o.ROOT + "x"
        with patch.object(o, "cli", return_value=b"{}"), self.assertRaises(ValueError):
            o.migrate(self.r)
        self.assertTrue(o.pending(self.r))
        self.assertTrue(self.r["s3"])

    def test_drive_success(self):
        self.r["s3"] = o.ROOT + "x"
        with patch.object(o, "cli", return_value=o.json.dumps(self.meta)):
            o.migrate(self.r)
        self.assertEqual(self.r["drive_id"], self.meta["ID"])
        self.assertTrue(self.r["s3"])

    def test_direct(self):
        with patch.object(o, "cli", return_value=o.json.dumps(self.meta)) as cmd:
            o.migrate(self.r)
        self.assertIn("--immutable", cmd.call_args_list[0].args)
        self.assertFalse(o.pending(self.r))

    def test_pause(self):
        (o.S / "PAUSE").touch()
        with self.assertRaises(ValueError):
            o.migrate(self.r)

    def test_retries_never_expire(self):
        for _ in range(12):
            o.retry_later(self.r, "drive", "quota")
        self.r["drive_after"] = 0
        with (
            patch.object(o, "running", return_value=False),
            patch.object(o, "migrate") as m,
        ):
            o.drive_queue()
        m.assert_called_once()

    def test_pending_includes_local(self):
        o.publish()
        self.assertIn(self.r["sha256"], (o.OUT / "To Google Drive.csv").read_text())

    def test_detect_missing_and_recover(self):
        o.confirm(self.r, self.meta, o.FOLDER)
        with patch.object(o, "listing", return_value=[]):
            o.reconcile_folder(o.FOLDER)
        self.assertTrue(o.pending(self.r))
        with patch.object(o, "listing", return_value=[self.meta]):
            o.reconcile_folder(o.FOLDER)
        self.assertFalse(o.pending(self.r))

    def test_no_false_loss_during_quota(self):
        o.confirm(self.r, self.meta, o.FOLDER)
        with patch.object(o, "listing", side_effect=RuntimeError("quota")):
            o.scan()
        self.assertFalse(o.pending(self.r))

    def test_hash_mismatch(self):
        self.meta["Hashes"]["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            o.confirm(self.r, self.meta, o.FOLDER)
        self.assertTrue(o.pending(self.r))

    def test_audit_missing(self):
        self.r.update(s3=o.ROOT + "missing")
        with patch.object(o, "cli", return_value=b"[]"):
            o.audit(True)
        self.assertTrue(self.r["audit_alert"])

    def test_identity(self):
        self.assertIs(self.r, o.item(o.sha(self.path), 3, ["other"], "x", "test"))
        self.assertEqual(len(self.r["paths"]), 2)


if __name__ == "__main__":
    unittest.main()
