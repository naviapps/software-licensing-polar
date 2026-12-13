"""Check immutable Core source selection."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from distribution import core_pin


class DependencySourceTests(unittest.TestCase):
    def test_core_pin_requires_one_exact_cargo_lock_source(self):
        revision = "a" * 40
        source = f"git+{core_pin.CORE_URL}?rev={revision}#{revision}"
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(core_pin, "ROOT", Path(directory)),
        ):
            root = core_pin.ROOT
            (root / "Cargo.toml").write_text(
                "[workspace.dependencies]\n"
                f'software-licensing = {{ git = "{core_pin.CORE_URL}", rev = "{revision}" }}\n'
            )
            lock = root / "Cargo.lock"
            entry = '[[package]]\nname = "software-licensing"\nsource = "{}"\n'
            lock.write_text(entry.format(source))
            self.assertEqual(core_pin.locked_core_revision(), revision)
            for sources in ((f"{source[:-1]}b",), (source, source)):
                with self.subTest(sources=sources):
                    lock.write_text("".join(entry.format(source) for source in sources))
                    with self.assertRaisesRegex(ValueError, "one immutable SoftwareLicensing"):
                        core_pin.locked_core_revision()


if __name__ == "__main__":
    unittest.main()
