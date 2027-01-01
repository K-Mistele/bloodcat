"""Tests for the manifest gate and the exact files distributed by CI."""

import io
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github" / "release"))
from package import archive, extract, version


class Packaging(unittest.TestCase):
    def test_tag_must_match_manifest(self):
        manifest = 'Package {\n    version: "2.0.1"\n    toolchain: "0.0.29"\n}'
        self.assertEqual(version(manifest, "refs/heads/main"), "v2.0.1")
        self.assertEqual(version(manifest, "refs/tags/v2.0.1"), "v2.0.1")
        for ref in ("refs/tags/v2.0.2", "refs/tags/v2.0.1-rc", "refs/tags/2.0.1"):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                version(manifest, ref)
        for invalid in ("", manifest * 2, manifest.replace("0.0.29", "0.0.30")):
            with self.subTest(manifest=invalid), self.assertRaises(ValueError):
                version(invalid, "refs/heads/main")

    def test_archive_contains_only_named_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("bloodcat", "README.md", "LICENSE", "extra"):
                (root / name).write_text(name)
            out = root / "dist.tar.gz"
            archive(root, out)
            extract(out, root / "test")
            self.assertEqual(sorted(p.name for p in (root / "test").iterdir()), ["LICENSE", "README.md", "bloodcat"])
            self.assertEqual((root / "test/bloodcat").read_bytes(), b"bloodcat")
            self.assertEqual((root / "test/bloodcat").stat().st_mode & 0o777, 0o755)

    def test_extractor_rejects_unexpected_paths_and_links(self):
        for name, kind in [("../escape", tarfile.REGTYPE), ("bloodcat", tarfile.SYMTYPE)]:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                with tarfile.open(root / "bad.tar.gz", "w:gz") as tar:
                    entry = tarfile.TarInfo(name)
                    entry.type = kind
                    tar.addfile(entry, io.BytesIO())
                with self.assertRaises(ValueError):
                    extract(root / "bad.tar.gz", root / "test")
                self.assertFalse((root / "escape").exists())


if __name__ == "__main__":
    unittest.main()
