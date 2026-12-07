"""Checks for offline TTS routing and PCM assembly, without loading model weights."""
import io
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from server import create_app
from worker import KOKORO_DIR, pronounce_technical_terms, speech_segments, synthesize


class OfflineVoiceTest(unittest.TestCase):
    def test_technical_readings_keep_surrounding_words(self):
        self.assertEqual(pronounce_technical_terms("Redis、PostgreSQL 和 API 有何关联？"),
                         "reh diss、post gress q l 和 ay p i 有何关联？")
        self.assertEqual(pronounce_technical_terms("redistribute on Docker"), "redistribute on Docker")

    def test_segmentation_keeps_short_clauses_and_bounds_long_sentences(self):
        self.assertEqual(list(speech_segments("  先说说目标，再讲实现。\n为什么这样做？ ")),
                         ["先说说目标，再讲实现。", "为什么这样做？"])
        first = "请说明设计" * 8 + "，"
        remainder = "考虑实际运行" * 15 + "。"
        parts = list(speech_segments(first + remainder))
        self.assertEqual(parts[0], first)
        self.assertEqual("".join(parts), first + remainder)
        self.assertTrue(all(0 < len(part) <= 64 for part in parts))

    def test_model_listing_requires_the_assets_for_each_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = create_app(root)
            list_models = next(route.endpoint for route in app.routes if route.path == "/v1/models")

            def advertised():
                return {item["id"] for item in list_models()["data"]}

            def files(directory, names):
                path = root / directory
                path.mkdir(parents=True, exist_ok=True)
                for name in names:
                    (path / name).touch()

            self.assertEqual(advertised(), set())
            files("chaowen", ("model.onnx", "tokens.txt", "lexicon.txt"))
            self.assertEqual(advertised(), set(), "Piper also needs the mixed-language route")
            files("neural-model", ("model.int8.onnx", "tokens.txt", "lexicon.txt", "date.fst", "number.fst"))
            self.assertEqual(advertised(), {"piper-chaowen-zh", "melo-tts-zh"})

            files(KOKORO_DIR, ("model.int8.onnx", "lexicon-us-en.txt", "lexicon-zh.txt", "tokens.txt",
                               "date-zh.fst", "number-zh.fst", "phone-zh.fst"))
            files(Path(KOKORO_DIR) / "espeak-ng-data", ("phondata",))
            self.assertNotIn("kokoro-zh", advertised(), "missing voice styles cannot synthesize")
            files(KOKORO_DIR, ("voices.bin",))
            files("vosk-model-small-cn-0.22/am", ("final.mdl",))
            self.assertEqual(advertised(), {"melo-tts-zh", "piper-chaowen-zh", "kokoro-zh", "vosk-small-cn"})

    def test_route_and_multisegment_pcm(self):
        for model, question, engine_name, model_dir in [
            ("piper-chaowen-zh", "先说设计。为什么？", "vits", "chaowen"),
            ("piper-chaowen-zh", "先说设计。Ｄｏｃｋｅｒ 为什么适合？", "vits", "neural-model"),
            ("melo-tts-zh", "先说设计。为什么？", "vits", "neural-model"),
            ("kokoro-zh", "先说设计。为什么？", "kokoro", KOKORO_DIR),
        ]:
            with self.subTest(model=model, question=question):
                engine = Mock()
                engine.generate.side_effect = [
                    SimpleNamespace(sample_rate=24000, samples=np.full(240, amplitude))
                    for amplitude in (0.25, -0.25)
                ]
                sherpa = SimpleNamespace(OfflineTts=Mock(return_value=engine),
                                         OfflineTtsKokoroModelConfig=SimpleNamespace,
                                         OfflineTtsVitsModelConfig=SimpleNamespace,
                                         OfflineTtsModelConfig=SimpleNamespace,
                                         OfflineTtsConfig=SimpleNamespace)
                with patch.dict(sys.modules, {"sherpa_onnx": sherpa}):
                    payload = synthesize(Path("/models"), question, model)
                config = sherpa.OfflineTts.call_args.args[0]
                self.assertEqual(Path(getattr(config.model, engine_name).model).parent, Path("/models") / model_dir)
                self.assertEqual([call.args[0] for call in engine.generate.call_args_list],
                                 list(speech_segments(question.replace("Ｄｏｃｋｅｒ", "Docker"))))
                with wave.open(io.BytesIO(payload)) as wav:
                    self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()), (1, 2, 24000))
                    pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
                self.assertEqual(pcm.size, 480)
                self.assertTrue(np.all(pcm[:240] > 0) and np.all(pcm[240:] < 0))


if __name__ == "__main__":
    unittest.main()
