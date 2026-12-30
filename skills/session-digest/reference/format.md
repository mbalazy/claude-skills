# The end-of-work answer: one format, three users

The ONLY definition of what the user reads when work ends. Three procedures
produce it and none of them carries its own copy:

| Who | When |
|---|---|
| `session-digest` | on demand, about this session or another one - a background agent; light unless asked for `full` |
| `solo` (Step Z, `--digest`) | closing a shift - the chat answer, inline; the cockpit report file keeps its own contract (`solo/prompts/report.md`) |
| `taking-over` (`digest`) | the final report when the user comes back, inline |

solo and taking-over always produce the full answer. Light (on demand only)
writes no `phone-plan.md`, runs no verifier, and differs from full in two
places: the line under `Od Ciebie` and the `digest.md` section 4.

`--digest` / `digest` is hardcoded ON in solo and taking-over for now; the
flag exists so the user can make it selective later.

Change this file and all three change. The user's own CLAUDE.md report rules
apply on top and win on conflict (language, first line, dashes, naming).

## The one rule

**Organise by what the reader does with it, never by how the work ran.** The
reader asks: what is the answer to what I (or someone) asked, what changed
since I last looked, what must I decide, what must I check by hand, what is
left behind. Runs, sessions, trackers, passes, agents and ports are how the
work ran - they go to the bottom, in three lines.

Failure this file exists for (an orchestrator session over three overnight
runs, 40+ md files, 100k+ words): the end report followed every form rule
and was still unreadable - organised per run, the answer to one question
spread over four layers of findings, one conclusion reversed between the
morning sync and the final report without a word, and every detail behind
"read findings.md in 14 folders".

## Outputs

| Output | What | Size |
|---|---|---|
| chat answer | `Od Ciebie`, the groups `Zrobione` / `Do decyzji` / `Uwaga`, TL;DR last ("Chat answer" below) | at most 400 words |
| `digest.md` | the sections 1-6 below, each claim with its source (`path` + heading), the earlier versions, the file map | no limit |
| `phone-plan.md` | every check that needs a human with a device, merged into one session | no limit; only when there are such checks; full mode only |

`digest.md` goes to the output directory next to the evidence:
`<project evidence root>/digest-<YYYY-MM-DD>-<session-name>/` - for a pm
project `~/.claude/pm/<slug>/.shift/evidence/`; without one
`~/.claude/session-digest/` (`scripts/inventory.py` prints the suggestion).
A re-run writes a new `digest.md`; the previous one is moved to `previous/`.
`phone-plan.md` goes to the same directory only when the feature has no plan
yet. An existing plan, from this digest or an older one, is extended where it
lies and never moved ("One current plan per feature" below).
The inventory and the ledger the digest was built from stay in `work/` next
to them (`S<n>` in the digest = message n of `work/shown-messages.md`).

## Chat answer

What the user reads in chat: **at most 400 words, the whole message**. It
carries the same answers as `digest.md`, cut down to what the user acts on,
and adds nothing.

Two failures this shape exists for (2026-12-29). A final report of about
1000 words: nine state bullets, three paragraphs of commands and their
output, a whole manual-test script, the ask said three times. And the table
this section used to hold: 657 words, eleven rows with long cells that a
terminal cannot lay out, six decisions each written twice (in `Od Ciebie` and
in a row), rows for things nobody acts on (a remembered abbreviation, which
skills were used). Both followed every rule of form: each rule said what to
put in and none said how much. A 150-word version was then too thin, so the
limit is 400.

```
Od Ciebie: (1) <one action naming its object>; (2) decyzja <name>; ... | Od Ciebie: nic
<light only: the "Wersja light" line from section 1 below>

Zrobione
- <task or question, named by what it does>: <state now in plain words>. <where it was seen: which device / tests / code only>.

Do decyzji
- <the decision: what is open and why, one or two sentences>
  A (rekomendacja): <option, what happens>
  B: <option, what happens>

Uwaga
- <what was NOT checked on the final version of the code>
- <what was delivered only in part>
- <an old defect the user will run into during their own checks, left alone>
- Nie sprawdzone: <the rest, as a list of names>

<only when something the user was shown earlier reversed: "Zmiana: <what> - wcześniej X, teraz Y.">
Nic nie wyszło na zewnątrz: <bez pusha, PR-a, ...> | Wyszło: <what, where>. <side effects on shared data or devices, if any>
Pełny raport: <full path to digest.md>

TL;DR: <two sentences: the state, and the user's next step>
```

- **Count the words before printing.** Over 400: cut from `Zrobione` first -
  items that went as planned collapse into one line of names - never from
  `Do decyzji` or `Uwaga`.
- **A line stays only when it needs the user's action or changes what they
  know or were promised.** Do not judge "is this important" - the author
  rates what cost work as important, and that is how a window-manager rule
  got a bullet while "the full test list ran on the version before the last
  commit" sat inside a paragraph of commands. Apply the test.
- `Uwaga` answers two fixed questions every time: what was not checked on
  the final version, and what was delivered only in part. Then old defects
  the user will meet while checking.
- **A decision is written once.** `Od Ciebie` names it ("decyzja 2"),
  `Do decyzji` carries the options and the recommendation. Five or more
  decisions: the user's own rule about a click page applies; the group then
  holds one line per decision.
- One bullet per task or question the session was GIVEN (section 1 below
  decides which), at most two lines. A branch is named in its task's bullet
  only when the user needs it to act.
- Manual device checks are one `Od Ciebie` item: what they settle, the path to
  `phone-plan.md`, and the words `napisz "test", poprowadzę Cię`. The report
  carries no steps; on "test" the session leads them in chat ("Leading the
  check" below), the user never opens the file. Light has no merged plan: the
  item names the newest steps file of the topic, the rest stays the same.
- **Never in chat:** commit hashes, commands and their output, counts from
  reviewers and verifiers, which skills or agents were used, things the
  session memorised, and the logistics of the environment (ports, addresses,
  servers, caches, what must be switched on). They live in `digest.md`.
- A group with nothing in it is left out. No table, no `Plan działania`, no
  `Przebieg:`, no list of decisions taken for the user, no file map.
- `TL;DR` is LAST, always, and stands on its own: no references to the
  groups above.

## `digest.md` body - sections, in this order

The Polish headings and field labels are literal. A section with nothing in
it is left out, except section 2.

**First line:** `Od Ciebie:` and a numbered list of what the user has to do,
each one action naming its object (decide X, test Y, answer Z) - or
`Od Ciebie: nic`.

Light only, the line right after the list:
`Wersja light: bez weryfikacji i bez planu telefonu. Pełna: /session-digest full <session>`
(the session as the user can type it - its name, else its uuid).

### `## 1. Pytania i zadania, z którymi weszliśmy`

One block per question or task the session was GIVEN - taken from what the
user typed and from the sources they handed over (a person's message, a
ticket's criteria), never from the names of the tasks the session created for
itself. Group by who asked; a ticket's criteria are one block with a table.

```
▸ <who asked>: "<their question, quoted, shortened>"
  Odpowiedź: <one or two sentences, the answer as it stands NOW>
  Pewność: <label, see below>
  Haczyki: <what the answer does not say on its own; 0-3 bullets>
  Co z tym: <blocks X / tell Y / nothing to do>
  Otwarte: <what is still unknown and what would settle it>
```

For a task (build, fix): `Odpowiedź:` is what now works on which screen, in
the user's words. For criteria: a table `Kryterium | Wynik | Pewność`, one
row each, footnotes under it.

### `## 2. Zmieniło się w trakcie`

Mandatory. Every claim the session SHOWED the user earlier (a sync, an
interim report, an answer) that the final state contradicts or narrows:

```
- <topic>. Wcześniej (<hh:mm>): <what was said>. Teraz: <what holds>. Dlaczego: <one sentence>.
```

Only reversals that change an answer or a decision; corrected wording is not
a reversal. Nothing reversed: `Nic się nie odwróciło.`

### `## 3. Decyzje dla Ciebie`

One block per decision the user has to make:

```
▸ <the decision, as a question>
  O co chodzi: <what the thing does / fixes, one sentence>
  Haczyk: <side effect or risk, one sentence>
  A) <option> - <what happens, what it costs>
  B) <option> - <what happens, what it costs>
  Domyślnie: <what happens if the user does nothing>
  Rekomendacja: <one option + one reason>
```

### `## 4. Do sprawdzenia ręcznie`

Only the summary; the steps live in `phone-plan.md` and the session leads the
user through them in chat after the word "test".

```
Setup raz: <build / install / account, one line>
| Blok | Temat | Kroków | Rozstrzyga |
Plik: <full path to phone-plan.md>
Start: napisz "test", poprowadzę Cię krok po kroku
```

Light: no plan was merged, so the section points at where the steps are -
the NEWEST file per topic, never a superseded one:

```
| Temat | Plik | Nagłówek | Rozstrzyga |
Plan telefonu w jednym pliku: /session-digest full <session>
```

### `## 5. Kod`

`| Gałąź | Co na niej | Na origin? | Dalej |` - one row per branch the work
left; "Dalej" names who does what next (PR, cherry-pick, throw away).

### `## 6. Sprzątanie`

Every side effect on shared data or devices (test accounts, records left on
a dev backend, devices and dev servers left running), each with "zostawione,
usuń jeśli przeszkadza" or what was cleaned.

### `## Na dole`

- `Przebieg:` at most three lines - what ran, when, how it ended.
- `Decyzje podjęte za Ciebie:` only the ones that change how a result reads
  (e.g. "checked on a tablet simulator because the phone simulator lacks the
  feature, so the phone look is untested"), each "wybrane / odrzucone /
  dlaczego" in one line. Execution logistics (ordering, ports, worktrees)
  stay out.
- `Pliki:` the full paths of the files written (`digest.md`, and
  `phone-plan.md` in full mode).

### `**TL;DR:**`

LAST, always, in light and full, even when the answer is short: 2-4 full
sentences, no bullets - what got done, what did not and why, and the single
next action expected from the user. It is what a skimming reader reads
first, so it stands entirely on its own: no references to the sections
above ("patrz sekcja 3"), no question numbers. The rule taking-over's old
report had; the user asked for it back on 2026-11-22.

## Confidence labels (closed set)

Every answer in `digest.md` and every table row there carries exactly one, in the
user's language (the chat answer says where a thing was seen in plain words):

| Label | Means |
|---|---|
| `widziane: <where>` | seen running - name the place: phone, simulator of <device>, browser, dev backend |
| `kod` | read in the code, not run |
| `dokumentacja: <source>` | stated by the vendor's or the project's documentation |
| `opinia` | judgement without a source |
| `niesprawdzone` | not established; `Otwarte:` names what would settle it |

An answer built from several gets the WEAKEST one in its headline; the rest
go to `digest.md`. A simulator result about something only a device can
show (suspension, biometrics, real sensors, real network) is `widziane:
simulator` and carries the device gap in `Otwarte:`.

## Writing rules

- **Every fact says what it means.** "X happens" alone is a defect; add
  whether it blocks, who should hear it, or that nothing follows.
- **Current state only, no layers.** When findings were redone (a second
  pass, an acceptance, a fix-up), the newest version wins and the chat answer
  shows only it; the history lives in section 2 (if it was shown to the user)
  and in `digest.md`.
- **No session vocabulary in the chat answer and sections 1-4:** run, pass, sub, tracker,
  acceptance, gate, agent, worker, shift, compaction, CONFIRMED / REFUTED /
  UNVERIFIED, question numbers (Q3, M8), ports, worktrees. Name the thing,
  not the bookkeeping.
- **No pointers instead of content.** "See findings.md" never replaces an
  answer; `Pełne:` paths belong in `digest.md`; the chat names only
  `digest.md` (and `phone-plan.md` in its row).
- **Identifiers carry a name on first use**, copied from the source (the
  ticket summary, the branch's purpose).
- **Each bullet stands alone**: no "as above", no "see earlier message".
- Short sentences, one fact each.

## `digest.md`

The body sections above (1-6, `Na dole`, TL;DR), expanded, plus:

- per block in section 1: `Źródła:` - each claim with `path` + heading of the
  NEWEST file that holds it, and the superseded files it replaces;
- the earlier versions of each answer with times, also those never shown to
  the user;
- under section 5, the commits per branch (hash + subject);
- `## Wszystkie decyzje` - every fork the session took on its own, from its
  decision log or state file: `| Wybrane | Odrzucone | Dlaczego |`, logistics
  included;
- `## Mapa plików` - every md file of the session in three groups: current
  (holds an answer), superseded (an older version of a current file), backstage
  (logistics, briefs, decision logs) - one line each with what it holds.

**Light writes only the first and third bullet** (`Źródła:` per block, the
commits per branch): no earlier versions, no `## Wszystkie decyzje`, no
`## Mapa plików` - the archive, not the answer, and `/session-digest full`
writes it. The chat answer is the same in both modes; its "Zmiana" line still comes
from the earlier versions the ledger collected, they are just not copied
into the file. The extraction is never cut: a later pass often covers only
the gaps of an earlier one, so reading only the newest file per topic gives
incomplete answers and misses reversals between files.

## `phone-plan.md`

One sitting with the device, merged from every current source; superseded
files are never copied.

```
# Do sprawdzenia ręcznie: <topic> (<date>)

Na czym: <device, OS, build to install>. Czas: ~<minutes>.

## Przygotowanie (raz)
1. ...

## Blok 1: <topic> - rozstrzyga: <the open question it settles>
1. <one action>. Oczekiwane: <what should be seen>.
...
Zapisz: <what to note down for the answer>.

## Po wszystkim
- <cleanup on the device / account>
```

- Setup steps appear once, in `Przygotowanie`; blocks never repeat them.
- Every step is one action plus its expected result, written in full - no
  back-references, no "as in block 1".
- Order the blocks to avoid reinstalls and relogins; a block that needs a
  different build says so in its first line.
- Each block names the question it settles; a step that settles nothing is
  cut.
- **One current plan per feature.** Before writing, look for a `phone-plan.md`
  of the same feature under the project's evidence root. Found: extend that
  file in place (new blocks added, superseded ones replaced, settled ones
  dropped) and name its path in the answer; do not write a second plan.

### Leading the check

The plan is the record and the source, not reading for the user. When they
write "test":

- One step per message: one action and its expected result. Then wait.
- The user answers with one word, or the session reads the device log itself
  when the log can tell. The session stays blocked meanwhile, that is fine.
- Write every result at once to `phone-plan-results.md` next to the plan:
  block, step, seen, date, build.
- At the end, close from that file the "not checked on the device" items of
  the report (`Uwaga`, `Otwarte:`, the labels in `digest.md`), and say what
  stays open.
