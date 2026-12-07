"""Download and verify the Mandarin speech models for the standalone CPU service."""
import argparse
import errno
import hashlib
import http.client
import json
import os
import shutil
import ssl
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

if __package__:
    from .chaowen_assets import add_sherpa_metadata, write_pronunciations
else:
    from chaowen_assets import add_sherpa_metadata, write_pronunciations

MELO_REVISION = "a0d5c6a264c0ef92d70d8661d8cc502d79627cd6"
MELO = f"https://huggingface.co/csukuangfj/vits-melo-tts-zh_en/resolve/{MELO_REVISION}"
PIPER_REVISION = "b9110752e0ab85cfcf6fc4606b9a08df4c5c1c25"
PIPER = f"https://huggingface.co/rhasspy/piper-voices/resolve/{PIPER_REVISION}"
CHAOWEN = f"{PIPER}/zh/zh_CN/chaowen/medium"
PYPINYIN_REVISION = "df101577145af2eb1abe5656e592e34e3bb56d23"
PYPINYIN = f"https://raw.githubusercontent.com/mozillazg/python-pinyin/{PYPINYIN_REVISION}"
RAW_GITHUB = "https://raw.githubusercontent.com/mozillazg"
CHAOWEN_SOURCES = {
    "config.json": (f"{CHAOWEN}/zh_CN-chaowen-medium.onnx.json",
                    "48477042ba5f07dc1f10ac535a25f21bb6a0f9c40581d2f6d0ce5f51a1d347a6"),
    "MODEL_CARD": (f"{CHAOWEN}/MODEL_CARD",
                   "4f9386b738601ccfdcca09ba34deef9b976e60930a010c7d5444716d3cfdb0ef"),
    "BASE_MODEL_CARD": (f"{PIPER}/en/en_US/hifi_tts_92/medium/MODEL_CARD",
                        "62cafa98605100626d876aadcfd3dfa961cac263fa338b1fe17fe0989545e700"),
    "PYPINYIN-LICENSE": (f"{PYPINYIN}/LICENSE.txt",
                         "1e6c90014b4912815c296ee64bb6f6280af47e6d4c5d80e86232dfc5defe764c"),
    "PINYIN-DATA-LICENSE": (f"{RAW_GITHUB}/pinyin-data/056e333e26926c3f532519264ec32a6c71aafed2/LICENSE",
                           "9c048697be2502a16e8bcb282d5d465a07295b2def0ffb05a269c5d39dbe1586"),
    "PHRASE-PINYIN-DATA-LICENSE": (f"{RAW_GITHUB}/phrase-pinyin-data/99b9fa87503f6598c94dd7c083c170b71675410b/LICENSE",
                                  "89ac55df747e4776088c3e77531ef61b973a1a59dd8e6a4548a58996da9a4f70"),
}
CHAOWEN_GENERATED = {
    "tokens.txt": "e9e6d2838a2676749adbf0376c4cf3c3cd28eb27ed953dcc2adcab8db3c33ba7",
    "lexicon.txt": "233b864d718b3ae6d6a807f1e4e4b941d48fc1bb309442b6d1034afb2198bd17",
    "model.onnx": "89ba22cdbc1d6299e6f8e03643d68d69b8fe109e7b98f2aa72390d9af9eb3572",
}
CHAOWEN_NOTICE = f"""Mandarin voice: Piper zh_CN-chaowen-medium (超文)
Source: {CHAOWEN}/MODEL_CARD
The Chaowen Chinese recordings are CC0. The base voice is Cori Samuel, reader 92,
Hi-Fi Multi-Speaker English TTS Dataset, NVIDIA Corporation (Bakhturina et al., 2021).
https://www.openslr.org/109/ — CC BY 4.0: https://creativecommons.org/licenses/by/4.0/
Upstream training and attribution details are in MODEL_CARD and BASE_MODEL_CARD.
This adaptation appends sherpa-onnx metadata to the original graph and builds a pinyin lexicon.
The model's input token IDs come from its original Piper configuration (config.json).
Pronunciations: {PYPINYIN}/pypinyin/
python-pinyin, pinyin-data and phrase-pinyin-data by mozillazg and contributors (MIT).
See the accompanying three dictionary licenses. Project-specific technical readings are added.
"""
FILES = {
    "model.int8.onnx": "f085f5079e05f039b800aeb542f5253c26a303211b0c6465d0d9387977855a63",
    "lexicon.txt": "7236884b02435ac5d10cf69b4be40a61b45aa676b5300f0e412f185748fee528",
    "tokens.txt": "d18664a7e12bd7ea1022ddaf951e534e136815016c5a809d6b64156bffb4369d",
    "date.fst": "eb8aa079ae3cb81d8f4404992f39d61a0cb990947512b5b8d1e54d1f6980e718",
    "number.fst": "743f402181fcfebf76cc2f0546b71fa26476e626fbe4e460fb7b4c3a7a8bd5bd",
    "LICENSE": "88a50e5a02bbc2a5c2f084dc19da751aa97b1690f5fda76cd8005c8634d1ca70",
    "README.md": "ae6e44dead53dfdbd5b4a77106226f3118eb910222b46cb5533a3860773fc6c7",
}
KOKORO = "kokoro-int8-multi-lang-v1_1"
KOKORO_ARCHIVE_SHA256 = "259c9c8bc906d6078e4e0570421885dabb68b539c2f970fcbb890a58eeaf3e9c"
VOSK = "vosk-model-small-cn-0.22"
VOSK_SHA256 = "3af8b0e7e0f835ae9d414ce5df580237a3cfb08d586c9fbbb0f7ff29ad5b14ba"


def digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def fetch(url: str, path: Path, expected: str) -> None:
    if path.is_file() and digest(path) == expected:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
    try:
        for attempt in range(3):
            try:
                with urllib.request.urlopen(url, timeout=120) as response, temporary.open("wb") as file:
                    shutil.copyfileobj(response, file)
                break
            except urllib.error.HTTPError as exc:
                if attempt == 2 or (exc.code < 500 and exc.code not in (408, 429)):
                    raise
            except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.IncompleteRead, ssl.SSLEOFError):
                if attempt == 2:
                    raise
            time.sleep(2 ** attempt)
        if digest(temporary) != expected:
            raise ValueError(f"checksum mismatch: {path.name}")
        temporary.chmod(0o644)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def install_chaowen(directory: Path) -> None:
    dest = directory / "chaowen"
    notice = CHAOWEN_NOTICE.encode("utf-8")
    expected = {name: checksum for name, (_, checksum) in CHAOWEN_SOURCES.items()}
    expected.update(CHAOWEN_GENERATED)
    expected["NOTICE"] = hashlib.sha256(notice).hexdigest()
    if all((dest / name).is_file() and digest(dest / name) == sha for name, sha in expected.items()):
        return
    with tempfile.TemporaryDirectory(dir=directory) as staging:
        scratch = Path(staging)
        output = scratch / "chaowen"
        output.mkdir()
        for name, (url, sha) in CHAOWEN_SOURCES.items():
            fetch(url, output / name, sha)
        fetch(f"{CHAOWEN}/zh_CN-chaowen-medium.onnx", output / "model.onnx",
              "83a5268616ad0aa2d3e2b67158824b5e23b24e0973473ce28859c059457b824e")
        characters, phrases = scratch / "pinyin_dict.json", scratch / "phrases_dict.json"
        fetch(f"{PYPINYIN}/pypinyin/{characters.name}", characters,
              "5f294c01e6c6c0a1c8e329c79335a3f8e0b27d06bf1de7a99244b765892d1e5b")
        fetch(f"{PYPINYIN}/pypinyin/{phrases.name}", phrases,
              "a45ff140a6b631ca9c82127b280a2f414e0aba6bb2824a0e9d1e77fff359c665")
        config = json.loads((output / "config.json").read_bytes())
        add_sherpa_metadata(output / "model.onnx", config)
        write_pronunciations(config, characters, phrases, output)
        for name, sha in CHAOWEN_GENERATED.items():
            if digest(output / name) != sha:
                raise ValueError(f"generated Chaowen checksum mismatch: {name}")
        (output / "NOTICE").write_bytes(notice)
        try:
            output.rename(dest)
        except OSError as exc:
            if exc.errno not in (errno.EEXIST, errno.ENOTEMPTY) or not dest.is_dir():
                raise
            # Repair only known assets, after every new file passed verification.
            for name in expected:
                os.replace(output / name, dest / name)


def install_kokoro(directory: Path) -> None:
    dest = directory / KOKORO
    marker = dest / ".source-sha256"
    if marker.is_file() and marker.read_text().strip() == KOKORO_ARCHIVE_SHA256:
        return
    if dest.exists():
        raise FileExistsError(f"{dest} exists without the expected source marker")
    with tempfile.TemporaryDirectory(dir=directory) as staging:
        archive = Path(staging) / (KOKORO + ".tar.bz2")
        fetch(f"https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/{archive.name}",
              archive, KOKORO_ARCHIVE_SHA256)
        with tarfile.open(archive, "r:bz2") as model:
            model.extractall(staging, filter="data")
        extracted = Path(staging) / KOKORO
        (extracted / marker.name).write_text(KOKORO_ARCHIVE_SHA256)
        extracted.rename(dest)


def install(directory: Path, *, kokoro: bool = False) -> None:
    target = directory / "neural-model"
    target.mkdir(parents=True, exist_ok=True)
    for name, checksum in FILES.items():
        fetch(f"{MELO}/{name}", target / name, checksum)
    install_chaowen(directory)
    if kokoro:
        install_kokoro(directory)
    marker = directory / VOSK / ".source-sha256"
    if marker.is_file() and marker.read_text().strip() == VOSK_SHA256:
        return
    with tempfile.TemporaryDirectory(dir=directory) as staging:
        archive = Path(staging) / (VOSK + ".zip")
        fetch(f"https://alphacephei.com/vosk/models/{VOSK}.zip", archive, VOSK_SHA256)
        # Only the exact hash-verified upstream archive is extracted.
        with zipfile.ZipFile(archive) as model:
            model.extractall(staging)
        (Path(staging) / VOSK / marker.name).write_text(VOSK_SHA256)
        dest = directory / VOSK
        if dest.exists():
            raise FileExistsError(f"{dest} already exists without the expected source marker; choose a clean model directory")
        (Path(staging) / VOSK).rename(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--kokoro", action="store_true", help="also install the 24 kHz Mandarin Kokoro voice")
    args = parser.parse_args()
    install(args.directory, kokoro=args.kokoro)
