"""Adapt the pinned Piper pinyin voice and MIT-licensed reading data for sherpa-onnx."""
import json
import unicodedata
from functools import lru_cache
from pathlib import Path

INITIALS = ("zh", "ch", "sh", *"bpmfdtnlgkhjqxrzcsyw")
TONE_MARKS = {"\u0304": "1", "\u0301": "2", "\u030c": "3", "\u0300": "4"}
# Contextual readings absent from, or ambiguous in, the upstream phrase dictionary.
PRACTICE_READINGS = {
    "重试": "chóng shì", "重传": "chóng chuán", "重做": "chóng zuò",
    "回调": "huí diào", "还款": "huán kuǎn",
}


@lru_cache(maxsize=4096)
def syllable(reading: str) -> tuple[str, str, str, str]:
    tone = "5"
    letters = []
    for char in unicodedata.normalize("NFD", reading):
        if char in TONE_MARKS:
            tone = TONE_MARKS[char]
        elif char == "\u0308" and letters and letters[-1] == "u":
            letters[-1] = "v"
        else:
            letters.append(char)
    spelling = "".join(letters)
    initial = next((part for part in INITIALS if spelling.startswith(part)), "")
    return initial or "Ø", spelling[len(initial):], tone, "_"


def write_pronunciations(config: dict, characters: Path, phrases: Path, output: Path) -> None:
    tokens = config["phoneme_id_map"]
    with (output / "tokens.txt").open("w", encoding="utf-8", newline="\n") as file:
        for token, (number,) in tokens.items():
            file.write(f"{token} {number}\n")

    def first_reading(candidates: list[str]) -> str:
        for candidate in candidates:
            phones = syllable(candidate)
            if all(phone in tokens for phone in phones):
                return " ".join(phones)
        return ""

    entries = {}
    for code, readings in json.loads(characters.read_bytes()).items():
        pronunciation = first_reading(readings.split(","))
        if pronunciation:
            entries[chr(int(code))] = pronunciation
    for phrase, readings in json.loads(phrases.read_bytes()).items():
        phones = [first_reading(alternatives) for alternatives in readings]
        if len(phones) == len(phrase) and all(phones):
            entries[phrase] = " ".join(phones)
    for word, readings in PRACTICE_READINGS.items():
        entries[word] = " ".join(" ".join(syllable(reading)) for reading in readings.split())
    with (output / "lexicon.txt").open("w", encoding="utf-8", newline="\n") as file:
        for word in sorted(entries):
            file.write(f"{word} {entries[word]}\n")


def add_sherpa_metadata(model: Path, config: dict) -> None:
    """Append ModelProto.metadata_props to the hash-verified original, leaving its graph intact."""
    if config["phoneme_type"] != "pinyin":
        raise ValueError("expected a Piper pinyin model")
    properties = {
        "model_type": "vits", "comment": "piper", "language": "Chinese", "voice": "zh",
        "version": "1", "has_espeak": "0", "has_g2pw": "1",
        "n_speakers": str(config["num_speakers"]), "sample_rate": str(config["audio"]["sample_rate"]),
    }

    def protobuf_field(tag: int, value: bytes) -> bytes:
        # All fields in these fixed StringStringEntryProto messages fit a one-byte varint.
        if len(value) >= 128:
            raise ValueError("metadata field is too long")
        return bytes([tag << 3 | 2, len(value)]) + value

    with model.open("ab") as file:
        for key, value in properties.items():
            entry = protobuf_field(1, key.encode()) + protobuf_field(2, value.encode())
            file.write(protobuf_field(14, entry))
