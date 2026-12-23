# 0007. Voice access as the next phase: push-to-talk, hosted streaming ASR, voice never approves

- Status: Accepted and amended (2026-12-16). The owner approved push-to-talk, on the NVIDIA key they already pay for
  and with no other paid service. What was built differs from the first proposal in the ways listed under
  "As built".
- Spec: `docs/specs/voice.md`. Research: `docs/research/voice.md`.

## Context

Voice is the main way people are expected to use Updraft (PRD: live screen + voice, motor-impaired users). The
typed path now works end to end, and the roadmap had voice spread over phases 4 and 5. A voice channel adds a new
risk: anything audible in the room, including a video or Updraft's own speech, reaches the microphone.

## Options

1. **Push-to-talk, streaming ASR in the engine, transcript into the existing text-task path.**
2. Wake word and always-on listening. More hands-free, but false triggers can start real clicks and typing, and the
   openWakeWord pretrained models are non-commercial.
3. A speech-to-speech realtime model that plans and calls tools itself. Lowest latency on paper, but paid, tied to
   one provider, and it would put a model between the user's voice and the safety gate.

## Decision

Option 1.

- The mic is open only while the user holds the button or hotkey.
- Host captures audio and runs VAD; engine does speech to text and text to speech (keeps ADR 0004's split, with
  on-device VAD as the one exception to "only engine calls models").
- NVIDIA hosted streaming ASR by default (ADR 0005), local faster-whisper as fallback and for privacy mode.
- A spoken task is marked `source: voice` and goes through the same planner, safety gate, executor and guard.
- Audio can stop or cancel. It cannot resume a paused agent or approve a review, and it gets none of the
  "the user typed this value themselves" exemptions in the safety gate.

## Consequences

- Safety: no invariant is relaxed. INV-2, INV-5 and INV-7 get voice-specific tests before the feature code.
- Latency: estimated 1.2-3.7 s from key release to first action, above the PRD's 1.5 s target until a rule-based
  fast path exists. To be measured in milestone 0.
- Roadmap: voice moves ahead of the rest of phases 4 and 5 (tray, onboarding, installer).
- Fully hands-free use is not delivered by this decision. Hands-free approval needs a later ADR.

## As built (2026-12-16)

- Hotkey `Ctrl+Alt+U` (`Ctrl+Alt+Space` was already taken on the owner's PC): hold to talk, tap to type. The bar's
  Mic button also works. Closing the bar leaves Updraft in the tray.
- The recording is sent whole on release to NVIDIA-hosted Whisper large v3, with NVIDIA-hosted Parakeet 1.1B
  multilingual as the fallback. Short commands do not need streaming ASR or on-device VAD; a length and loudness
  check is enough while a key marks the start and end.
- Measured from the owner's PC with synthetic Indian-English clips: 0.3-0.4 s median per model call on a warm
  connection, about 2 s from key release to text in the running app. Hindi worked in one synthetic test. Tamil is
  untested.
- Not built: local faster-whisper fallback, spoken replies, wake word.
- Audio leaves the PC (to NVIDIA) while this is on. It is not written to disk, and transcripts are not logged.
