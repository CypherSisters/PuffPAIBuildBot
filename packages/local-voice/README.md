# Voice

Talk to your bot and hear its answers, on this computer. Speech to text with Vosk, text to speech with Piper, both on the CPU (the graphics card stays free for the chat model). US English only. By Cypher Sisters, Apache-2.0.

## PuffPAI

**What it does.** Voice is a provider package (`kind: provider`, D190). It fills two Zone 2 slots, `zone2.speech-in` and `zone2.speech-out` (contract 1), with one small process of its own (`server.py`, on 127.0.0.1). The Core sends it audio and text on 127.0.0.1 and gets text and audio back; the window and the dashboard reach it only through the Core's own routes, `POST /v1/voice/hear` and `POST /v1/voice/say`. It has no tools for the brain and no page of its own.

**It is off until you turn it on.** Settings, Voice, Turn voice on (or the microphone button in the chat) raises its one Yes card. The card names what is downloaded, its size and every place it comes from. It is a raw reader (`reads: raw`: it hears what you say), so the card needs your PIN.

**What it downloads, once, while it installs** (through the Bridge, which must be open, to these places only):

| What | Size | From | License |
|---|---|---|---|
| The speech programs: `vosk` 0.3.44, `piper-tts` 1.8.0 and what they need (`requirements.txt`, every file pinned by sha256) | about 65 to 85 MB, depending on the computer | pypi.org, files.pythonhosted.org | Vosk: Apache-2.0. piper-tts: GPL-3.0-or-later (it carries espeak-ng). onnxruntime: MIT. numpy: BSD-3-Clause. The rest: MIT, Apache-2.0, BSD, MPL-2.0 |
| The speech to text model `vosk-model-small-en-us-0.15` | 41 MB | alphacephei.com | Apache-2.0 |
| The voice `en_US-ljspeech-medium` | 64 MB | huggingface.co, which sends it from us.aws.cdn.hf.co | MIT (rhasspy/piper-voices); the LJ Speech recordings are public domain |

The two model files are pinned by sha256 and size in `models.json`; a file that does not match is deleted and the install stops with one line. The voice's small settings file (`piper/en_US-ljspeech-medium.onnx.json`, MIT) ships in this folder. After the download, voice works with the internet off.

**What it keeps.** Nothing of what you say or hear: audio and text stay in memory for the one request and are never written to disk or logged. The models sit in its data folder (`<bot>\data\local-voice\models`) and are deleted with it when you remove Voice.

**At run time.** No Core token, no keys, no proxy (X13). Once its models load, the process refuses any outgoing connection. It answers the speech routes only for the Core: each call carries a key Steward gives it at start, and a call from a web page (an Origin header) or to another host name is refused.

**Setup steps.** None for you. Its setup makes its own Python (`.venv`), installs `build-requirements.txt` (`setuptools`, to build `srt`, which has no wheel) and then `requirements.txt`, both with `--require-hashes`, the second with `--no-build-isolation` so pip fetches nothing unpinned to build `srt`, then runs `fetch_models.py`.

**Not built.** A wake word, always listening, other languages, and voice on the kiosk or a phone.
