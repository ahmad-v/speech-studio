import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

MODULE = Path(__file__).with_name("tts_worker_manifest.py")
spec = importlib.util.spec_from_file_location("tts_worker_manifest", MODULE)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class WorkerManifestTests(unittest.TestCase):
    def test_manifest_hash_pins_installed_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "app"
            app.mkdir()
            worker = app / "speech-studio-tts-worker"
            worker.write_bytes(b"worker fixture")
            worker.chmod(0o755)
            manifest = module.build(app, worker)
            record = json.loads(manifest.read_text())
            engine = record["engines"][0]
            self.assertEqual(engine["sha256"], hashlib.sha256(b"worker fixture").hexdigest())
            self.assertEqual(engine["executable"], "speech-studio-tts-worker")
            self.assertEqual(engine["timeout_ms"], 300000)

    def test_refuses_existing_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "app"
            app.mkdir()
            worker = app / "worker"
            worker.write_bytes(b"test")
            worker.chmod(0o755)
            target = app / "engines" / "manifest.json"
            target.parent.mkdir()
            target.write_text("preserve")
            with self.assertRaises(FileExistsError):
                module.build(app, worker)
            self.assertEqual(target.read_text(), "preserve")

    def test_worker_must_be_inside_application(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "app"
            app.mkdir()
            worker = root / "worker"
            worker.write_bytes(b"x")
            worker.chmod(0o755)
            with self.assertRaises(ValueError):
                module.build(app, worker)


if __name__ == "__main__":
    unittest.main()
