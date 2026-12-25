# ADR 0017: Fewer stops, planned-ahead steps and redirecting

- Status: Accepted. The owner delegated these choices on 2026-12-25 ("I don't want decisions to be held upon
  because of me"). Three reviewers advised: an architect, a red team and an owner's advocate.
- Changes INV-6 (wording) and builds on ADR 0016.

## Decision

| Question | Choice |
|---|---|
| Several actions per model call | Yes, narrowly. The model may add up to 5 steps after a `type`: more typing, check boxes, and one other click as the last. The engine keeps them in a queue. |
| Enter without a card | Only in a browser, in its address bar or a box named "Search...", when the text is the user's own typed words, or the home page of a site they named, and nothing outside was read. |
| Open window reuse | Calculator only. Other apps can hold unsaved work. |
| Change a running task | Clicking the text box pauses the task. What is typed next adds to it. |
| Screenshots to a hosted model | No, not even as a setting. ADR 0015's design would not reach apps without listed controls, and the trial terms bar personal data. |

Also: Start menu entries beside `Programs` and Store apps can be opened, `list_folder` lists the newest 60 files,
long list rows are not judged by a message preview, and a card waits 30 s instead of 8 s.

## Safety

- Each planned-ahead step gets its own look, observation id, gate review and host check. The target is found again
  by type and name, which must be unique in both looks. The queue is dropped when a step is not ok, a control
  appears or disappears, the typed text is not in its box, the window changes, or the gate would ask.
- For Enter, the address bar is recognised by its place wholly above the page, never by its name. The host refuses if the
  text in the box changed since the look.
- A change to a running task keeps what was read, so outside text still counts as outside text (INV-7).

## Known limits

- A page can call a message box "Search". Enter there could send the user's own words, and nothing else.
- A long list row whose action word is not among its first words opens without a card, because it reads as a preview.
- Voice tasks still ask, because a transcript does not count as the user's typed words.
- Store apps on the never list are recognised by package name.
