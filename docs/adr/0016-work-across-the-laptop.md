# 0016. Work across the real laptop: own Chrome, open windows, email drafts

- Status: Accepted (2026-12-25) for what is built below, from the owner's request in chat. The two items under
  "Not decided" need their own yes.
- Extends ADR 0008 (Chrome) and ADR 0012. Sandboxing ([ADR 0014](0014-separation-of-authority.md)) is set aside by
  the owner.

## Context

The owner compared Updraft with Skydive and Freefall and called it basic: "open Chrome, go to a site, mail this
person" did not work, and it did not seem to notice what happened on screen. Checked in the code, the causes were:

| Cause | Effect |
|---|---|
| "Open Chrome" opened Updraft's own empty profile | No Gmail, no logins, nothing useful to click |
| The screen reader stopped 12 levels deep and at 150 controls | A web page's fields were invisible. On a test mail form: 0 of 4 found |
| One target app, no list of windows, no way to switch | Tasks over two apps stopped |
| The planner was never told what a step changed | It repeated steps or said "Done" |
| No wait, right click, hover, Esc or tab keys; 15 steps | Longer tasks ran out |

What the others do (read 2026-12-25). Freefall works in the user's normal browser, reports "no visible change" after
a step and stops when it goes in circles, but on Windows it cannot open or switch apps at all. Skydive reached
Windows on 2026-12-18; it watches live video, and pauses before sending or deleting. NVIDIA NOCA ties each action to
one look at the screen (Updraft does this since ADR 0013) and accepts "finished" only with evidence.

## Decision

1. `open_app chrome` opens the user's own Chrome, with an address if there is one. `browse` keeps its separate
   profile and stays the way to look things up.
2. Each look carries the other open windows; `switch_window` brings one to the front.
3. `compose_email` opens a filled-in Gmail or Outlook draft. Sending is always a separate click with a card.
4. After every step the planner is told what changed. The same step four times without effect ends the task.
5. The screen is read in one cached call, 60 levels deep, up to 250 controls, buttons and fields before text.
6. `right_click`, `hover`, `wait`, Esc, tab switching and browser keys. The limit is 40 steps.

## Safety impact

- **Looser:** an app the user names by its name opens without a card (it asked before). So does the home page of a
  site they name. A home page has no path or query, so it carries nothing out. Any other address asks.
- **Looser:** the agent works where the user is logged in. Sending, deleting, paying and submitting still ask.
- **Stricter:** once a task has worked in a browser, mail or chat window, commands, files, web look-ups, drafts and
  unusual apps ask first, because a page could have suggested them (INV-7).
- Windows of apps on the never list are not listed, and a title is sent only to tell two windows of one app apart.
- Known limits: clicks inside a page still go by the button's name, so a page that calls its Send button "Next" is
  not caught. Text in a page the user already had in front is not counted as outside text until the agent acts there.

## Privacy

What is on the page in front, mail included, is sent to the model as text. NVIDIA's API trial terms (version
2025-09-19, read by a research pass, not by a lawyer) do not allow personal or confidential data on the trial
service. For real mail, use a paid NVIDIA plan or a model on this PC.

## Not decided

1. Screenshots to a model ([ADR 0015](0015-sight.md)). They would reach apps that expose no controls. The trial
   terms above matter more for pictures than for text.
2. Several actions per turn. It is the main speed gain left, and it conflicts with INV-6.

Not built: dragging (a drop in the wrong place is hard to undo), alt+tab.
