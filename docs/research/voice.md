# Research notes: voice control for Updraft (2026-12-16)

Desk research by a research subagent for `docs/specs/voice.md`. No endpoint was called and nothing was benchmarked.
Links marked (second-hand) were search results or summaries, not read in full. Re-check before relying on them.

## Comparable products

- OpenAI Skydive, launched 2026-12-14: voice or text, redirect mid-task, moving the mouse hands control back, Esc
  twice ends it, Mac first with Windows announced.
  [announcement](https://community.openai.com/t/meet-skydive-use-your-computer-at-the-speed-of-thought/1431315),
  [TechCrunch](https://techcrunch.com/2026/12/14/openais-skydive-offers-high-speed-voice-controlled-computer-use/)
- Windows Voice Access: offline, listening / sleep / off states, live transcript and the action taken.
  [Microsoft](https://support.microsoft.com/en-us/topic/get-started-with-voice-access-bd2aa2dc-46c2-486c-93ae-3d75f7d053a4)
- Open source to look at (second-hand): [Baal-B/voice-agent](https://github.com/Baal-B/voice-agent),
  [jarvis-agent](https://github.com/madonchik123/jarvis-agent).

## Speech to text

| Option | Notes | Source |
| --- | --- | --- |
| Nemotron ASR Streaming (English), hosted | NVCF function `bb0837de-8c7b-481f-9ec8-ef5663e9c1fa` on `grpc.nvcf.nvidia.com:443` | [NVIDIA blueprint](https://raw.githubusercontent.com/NVIDIA-AI-Blueprints/nemotron-voice-agent/main/services.yaml) |
| Parakeet 1.1B RNNT Multilingual, hosted | NVCF function `71203149-d3b7-4460-8231-1be2543a1fca`; hi-IN and ta-IN in the support matrix, hosted Tamil profile unverified | [support matrix](https://docs.nvidia.com/nim/speech/latest/reference/support-matrix/asr.html) |
| Nemotron 3.5 ASR 0.6B weights | Streaming, Hindi yes, Tamil no | [model card](https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b) |
| faster-whisper `small` int8, local | MIT, CPU capable, slower on a laptop | [repo](https://github.com/SYSTRAN/faster-whisper) |
| OpenAI Realtime | Paid per audio token | [docs](https://developers.openai.com/api/docs/models/gpt-realtime-2.1) |

No NVIDIA model in the support matrix lists `en-IN`, and no benchmark for Hinglish or Tanglish was found. The free
build.nvidia.com endpoints are reported as evaluation-only at about 40 requests per minute
([second-hand](https://aliteq.com/nvidia-build-free-hosted-models)).

## Voice activity, echo, wake word

- Silero VAD 6.x: MIT, under 1 ms per chunk on CPU. Pin the version.
  [repo](https://github.com/snakers4/silero-vad)
- Echo cancellation: Windows 11 22H2+ has
  [IAcousticEchoCancellationControl](https://learn.microsoft.com/en-us/windows/win32/api/audioclient/nn-audioclient-iacousticechocancellationcontrol),
  but it depends on the audio device. Muting capture during playback is the dependable first version.
- openWakeWord: Apache-2.0 code, **pretrained models are CC BY-NC-SA 4.0**.
  [README](https://github.com/dscripka/openWakeWord)
- Porcupine: needs a Picovoice AccessKey. [README](https://github.com/Picovoice/porcupine)

## Text to speech

- Magpie Multilingual, hosted: NVCF function `877104f7-e885-42b9-8de8-f6e4c6303969`, includes Hindi, no Tamil.
  [docs](https://github.com/NVIDIA-AI-Blueprints/nemotron-voice-agent/blob/main/docs/how-to/configure-tts.md)
- Kokoro, local: Hindi voices exist, no Tamil. [voices](https://huggingface.co/hexgrad/Kokoro-82M/raw/main/VOICES.md)
- Piper: maintained fork is GPL-3.0. [repo](https://github.com/OHF-Voice/piper1-gpl)
- Windows built-in voices: offline and free; voices and latency not yet checked on this PC.

## Safety points

- Other people, videos and ads can speak commands. A wake word is not authentication; inaudible commands have
  worked on commercial assistants ([DolphinAttack](https://arxiv.org/abs/1708.09537)). Hence push-to-talk.
- Speech recognition is not reliable enough to be the kill switch. It can be an extra stop only.
- A misheard "yes" must never approve a destructive action.
- Loopback or app audio is untrusted data, the same as text on the screen (INV-7).
