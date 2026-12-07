"""One CPU inference job. Audio and transcripts are confined to this process and its pipes."""
import io
import json
import re
import sys
import unicodedata
import wave
from pathlib import Path

TTS_MODEL = "melo-tts-zh"
DIALOGUE_MODEL = "piper-chaowen-zh"
KOKORO_MODEL = "kokoro-zh"
KOKORO_DIR = "kokoro-int8-multi-lang-v1_1"
ASR_MODEL = "vosk-small-cn"
MAX_RECORDING_SECONDS = 90
MAX_INPUT_WAV = 16_000 * 2 * MAX_RECORDING_SECONDS + 4096

# Melo's pinned lexicon has these English syllables and letter names, but
# lacks several database and API names common in defense questions.
TERM_READINGS = {
    "redis": "reh diss", "postgres": "post gress", "postgresql": "post gress q l",
    "mysql": "my s q l", "sql": "s q l", "api": "ay p i",
    "javascript": "java script", "typescript": "type script",
}


def pronounce_technical_terms(text: str) -> str:
    def reading(match):
        word = match.group()
        return TERM_READINGS.get(word.lower(), word)

    return re.sub(r"[A-Za-z]+", reading, text)


def speech_segments(text: str):
    """Keep the intonation of a sentence while bounding peak CPU model memory."""
    for match in re.finditer(r"[^。！？!?；;\n]+[。！？!?；;]*", text):
        sentence = match.group().strip()
        while len(sentence) > 64:
            # Use the last available clause boundary instead of cutting a word at the limit.
            end = max(sentence.rfind(mark, 0, 64) for mark in "，,、：: \t") + 1
            end = end or 64
            yield sentence[:end].strip()
            sentence = sentence[end:].strip()
        if sentence:
            yield sentence


def synthesize(models: Path, question: str, model: str = TTS_MODEL) -> bytes:
    import numpy as np
    import sherpa_onnx as so

    question = re.sub(r"[Ａ-Ｚａ-ｚ]+", lambda m: unicodedata.normalize("NFKC", m.group()), question)
    if model == KOKORO_MODEL:
        directory = models / KOKORO_DIR
        kokoro = so.OfflineTtsKokoroModelConfig(
            model=str(directory / "model.int8.onnx"), voices=str(directory / "voices.bin"),
            tokens=str(directory / "tokens.txt"), data_dir=str(directory / "espeak-ng-data"),
            lexicon=",".join(str(directory / name) for name in ("lexicon-us-en.txt", "lexicon-zh.txt")),
        )
        backend = so.OfflineTtsModelConfig(kokoro=kokoro, provider="cpu", num_threads=1)
        rules = ("phone-zh.fst", "date-zh.fst", "number-zh.fst")
        rule_dir = directory
        speaker = 3  # zf_001 in the pinned 103-speaker release
    else:
        # The Piper voice has Mandarin phonemes only. Keep technical names and
        # the voice consistent throughout a mixed-language question.
        mandarin = model == DIALOGUE_MODEL and not re.search(r"[A-Za-z]", question)
        if not mandarin:
            question = pronounce_technical_terms(question)
        directory = models / ("chaowen" if mandarin else "neural-model")
        model_file = "model.onnx" if mandarin else "model.int8.onnx"
        rule_dir = models / "neural-model"
        rules = ("date.fst", "number.fst")
        voice_settings = {"noise_scale": 0.5, "noise_scale_w": 0.333} if mandarin else {}
        vits = so.OfflineTtsVitsModelConfig(model=str(directory / model_file),
                                            lexicon=str(directory / "lexicon.txt"), tokens=str(directory / "tokens.txt"),
                                            **voice_settings)
        backend = so.OfflineTtsModelConfig(vits=vits, provider="cpu", num_threads=1)
        speaker = 0
    config = so.OfflineTtsConfig(model=backend, rule_fsts=",".join(str(rule_dir / name) for name in rules))
    engine = so.OfflineTts(config)
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        for segment in speech_segments(question):
            audio = engine.generate(segment, sid=speaker, speed=1.0)
            pcm = np.asarray(audio.samples, dtype=np.float32)
            if not pcm.size:
                continue
            stride = 2 if audio.sample_rate == 44100 else 1
            if not wav.getnframes():
                wav.setframerate(audio.sample_rate // stride)
            samples = np.clip(pcm[::stride], -1, 1)
            wav.writeframesraw((samples * 32767).astype("<i2").tobytes())
        if not wav.getnframes():
            raise ValueError("no synthesized audio")
    return output.getvalue()


def transcribe(models: Path, payload: bytes) -> str:
    import vosk

    vosk.SetLogLevel(-1)
    with wave.open(io.BytesIO(payload)) as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth(), wav.getcomptype()) != (16000, 1, 2, "NONE"):
            raise ValueError("expected mono PCM16 WAV at 16 kHz")
        if not 0 < wav.getnframes() <= 16000 * MAX_RECORDING_SECONDS:
            raise ValueError("invalid recording duration")
        recognizer = vosk.KaldiRecognizer(vosk.Model(str(models / "vosk-model-small-cn-0.22")), 16000)
        pieces = []
        while frames := wav.readframes(4000):
            if recognizer.AcceptWaveform(frames):
                pieces.append(json.loads(recognizer.Result())["text"])
        pieces.append(json.loads(recognizer.FinalResult())["text"])
    # The Chinese recognizer separates every word; preserve spaces between Latin words.
    return re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", " ".join(p for p in pieces if p)).strip()


if __name__ == "__main__":
    models = Path(sys.argv[2])
    if sys.argv[1] in ("speak", TTS_MODEL, DIALOGUE_MODEL, KOKORO_MODEL):
        sys.stdout.buffer.write(synthesize(models, sys.stdin.buffer.read().decode("utf-8"), sys.argv[1]))
    elif sys.argv[1] == "listen":
        result = transcribe(models, sys.stdin.buffer.read(MAX_INPUT_WAV + 1))
        sys.stdout.buffer.write(json.dumps({"text": result}, ensure_ascii=False).encode("utf-8"))
