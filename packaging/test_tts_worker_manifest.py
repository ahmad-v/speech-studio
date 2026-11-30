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
            self.assertEqual(engine["id"], "speech-studio-sherpa-worker")
            self.assertEqual(engine["sha256"], hashlib.sha256(b"worker fixture").hexdigest())
            self.assertEqual(engine["executable"], "speech-studio-tts-worker")
            self.assertEqual(engine["timeout_ms"], 600000)
            self.assertEqual(engine["max_stdout_bytes"], 16 * 1024 * 1024)
            self.assertEqual(len(engine["capabilities"]), 1)

    def test_diarization_capability_requires_installed_pack(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "app"
            app.mkdir()
            worker = app / "worker"
            worker.write_bytes(b"worker fixture")
            worker.chmod(0o755)
            with self.assertRaises(ValueError):
                module.build(app, worker, include_diarization=True)
            pack = app / "engines" / "speaker-diarization-pyannote3-3dspeaker-v1"
            pack.mkdir(parents=True)
            (pack / "manifest.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "does not match the reviewed manifest"):
                module.build(app, worker, include_diarization=True)
            expected = self._write_valid_diarization_pack(pack)
            record = json.loads(module.build(
                app,
                worker,
                include_diarization=True,
                _expected_diarization_manifest=expected,
            ).read_text())
            self.assertEqual(len(record["engines"][0]["capabilities"]), 2)

    def test_diarization_only_manifest_does_not_advertise_missing_tts_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "app"
            app.mkdir()
            worker = app / "worker"
            worker.write_bytes(b"worker fixture")
            worker.chmod(0o755)
            pack = app / "engines" / "speaker-diarization-pyannote3-3dspeaker-v1"
            pack.mkdir(parents=True)
            expected = self._write_valid_diarization_pack(pack)
            record = json.loads(
                module.build(
                    app,
                    worker,
                    include_diarization=True,
                    include_tts=False,
                    _expected_diarization_manifest=expected,
                ).read_text()
            )
            capabilities = record["engines"][0]["capabilities"]
            self.assertEqual(len(capabilities), 1)
            self.assertEqual(capabilities[0]["operation"], "offline speaker diarization")

    def test_diarization_capability_rejects_hash_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "app"
            app.mkdir()
            worker = app / "worker"
            worker.write_bytes(b"worker fixture")
            worker.chmod(0o755)
            pack = app / "engines" / "speaker-diarization-pyannote3-3dspeaker-v1"
            pack.mkdir(parents=True)
            expected = self._write_valid_diarization_pack(pack)
            (pack / "speaker-embedding.onnx").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                module.build(
                    app,
                    worker,
                    include_diarization=True,
                    _expected_diarization_manifest=expected,
                )

    def test_rejects_self_consistent_manifest_not_matching_reviewed_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp) / "speaker-diarization-pyannote3-3dspeaker-v1"
            pack.mkdir()
            self._write_valid_diarization_pack(pack)
            with self.assertRaisesRegex(ValueError, "does not match the reviewed manifest"):
                module.validate_diarization_pack(pack)

    def test_rejects_unexpected_installed_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp) / "speaker-diarization-pyannote3-3dspeaker-v1"
            pack.mkdir()
            expected = self._write_valid_diarization_pack(pack)
            (pack / "extra.txt").write_text("unexpected", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing or unexpected entries"):
                module.validate_diarization_pack(pack, expected)

    def test_rejects_symlinked_diarization_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pack = root / "speaker-diarization-pyannote3-3dspeaker-v1"
            pack.mkdir()
            expected = self._write_valid_diarization_pack(pack)
            outside = root / "outside-model"
            outside.write_bytes(b"asset-0")
            (pack / "segmentation.int8.onnx").unlink()
            try:
                (pack / "segmentation.int8.onnx").symlink_to(outside)
            except OSError as error:
                self.skipTest(f"symlink creation is unavailable: {error}")
            with self.assertRaisesRegex(ValueError, "not a regular file"):
                module.validate_diarization_pack(pack, expected)

    @staticmethod
    def _write_valid_diarization_pack(pack):
        names = [
            "segmentation.int8.onnx",
            "speaker-embedding.onnx",
            "LICENSE-pyannote-MIT",
            "LICENSE-3dspeaker-Apache-2.0",
            "MODEL-CARD.md",
        ]
        records = []
        for index, name in enumerate(names):
            content = f"asset-{index}".encode()
            (pack / name).write_bytes(content)
            records.append({
                "name": name,
                "size_bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            })
        manifest = {
            "schema_version": 1,
            "id": "speaker-diarization-pyannote3-3dspeaker-v1",
            "engine": "sherpa-onnx",
            "engine_version": "2.0.3",
            "files": records,
        }
        (pack / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return manifest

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
