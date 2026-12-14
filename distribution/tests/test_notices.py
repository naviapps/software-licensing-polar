"""Verify that inherited notices preserve the upstream bytes."""

import tempfile
import unittest
from pathlib import Path

from distribution.verify_notices import verify_inherited_notices


class NoticeTests(unittest.TestCase):
    def test_inherited_notices_must_match_pinned_core_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            core = root / "core"
            relative = Path("ThirdParty/LicenseKit")
            with self.assertRaisesRegex(ValueError, "notice is missing"):
                verify_inherited_notices(root, core)
            for tree in (root, core):
                notice = tree / relative
                notice.mkdir(parents=True)
                (notice / "LICENSE").write_bytes(b"license\r\n")
                (notice / "NOTICE").write_bytes(b"notice\n")
            verify_inherited_notices(root, core)
            (root / relative / "LICENSE").write_bytes(b"license\n")
            with self.assertRaisesRegex(ValueError, "notice differs"):
                verify_inherited_notices(root, core)
