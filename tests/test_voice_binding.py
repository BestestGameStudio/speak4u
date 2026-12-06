import argparse
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf

from voiceu.cli import _saved_qwen_reference, bind_voice
from voiceu.models import QWEN_MODEL
from voiceu.web import Workspace


class VoiceBindingTest(unittest.TestCase):
    def test_selected_qwen_reference_replaces_the_training_prompt(self):
        with TemporaryDirectory() as path:
            root = Path(path).resolve()
            adapter = root / "runs" / "qwen" / "final_adapter"
            references = root / "references"
            adapter.mkdir(parents=True)
            references.mkdir()
            (adapter / "adapter_config.json").write_text(json.dumps({"model_name": QWEN_MODEL}))
            (adapter / "adapters.safetensors").touch()
            sf.write(adapter / "reference.wav", np.zeros(2400), 24_000)
            (adapter / "reference.txt").write_text("Old prompt")
            wave = 0.1 * np.sin(np.arange(2400) / 7)
            reference = references / "new.wav"
            sf.write(reference, wave, 24_000)
            self.assertEqual(_saved_qwen_reference(adapter)[1], "Old prompt")

            body = {
                "action": "bind-voice", "adapter": "qwen/final_adapter",
                "reference": "uploaded/new.wav", "referenceText": "A corrected transcript.",
            }
            workspace = Workspace(root)
            args, result = workspace.command(body)
            self.assertEqual(args, [
                "bind-voice", str(adapter), str(reference), "--reference-text=A corrected transcript.",
            ])
            self.assertEqual(result, "qwen/final_adapter")

            bind_voice(argparse.Namespace(adapter=str(adapter), reference=str(reference),
                                          model=None, reference_text=body["referenceText"]))
            saved, transcript = _saved_qwen_reference(adapter)
            self.assertEqual(transcript, "A corrected transcript.")
            np.testing.assert_array_equal(sf.read(saved)[0], sf.read(reference)[0])

            # A saved manual voice is sufficient when the adapter has no training prompt.
            (adapter / "reference.wav").unlink()
            (adapter / "reference.txt").unlink()
            self.assertTrue(workspace.inventory()["adapters"][0]["hasVoice"])
            bind_voice(argparse.Namespace(adapter=str(adapter), reference=str(reference),
                                          model=None, reference_text=None))
            self.assertEqual(_saved_qwen_reference(adapter)[1], "")


if __name__ == "__main__":
    unittest.main()
