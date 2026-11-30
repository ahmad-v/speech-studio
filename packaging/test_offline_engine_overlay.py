import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline_engine_overlay as overlay


def fake_elf_x64() -> bytes:
    header = bytearray(64)
    header[:6] = b"\x7fELF\x02\x01"
    header[18:20] = (62).to_bytes(2, "little")
    return bytes(header)


class OfflineEngineOverlayTests(unittest.TestCase):
    def test_tree_verifier_rejects_symlinks_and_unexpected_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "pack"
            root.mkdir()
            (root / "manifest.json").write_text("{}\n", encoding="utf-8")
            outside = Path(directory) / "outside.bin"
            outside.write_bytes(b"outside")
            (root / "model.bin").symlink_to(outside)
            expected = {"model.bin": (outside.stat().st_size, hashlib.sha256(outside.read_bytes()).hexdigest())}
            with self.assertRaisesRegex(ValueError, "symlink"):
                overlay.checked_tree(root, expected)
            (root / "model.bin").unlink()
            (root / "model.bin").write_bytes(outside.read_bytes())
            (root / "extra.bin").write_bytes(b"extra")
            with self.assertRaisesRegex(ValueError, "file set"):
                overlay.checked_tree(root, expected)

    def test_install_publishes_complete_engine_tree_and_refuses_reinstall(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            app = parent / "Speech Studio"
            app.mkdir()
            executable = app / "speech-studio"
            executable.write_bytes(fake_elf_x64())
            source = parent / "overlay"
            engines = source / "engines"
            engine_ids = list(overlay.ENGINE_IDS)
            for engine_id in engine_ids:
                (engines / engine_id).mkdir(parents=True, exist_ok=True)
                (engines / engine_id / "model.bin").write_bytes(engine_id.encode())
            source_manifest = {
                "schema_version": 1,
                "overlay_id": overlay.OVERLAY_ID,
                "target": overlay.TARGET,
                "engines": [{"id": item, "installed_bytes": 1, "files": []} for item in engine_ids],
                "installed_asset_bytes": len(engine_ids),
            }
            source.mkdir(exist_ok=True)
            (source / overlay.MANIFEST_NAME).write_text(json.dumps(source_manifest), encoding="utf-8")
            (source / "README.txt").write_text("test overlay", encoding="utf-8")
            records = source_manifest["engines"]
            with mock.patch.object(overlay, "check_binary") as check, \
                 mock.patch.object(overlay, "verify_overlay", return_value=source_manifest), \
                 mock.patch.object(overlay, "inventory", return_value=records):
                result = overlay.install(argparse_namespace(app, source))
                check.assert_called_once_with(executable, overlay.TARGET)
                self.assertEqual(result["engine_count"], 4)
                self.assertTrue((app / "engines" / engine_ids[0] / "model.bin").is_file())
                worker = app / "speech-studio-tts-worker"
                worker.write_bytes(b"verified isolated worker")
                worker.chmod(0o755)
                (app / "engines" / "manifest.json").write_text(json.dumps({
                    "schema_version": 1,
                    "engines": [{
                        "id": "speech-studio-sherpa-worker",
                        "version": "sherpa-onnx-2.0.3-worker-v2",
                        "executable": worker.name,
                        "sha256": hashlib.sha256(worker.read_bytes()).hexdigest(),
                        "health_check_args": ["health"],
                    }],
                }), encoding="utf-8")
                installed_manifest = overlay.verify_installed_app(app)
                self.assertEqual(installed_manifest["overlay_id"], overlay.OVERLAY_ID)
                before = (app / "engines" / engine_ids[0] / "model.bin").read_bytes()
                with self.assertRaises(FileExistsError):
                    overlay.install(argparse_namespace(app, source))
                self.assertEqual((app / "engines" / engine_ids[0] / "model.bin").read_bytes(), before)

    def test_installed_worker_manifest_rejects_tampering_and_unsafe_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / "app"
            engines = app / "engines"
            engines.mkdir(parents=True)
            worker = app / "speech-studio-tts-worker"
            worker.write_bytes(b"worker")
            worker.chmod(0o755)
            descriptor = {
                "id": "speech-studio-sherpa-worker",
                "version": "sherpa-onnx-2.0.3-worker-v2",
                "executable": worker.name,
                "sha256": hashlib.sha256(worker.read_bytes()).hexdigest(),
                "health_check_args": ["health"],
            }
            manifest = engines / "manifest.json"
            manifest.write_text(json.dumps({"schema_version": 1, "engines": [descriptor]}))
            overlay.verify_tts_worker_manifest(engines)
            worker.write_bytes(b"modified worker")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                overlay.verify_tts_worker_manifest(engines)
            descriptor["executable"] = "../outside"
            descriptor["sha256"] = hashlib.sha256(worker.read_bytes()).hexdigest()
            manifest.write_text(json.dumps({"schema_version": 1, "engines": [descriptor]}))
            with self.assertRaisesRegex(ValueError, "unsafe"):
                overlay.verify_tts_worker_manifest(engines)

    def test_install_rejects_wrong_architecture_before_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / "Speech Studio"
            app.mkdir()
            executable = app / "speech-studio"
            header = bytearray(fake_elf_x64())
            header[18:20] = (183).to_bytes(2, "little")
            executable.write_bytes(header)
            overlay_dir = Path(directory) / "overlay"
            overlay_dir.mkdir()
            with self.assertRaises(SystemExit):
                overlay.install(argparse_namespace(app, overlay_dir))
            self.assertFalse((app / "engines").exists())


def argparse_namespace(app: Path, source: Path):
    from argparse import Namespace
    return Namespace(app_dir=app, overlay=source)


if __name__ == "__main__":
    unittest.main()
