# Protocol v1 (host <-> engine)

Transport: WebSocket on `ws://127.0.0.1:<port>/v1`, header `Authorization: Bearer <launch token>`.
Text messages are JSON envelopes; frames are binary messages. Field names are `snake_case`.
Rules: additive changes only within v1; the only code definition is `shared/updraft_protocol/messages.py`;
fixtures in `fixtures/`; round-trip tests in `shared/tests/`.

## Envelope

```json
{ "type": "action.result", "id": "01JF8Z5Q7K2M", "ts": 1765801234567, "data": { } }
```

| Field | Type | Notes |
| --- | --- | --- |
| `type` | string | dotted lowercase message type |
| `id` | string | ULID; replies reference it in `data.ref` |
| `ts` | int | session clock, ms since session start (both sides) |
| `data` | object | message body |

## Host -> engine

| Type | When | Key fields |
| --- | --- | --- |
| `session.start` | Bar opened | `session_id`, `mode` (`watch`/`background`/`drive`), `settings` (action_speed, cursor_speed, custom_instructions, privacy_level), `displays[]` (id, bounds, dpi_scale), `target_app?` |
| `frame` | Before each binary frame | `frame_id`, `display_id`, `crop?` {x,y,w,h}, `scale`, `encoding`, `dirty_ratio`, `redacted_regions[]` |
| `uia.snapshot` | On change or request | `window` {hwnd, title, process}, `elements[]` {eid, type, name, value?, bounds, enabled, focused, patterns[]} (no `IsPassword` values) |
| `uia.event` | Watched UIA event fires | `kind` (focus/structure/property/window_opened/busy_cleared), `eid?`, `detail` |
| `audio.chunk` | While listening | `seq`, `pcm16_b64` (16 kHz mono) or binary companion message |
| `text.input` | User types | `text` |
| `action.result` | After executing a command | `ref`, `status` (`ok`/`precondition_failed`/`blocked`/`error`), `changed[]`, `error?`, `clocks` {dispatch_ms, app_ms} |
| `user.interrupt` | Physical input, Esc x2, Stop | `kind` (`mouse`/`keyboard`/`esc_esc`/`stop_button`/`hotkey`), `state` (`paused`/`stopped`) |
| `user.resume` | User says continue / presses Resume | - |
| `confirm.reply` | Review pill answered | `ref`, `decision` (`approve`/`cancel`/`timeout`) |
| `settings.update` | Settings changed | partial `settings` |

## Engine -> host

| Type | When | Key fields |
| --- | --- | --- |
| `actions` | Planner lines ready | `batch_id`, `commands[]` {cid, kind, args, target?, precondition?, reversibility (`R0`/`R1`/`R2`), origin_tags[], verdict} |
| `confirm.request` | Gate says confirm | `ref` (cid), `summary`, `details`, `countdown_s` (default 5) |
| `draw` | Overlay annotation | `shapes[]` {kind (cursor/circle/arrow/rect/label/score), coords, text?, ttl_ms}, `teach?` |
| `say` | Spoken or shown reply | `text`, `speak` (bool), `own` (bool, default false: the engine's own words, not a model answer) |
| `uia.query` | Engine needs detail | `selector` or `eid`, `depth` |
| `watch.register` | Trigger-gate condition | `wid`, `predicate` {kind (uia_event/pixel_change/window_title), args}, `timeout_ms` |
| `state` | Session state changes | `state` (Idle/Listening/Planning/Acting/Verifying/Paused/Confirming/Done), `task?`, `failed?` (with Done: the engine gave the task up) |
| `usage` | Periodically | `tokens_in`, `tokens_out`, `cost_estimate`, `budget_used_pct` |
| `error` | Recoverable or fatal error | `code`, `message`, `fatal` |

## Command kinds (`actions.commands[].kind`)

`click`, `double_click`, `right_click`, `type`, `press` (key combo), `scroll`, `drag`, `focus_window`,
`invoke` (UIA), `set_value` (UIA), `toggle` (UIA), `select` (UIA), `expand` (UIA), `wait_for`, `done`.

## Invariants on the wire

- The host executes no command while `Local\UpdraftPause` is set or the session is stopped (INV-2), whatever arrives.
- A command with `verdict: "confirm"` executes only after `confirm.reply` approve with matching `ref` (INV-5).
- No message carries secrets, password text or unmasked never-capture pixels (INV-8, INV-9).


## Additions for tool actions (2026-12-16, ADR 0008)

Additive within v1. `actions.commands[].kind` gains `shell {command}`, `write_file {path, content}`,
`make_folder {path}`, `open_app {app, path}` and `browse {query | url}`. `action.result` gains an optional `output`
string (what the tool printed or read; untrusted data for the planner). A command with `verdict: "deny"` may be sent
so the host can audit it; the host never runs it. A `uia.snapshot` with `window.hwnd = 0` and no elements means no
app is bound for clicking.

## Additions for push-to-talk (2026-12-16, ADR 0007)

| Message | Direction | Fields |
| --- | --- | --- |
| `audio.utterance` | host -> engine | `utterance_id`, `pcm16_b64` (one whole recording, 16-bit mono), `sample_rate` (default 16000) |
| `transcript` | engine -> host | `utterance_id`, `text`, `error` (safe to show, or null). Exactly one per utterance |

`text.input` gains `source`: `typed` (default) or `voice`. A `voice` task never resumes a paused task, and its text
does not count as user-typed for any safety rule, in the engine and again in the host. `audio.chunk` stays reserved
for streaming ASR and is not sent.

### Additive: `system_info` (2026-12-16)

`actions.commands[].kind` gains `system_info {topic}` where `topic` is `performance` or `storage`. A read-only report
about the laptop, produced by the host from a fixed script or a folder scan; the model supplies nothing but the topic.
Verdict `allow` (R0), or `confirm` once the task is tainted. Its `action.result.output` is untrusted, like any tool output.

## Additions for observation binding (2026-12-21, ADR 0013 S3)

Additive within v1.

- `uia.snapshot` gains `id` (string): the host's name for this one look at the screen, new every time.
- `actions.commands[]` gains `observation` (string, default empty): the `id` of the snapshot the command was planned
  from. The engine copies it from the snapshot; anything the model writes there is ignored.
- The host runs a command on a control (`click`, `double_click`, `type`, `press`, `scroll`) only if `observation` is
  the latest snapshot's `id` and the window and target (for `press`, the keyboard focus) still match it, checked at
  dispatch, after any Confirm card. Otherwise it answers `action.result` `precondition_failed` with the reason and
  sends a new `uia.snapshot`.
- One snapshot is good for one command: a second command with the same `observation` is ignored (a `deny` report does
  not count).

## Additions for no replay (2026-12-21, ADR 0013 S4)

Additive within v1.

- `uia.snapshot` gains `unsure` (list of strings, default empty): steps the host sent that may or may not have
  happened (stopped, cut off, or no result before a restart). The planner is told to look before doing one
  again. The strings hold control names, which are untrusted data (INV-7), and never typed text.
- `action.result.error` starts with `unfinished: ` when a step was cut off after it started (time, output or
  disk limit). The status stays `precondition_failed`.

## Additions for working across the laptop (2026-12-25, ADR 0016)

Additive within v1.

- `uia.snapshot` gains `windows` (list, default empty): the other open windows the agent may switch to, each
  `{wid, hwnd, process, title}`. `title` is filled only when one app has several windows. Untrusted data (INV-7).
- `actions.commands[].kind` gains:
  - `switch_window` (target: a `wid` of the latest snapshot): bring that window to the front and work in it.
  - `right_click` and `hover` (target: an element), bound to the snapshot like `click`.
  - `wait {seconds}` (1 to 10).
  - `list_folder {path, match}`: the newest 60 names in one folder, with sizes and dates. Marks the task as having
    read outside text.
  - `compose_email {service: gmail | outlook, to, subject, body}`: opens a filled-in draft page in the user's own
    Chrome. It never sends.
- `open_app` with `app: chrome` takes an http(s) address as `path` and opens it in the user's own Chrome.
- `press` accepts `escape`, `ctrl+tab`, `ctrl+shift+tab`, and in a browser `ctrl+t`, `ctrl+l`, `ctrl+f`.

## Additions for drag and drop (2026-12-28)

Additive within v1.

- `actions.commands[].kind` `drag {to}`: `target` is the element dragged, `args.to` the element it is dropped on, both
  from the snapshot named by `observation`. The host re-checks both ends at dispatch. Verdict is always `confirm`, or
  `deny` (an end missing or disabled, both the same, or a terminal or Updraft's own folder at either end).
- The host never leaves the button down: a drag that is cut off is released, also while paused. One cut off for a
  reason other than a pause is first cancelled with Esc (only if the target app is in front). After a pause no key
  is sent, so the item drops where the pointer is.


## Additions for finding files (2026-12-30)

Additive within v1. `actions.commands[].kind` gains `find_files {name, kind, days}`: files and folders in the user's
Desktop, Documents, Downloads and Pictures whose name has every word of `name`; `kind` is empty or one of
`document`, `pdf`, `spreadsheet`, `presentation`, `image`, `video`, `audio`, `archive`, `folder`; `days` is 0 (any
age) or how far back. Names, sizes and dates only; links are not followed. Verdict `allow` (R0), or `confirm` once
the task is tainted. Its `action.result.output` is outside text and marks the task (INV-7).

`system_info.topic` also takes `network` (2026-12-30): a fixed script reporting the connection type and link speed,
Wi-Fi signal and band, whether a VPN is up, and the time to reach the router, 1.1.1.1 and name lookup. No Wi-Fi name
or key, hardware address or IP address.
