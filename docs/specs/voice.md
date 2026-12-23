# Spec: voice access (next development phase)

Status: **planned, nothing implemented.** Starts after the owner has evaluated the typed-command build.
Decision record: ADR 0007. Sources: `docs/research/voice.md`.

## Goal

Hold a key, say "type Bob in the Name box and click Save", let go, and Updraft does it. Everything that works
today from the text box works by voice, with the same safety rules or stricter ones.

## Scope

In: push-to-talk, live transcript in the command bar, spoken task, spoken "stop", short spoken replies (optional).
Out for this phase: wake word, always-listening, voice approval of a review, voice resume, speaker identification,
acting while the user is still speaking.

## How it works

```text
 host                                   engine                         NVIDIA
 ----                                   ------                         ------
 hold hotkey / mic button
 sounddevice 16 kHz mono
 Silero VAD (on device)
        -- audio.start/chunk/stop -->   speech session
                                        streaming ASR  --------------> Riva ASR (gRPC)
        <-- transcript (partial) ----                  <--------------
 bar shows the words live
        <-- transcript (final) ------
 bar shows the final text
        -- text.input source=voice -->  planner -> safety gate
        <-- actions / confirm -------   (unchanged from today)
 executor, guard, review pill (unchanged)
        <-- tts.chunk (optional) ----   TTS
```

## Who owns what

| Part | Process | New code |
| --- | --- | --- |
| Mic capture, VAD, playback | host (VAD is a small on-device model, the one exception to "only engine calls models") | `host/updraft_host/audio/` |
| Speech to text, addressed-speech check, text to speech | engine | `engine/updraft/speech/` |
| Pause and Esc-Esc | guard | none; it never touches audio |

## Protocol v1 additions (all additive)

| Message | Direction | Fields |
| --- | --- | --- |
| `audio.start` | host -> engine | `stream_id`, `sample_rate` (16000), `language` |
| `audio.chunk` | host -> engine | `stream_id`, `seq`, `pcm16_b64` |
| `audio.stop` | host -> engine | `stream_id`, `reason` (`endpoint` / `mic_off` / `cancel`) |
| `transcript` | engine -> host | `stream_id`, `utterance_id`, `text`, `final`, `intent` (`task` / `stop` / `cancel` / `ignore` / null) |
| `tts.chunk` | engine -> host | `utterance_id`, `seq`, `sample_rate`, `pcm16_b64`, `last` |
| `tts.cancel` | host -> engine | `utterance_id` |
| `text.input` | host -> engine | gains `source`: `typed` (default) / `voice` |
| `user.interrupt` | host -> engine | gains `source`: `physical` (default) / `voice`. No new `kind`: an older peer must still understand the stop |

## Safety rules for voice

One rule drives the rest: **audio may take authority away from the agent, it may never grant any.**

| Invariant | Rule | Test to write first |
| --- | --- | --- |
| INV-1 | Speech onset (about 200 ms) while the agent is running sets the pause event on the host, without waiting for ASR | `test_inv1_voice_onset_pauses_a_running_task` |
| INV-2 | Voice never resumes. Today the controller and the engine both treat the text "continue" as resume; both must require `source == typed` | `test_inv2_voice_continue_does_not_resume` |
| INV-3 | Spoken "stop" is an extra stop. Esc-Esc and the Stop button keep working with the mic off, ASR down and no network | `test_inv3_stop_works_with_speech_backend_dead` |
| INV-5 | Voice can cancel a review. It can never approve one, including a bare "yes" or "confirm" | `test_inv5_spoken_confirm_does_nothing` |
| INV-7 | Today the gate lets a URL, address, path or amount through if it appears in the task text. **Voice tasks get no such exemption**, or a misheard or played-back value would approve itself | `test_inv7_voice_url_requires_review` |
| INV-7 | Audio heard while Updraft is speaking, plus 300 ms, is discarded | `test_inv7_own_tts_creates_no_task` |
| INV-9 | No audio on disk or in logs. gRPC errors are sanitised before display. Privacy mode uses local ASR only, with no silent cloud fallback | `test_inv9_no_audio_or_key_in_logs` |
| INV-10 | Audit mic on/off, voice stops, task source and intent. Not the transcript text | `test_inv10_voice_events_are_audited` |

## UX

- Default: hold the mic button or a hotkey to talk. The mic is closed at all other times, and the bar shows clearly when it is open.
- Partial words appear in the bar as they arrive and never overwrite something the user has already typed.
- First release: the final transcript fills the box and the user presses Enter. Auto-submit comes only after milestone 6 passes.
- Spoken replies are optional, short, and always shown as text too.

## Default stack

| Job | Choice | Fallback |
| --- | --- | --- |
| Speech to text, English | Nemotron ASR Streaming, hosted | faster-whisper `small` int8, local |
| Speech to text, Hindi / Tamil | Parakeet 1.1B RNNT Multilingual, language set explicitly | faster-whisper |
| Voice activity | Silero VAD 6.x, version pinned | push-to-talk release as the endpoint |
| Text to speech | Windows built-in voices | Magpie Multilingual (hosted), no Tamil |

## Latency

Targets, none measured yet. From key release to first action:

| Stage | Budget |
| --- | --- |
| Endpoint (key release) | 50-100 ms |
| Final transcript | 300-700 ms |
| Window snapshot, started while the user speaks | 0-200 ms |
| Planner, hosted NIM | 800-2500 ms |
| Gate and dispatch | 50-150 ms |
| **Total** | **about 1.2-3.7 s** |

Target a median under 2 s. The PRD's 1.5 s needs two more things: a rule-based fast path for short commands
("scroll down", "click Save") and a shorter settle delay than today's 800 ms. The planner is the biggest term.

## Milestones

Each one ships and is tested on its own.

| # | Milestone | Done when |
| --- | --- | --- |
| 0 | Spike: call hosted ASR from this PC with the existing key, with recordings in Indian English, Hindi and Tamil | Latency and word accuracy are written down; we know whether hosted or local is the default |
| 1 | Protocol messages | Round-trip tests pass and today's fixtures still decode |
| 2 | Mic capture + VAD | Recorded clips produce the right start and end points; a denied mic permission shows a clear message |
| 3 | ASR behind one interface, hosted and local | A recorded clip yields partials and exactly one final; cancel yields nothing afterwards |
| 4 | Dictation into the bar | Speaking fills the text box; no fixture ever starts a task by itself |
| 5 | Voice stop and barge-in | Speaking during a typing task halts it within a character; "continue" by voice does not resume |
| 6 | Hands-free submit | Command clips start tasks, video and background-speech clips do not, spoken "confirm" does nothing |
| 7 | Spoken replies (optional) | Replies play and can be cut off; Updraft's own voice never creates a task |

## Open questions

1. No NVIDIA hosted model lists `en-IN`. Milestone 0 decides whether accuracy is good enough.
2. The free hosted endpoints appear to be for evaluation only. Read the terms, including audio logging, before any release to users.
3. Users with motor impairments are a target audience and may not be able to click Confirm. A safe hands-free
   approval method needs its own design and ADR. Until then, reviews need a click or key press.
4. False barge-ins (a cough, a call, music) could make Drive mode annoying. Tune on recordings and consider a headset profile.
