import importlib.util
from pathlib import Path
import unittest
from unittest import mock
from types import SimpleNamespace
import sys


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("stage_writer", ROOT / "ci/write_stage_fingerprints.py")
writer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(writer)


class StageFingerprintSettingsTest(unittest.TestCase):
    def test_gpu_identity_uses_the_actual_cupy_backend(self):
        runtime = SimpleNamespace(
            getDeviceCount=lambda: 1, getDevice=lambda: 0,
            getDeviceProperties=lambda _device: dict(name=b"AMD test", major=11, minor=0,
                                                     gcnArchName=b"gfx1100", totalGlobalMem=24000000000),
            is_hip=True, runtimeGetVersion=lambda: 60200, driverGetVersion=lambda: 60200,
            deviceSynchronize=lambda: None,
        )
        cupy = SimpleNamespace(cuda=SimpleNamespace(runtime=runtime), uint8="uint8",
                               zeros=lambda *_args, **_kwargs: object(),
                               asnumpy=lambda _value: SimpleNamespace(tolist=lambda: [0]))
        with mock.patch.dict(sys.modules, {"cupy": cupy}):
            value = writer.accelerator_identity(require_gpu=True)
            self.assertEqual(value["backend"], "rocm")
            self.assertEqual(value["execution"], "cupy")
            self.assertEqual(value["device"], "AMD test")
            self.assertEqual(value["architecture"], "gfx1100")
            runtime.getDeviceCount = lambda: 0
            with self.assertRaisesRegex(RuntimeError, "CuPy model runtime"):
                writer.accelerator_identity(require_gpu=True)

    def test_torch_gpu_cannot_disguise_missing_model_backend(self):
        with mock.patch.dict(sys.modules, {"cupy": None,
                                          "torch": SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True))}):
            self.assertEqual(writer.accelerator_identity()["backend"], "cpu")
            with self.assertRaisesRegex(RuntimeError, "CuPy model runtime"):
                writer.accelerator_identity(require_gpu=True)

    def test_recovery_coordinates_do_not_invalidate_raw_inference(self):
        base = {
            "NER_WORKERS": "1", "NER_THREADS": "16",
            "LINKER_NER_MICROBATCH_TEXTS": "150", "PYTHONHASHSEED": "26",
        }
        recovery = {
            **base, "NER_BUNDLE_DIR": "/new/run/ner",
            "NER_CHECKPOINT_SOURCE_RUN_ID": "123456",
            "NER_CHECKPOINT_SOURCE_ENGINE_FINGERPRINT": "previous-resolver",
            "LINKER_NER_SERVICE_ID": "owned-current-service",
            "LINKER_NER_STAGE_FINGERPRINT": "prior",
            "LINKER_NER_SCOPE": "/run/lock/new-scope",
            "LINKER_NER_REQUEST_TIMEOUT_SECONDS": "600",
            "LINKER_NER_MAX_WAIT_SEC": "1800",
            "LINKER_RAW_NER_CACHE_DIR": "/new/cache",
            "LINKER_RAW_NER_CACHE_MAX_BYTES": "100000",
        }
        self.assertEqual(writer.inference_settings(base), writer.inference_settings(recovery))

    def test_model_grouping_and_numerical_settings_invalidate(self):
        for key in (
            "LINKER_NER_ENTITY_BATCH_SIZE", "LINKER_NER_REF_PART_BATCH_SIZE",
            "LINKER_NER_REF_PART_DEDUP", "LINKER_NER_REF_CACHE_BYTES",
            "LINKER_NER_MODEL_MAX_CHARS", "LINKER_NER_MICROBATCH_CHARS",
            "LINKER_NER_MICROBATCH_WAIT_MS", "CUBLAS_WORKSPACE_CONFIG",
            "HIP_VISIBLE_DEVICES", "CUDA_VISIBLE_DEVICES", "CUPY_ACCELERATORS",
            "HSA_OVERRIDE_GFX_VERSION", "HSA_ENABLE_DXG_DETECTION", "ROCM_PATH",
            "CUDA_MODULE_LOADING", "THINC_GPU_ALLOCATOR",
            "BLIS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
            "OMP_NUM_THREADS", "NER_WORKERS", "NER_THREADS", "PYTHONHASHSEED",
            "LINKER_NER_LANES", "CUPY_GPU_MEMORY_LIMIT",
        ):
            with self.subTest(setting=key):
                self.assertNotEqual(writer.inference_settings({key: "1"}),
                                    writer.inference_settings({key: "2"}))

    def test_normalizer_hash_ignores_line_numbers_but_tracks_behavior(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "normalizer.py"
            path.write_text("def build():\n    return ['a']\n")
            first = writer.function_sha(path, "build")
            path.write_text("# moved only\n\n\ndef build():\n    return ['a']\n")
            self.assertEqual(first, writer.function_sha(path, "build"))
            path.write_text("def build():\n    return ['b']\n")
            self.assertNotEqual(first, writer.function_sha(path, "build"))


if __name__ == "__main__":
    unittest.main()
