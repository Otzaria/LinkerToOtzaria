import importlib.util
from pathlib import Path
import shutil
import stat
import tempfile
import unittest
import warnings
import zipfile


ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("model_identity", ROOT / "ci/model_identity.py")
identity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(identity)


class ModelIdentityTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.paths = {}
        for name in identity.MODEL_NAMES:
            self.make_model(name)

    def make_model(self, name, files=None):
        files = files or {"config.cfg": b"[model]\n", "tokenizer": b"tokenizer\0", "ner/model": b"weights\0"}
        package = self.root / f"{name}_pkg"
        if package.exists():
            shutil.rmtree(package)
        with zipfile.ZipFile(self.root / f"{name}-any-py3-none-any.whl", "w") as archive:
            archive.writestr(f"{name}/__init__.py", "# package\n")
            for relative, content in files.items():
                archive.writestr(f"{name}/{name}-1.0.0/{relative}", content)
            archive.extractall(package)
        self.paths[name] = package / name / f"{name}-1.0.0"

    def test_both_verified_trees_have_stable_path_independent_identity(self):
        first = identity.verify_models(self.root)
        self.assertEqual(first, identity.verify_models(self.root, self.paths))
        other = self.root / "relocated"
        other.mkdir()
        for item in list(self.root.iterdir()):
            if item == other:
                continue
            if item.is_dir():
                shutil.copytree(item, other / item.name)
            else:
                shutil.copyfile(item, other / item.name)
        moved = identity.verify_models(other)
        for name in identity.MODEL_NAMES:
            self.assertEqual(first[name]["tree_sha256"], moved[name]["tree_sha256"])
            self.assertEqual(first[name]["wheel_sha256"], moved[name]["wheel_sha256"])
            self.assertNotEqual(first[name]["path"], moved[name]["path"])
            self.assertEqual(first[name]["file_count"], 3)
        self.assertEqual(len(moved[identity.MODEL_NAMES[0]]["tree_sha256"]), 64)

    def test_wheel_packaging_is_distinct_from_loaded_model_content(self):
        name = identity.MODEL_NAMES[0]
        first = identity.verify_models(self.root)[name]
        wheel = self.root / f"{name}-any-py3-none-any.whl"
        with zipfile.ZipFile(wheel) as archive:
            contents = [(entry.filename, archive.read(entry)) for entry in archive.infolist()]
        with zipfile.ZipFile(wheel, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for relative, content in reversed(contents):
                archive.writestr(relative, content)
        repacked = identity.verify_models(self.root)[name]
        self.assertEqual(first["tree_sha256"], repacked["tree_sha256"])
        self.assertNotEqual(first["wheel_sha256"], repacked["wheel_sha256"])

    def test_content_missing_extra_and_size_corruption_fail(self):
        name = identity.MODEL_NAMES[0]
        for kind in ("content", "missing", "extra", "size"):
            with self.subTest(kind=kind):
                self.make_model(name)
                file = self.paths[name] / "tokenizer"
                if kind == "content":
                    file.write_bytes(b"TokenizER\0")
                elif kind == "missing":
                    file.unlink()
                elif kind == "extra":
                    (self.paths[name] / "unused.bin").write_bytes(b"extra")
                else:
                    file.write_bytes(b"longer tokenizer")
                with self.assertRaisesRegex(RuntimeError, "differ"):
                    identity.verify_models(self.root)

    def test_all_model_files_and_names_contribute_to_tree_hash(self):
        name = identity.MODEL_NAMES[0]
        original = identity.verify_models(self.root)[name]["tree_sha256"]
        self.make_model(name, {"config.cfg": b"[model]\n", "tokenizer": b"changed\0", "ner/model": b"weights\0"})
        changed = identity.verify_models(self.root)[name]["tree_sha256"]
        self.assertNotEqual(original, changed)
        self.make_model(name, {"config.cfg": b"[model]\n", "tokenizer": b"tokenizer\0", "ner/renamed": b"weights\0"})
        self.assertNotEqual(original, identity.verify_models(self.root)[name]["tree_sha256"])

    def test_duplicate_wheels_or_extracted_versions_fail(self):
        name = identity.MODEL_NAMES[0]
        duplicate = self.root / f"{name}-other.whl"
        duplicate.write_bytes(b"duplicate")
        with self.assertRaisesRegex(RuntimeError, "exactly one.*wheel"):
            identity.verify_models(self.root)
        duplicate.unlink()
        (self.paths[name].parent / f"{name}-2.0.0").mkdir()
        with self.assertRaisesRegex(RuntimeError, "exactly one extracted"):
            identity.verify_models(self.root)
        with self.assertRaisesRegex(RuntimeError, "exactly one extracted"):
            identity.verify_models(self.root, self.paths)

    def test_symlinks_in_model_tree_or_package_are_rejected(self):
        name = identity.MODEL_NAMES[0]
        for kind in ("file", "directory", "model", "package"):
            with self.subTest(kind=kind):
                self.make_model(name)
                if kind == "file":
                    path = self.paths[name] / "tokenizer"
                    target = self.root / "tokenizer-target"
                    path.rename(target)
                    path.symlink_to(target)
                elif kind == "directory":
                    (self.paths[name] / "link").symlink_to(self.root, target_is_directory=True)
                else:
                    path = self.paths[name] if kind == "model" else self.paths[name].parent
                    target = self.root / f"target-{kind}"
                    path.rename(target)
                    path.symlink_to(target, target_is_directory=True)
                with self.assertRaisesRegex(RuntimeError, "symlink"):
                    identity.verify_models(self.root)

    def test_wheel_symlinks_duplicate_members_and_traversal_fail(self):
        name = identity.MODEL_NAMES[0]
        wheel = self.root / f"{name}-any-py3-none-any.whl"
        for kind in ("link", "duplicate", "traversal", "ambiguous"):
            with self.subTest(kind=kind):
                self.make_model(name)
                with zipfile.ZipFile(wheel, "a") as archive, warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    if kind == "link":
                        entry = zipfile.ZipInfo(f"{name}/{name}-1.0.0/link")
                        entry.create_system = 3
                        entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                        archive.writestr(entry, "tokenizer")
                    elif kind == "duplicate":
                        archive.writestr(f"{name}/{name}-1.0.0/tokenizer", b"tokenizer\0")
                    elif kind == "traversal":
                        archive.writestr("../escape", b"bad")
                    else:
                        archive.writestr(f"{name}/{name}-2.0.0/tokenizer", b"other")
                with self.assertRaisesRegex(RuntimeError, "links|duplicate|unsafe|one nonempty"):
                    identity.verify_models(self.root)

    def test_explicit_model_paths_require_exact_pair_inside_root(self):
        with self.assertRaisesRegex(RuntimeError, "exactly both"):
            identity.verify_models(self.root, {})
        with self.assertRaisesRegex(RuntimeError, "outside"):
            identity.verify_models(self.root, {**self.paths, identity.MODEL_NAMES[0]: self.root.parent})

    def test_no_partial_output_is_emitted_for_a_failed_second_model(self):
        output = self.root / "identity.json"
        (self.paths[identity.MODEL_NAMES[1]] / "tokenizer").unlink()
        with self.assertRaisesRegex(RuntimeError, "differ"):
            identity.main(["--models-root", str(self.root), "--output", str(output)])
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
