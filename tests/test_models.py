import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from voiceu.models import QWEN_MODEL, SPARK_MODEL, adapter_family, model_family, resolve_base


class TrainingModelTest(unittest.TestCase):
    def test_selects_default_and_qwen_preset(self):
        self.assertEqual(resolve_base(None), (SPARK_MODEL, "spark"))
        self.assertEqual(resolve_base(QWEN_MODEL), (QWEN_MODEL, "qwen3_tts"))

    def test_resume_and_generate_use_recorded_qwen_base(self):
        with TemporaryDirectory() as folder:
            adapter = Path(folder)
            config = {"model_name": "/custom/renamed-checkpoint", "base_family": "qwen3_tts"}
            (adapter / "adapter_config.json").write_text(json.dumps(config), encoding="utf-8")
            self.assertEqual(adapter_family(adapter), "qwen3_tts")
            self.assertEqual(resolve_base(None, adapter), (config["model_name"], "qwen3_tts"))
            self.assertEqual(resolve_base(QWEN_MODEL, adapter), (QWEN_MODEL, "qwen3_tts"))
            with self.assertRaisesRegex(ValueError, "model family"):
                resolve_base(SPARK_MODEL, adapter)

    def test_supports_local_qwen_and_legacy_spark_adapters(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)
            (path / "config.json").write_text('{"model_type":"qwen3_tts"}', encoding="utf-8")
            self.assertEqual(model_family(path), "qwen3_tts")
            (path / "adapter_config.json").write_text(json.dumps({"model_name": SPARK_MODEL}), encoding="utf-8")
            self.assertEqual(resolve_base(None, path), (SPARK_MODEL, "spark"))


if __name__ == "__main__":
    unittest.main()
