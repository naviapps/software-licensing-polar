"""Check the native framework and immutable Core source selection."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sdk_tooling import adapters

from distribution import verify_bindings as bindings


class MacOSRuntimeTests(unittest.TestCase):
    def test_bindings_follow_the_sdk_framework_declaration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "sdk-tooling.toml").write_text(
                '[checks.rust_c.c]\nframework = "Renamed/CLicensing.framework"\n'
            )
            self.assertEqual(
                bindings.framework_binary(root, adapters.load),
                root / "Renamed/CLicensing.framework/CLicensing",
            )

    def test_framework_verification_requires_the_library_selected_by_the_receipt(self):
        native = Mock(artifact=Path("Fixture.xcframework"), module="CFixture")
        library = native.artifact / "macos-arm64_x86_64/CFixture.framework/CFixture"
        with self.assertRaisesRegex(ValueError, "differs from the verified native artifact"):
            bindings.verify_framework(native, Path("Other.framework/Other"))
        native.verify.assert_not_called()
        bindings.verify_framework(native, library)
        native.verify.assert_called_once_with()


class DependencySourceTests(unittest.TestCase):
    def test_core_pin_requires_one_exact_cargo_lock_source(self):
        revision = "a" * 40
        source = f"git+{bindings.CORE_URL}?rev={revision}#{revision}"
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(bindings, "ROOT", Path(directory)),
        ):
            root = bindings.ROOT
            (root / "Cargo.toml").write_text(
                "[workspace.dependencies]\n"
                f'software-licensing = {{ git = "{bindings.CORE_URL}", rev = "{revision}" }}\n'
            )
            lock = root / "Cargo.lock"
            entry = '[[package]]\nname = "software-licensing"\nsource = "{}"\n'
            lock.write_text(entry.format(source))
            self.assertEqual(bindings.locked_core_revision(), revision)
            for sources in ((f"{source[:-1]}b",), (source, source)):
                with self.subTest(sources=sources):
                    lock.write_text("".join(entry.format(source) for source in sources))
                    with self.assertRaisesRegex(ValueError, "one immutable SoftwareLicensing"):
                        bindings.locked_core_revision()


if __name__ == "__main__":
    unittest.main()
