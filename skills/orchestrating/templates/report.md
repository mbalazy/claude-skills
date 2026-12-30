# Report templates

The shapes below are in Polish, the author's working language. Keep the
shape (what each line carries) and write in the language the user writes in.
Rules for reports in the user's own instructions apply on top. Short
sentences, one fact each. State, not history. Every identifier gets a name on
first use. File names carry their directory. No tracker vocabulary, no
follow-up proposals, nothing the user did not ask for.

Every shape below starts with the opening words as plain text: no bold, no
heading above it, no variant wording. They are "Od Ciebie:" in Polish, its
one translation ("From you:") in another language, fixed in the plan message
and kept for the run; opening words named by the user's own instructions win.

The "Granice:" line of shape 1 restates the run's boundaries sentence (the
default, or the user's own wording) from the user's side.

## 1. The plan (Step 1, then wait for "go")

```text
Od Ciebie: odpowiedzi na pytania poniżej i "go" (samo "go" = biorę domyślne).

Plan:
- A: <kawałek> -> agent <rola>; sprawdzę: <check artifact>
- B: <kawałek> -> agent <rola>; sprawdzę: <...>
- Równolegle: <A i B, bo nie dzielą plików> | Po kolei: <B po A, bo oba zmieniają <plik>>
- Czas: <szacunek długiego kawałka i co go wydłuża>
- Recenzja: <świeży recenzent po każdym kawałku z kodem; limit 2 rund, potem: <wyjście>>

Pytania (tylko Ty znasz odpowiedź):
1. <pytanie> - domyślnie: <co przyjmę>
2. ...

Możesz zrobić już teraz: <kroki tylko dla człowieka, dokładnie co i gdzie> | nic

Granice: push, PR, merge do bazy, wiadomości do ludzi i zmiany w zewnętrznych systemach tylko za Twoją osobną zgodą.
```

## 2. Step report (after every verified step)

```text
Od Ciebie: <co dokładnie zrobić, gdzie> | Od Ciebie: nic

- <kawałek>: <stan teraz>. Sprawdziłem sam: `<komenda>` -> <pozytywny ślad, np. "14 passed">.
- <rozjazd między raportem agenta a moim sprawdzeniem, jeśli jest: co twierdził, co widzę, co z tym robię>
- Dalej: <następny krok i kto go robi; szacowany czas, jeśli długi>
```

At most two lines per item. If the agent's claim failed the check, say so
plainly: "agent zgłosił X, moje sprawdzenie pokazuje Y".

While an agent still works in the background and the turn ends, one line of
the same kind: `Od Ciebie: nic. <agent> robi <co>, około <ile>; potem <krok>.`

## 3. Stopped at a human gate

```text
Od Ciebie: <dokładny krok: co kliknąć / wpisać / dostarczyć i gdzie>. Potem napisz "<słowo>", wznowię.

- Zatrzymane: <kawałek> na <przeszkoda>. Agent spróbował raz i stanął, nic nie czeka w pętli.
- W toku bez Ciebie: <kawałki, które idą dalej> | nic
- Po Twoim kroku: <co się stanie i ile potrwa>
```

## 4. Drop-in question ("na co czekamy?", "co się dzieje?")

Check the state with a tool first. Then five lines, from scratch:

```text
Od Ciebie: <krok> | Od Ciebie: nic
Cel: <o co chodzi w całej pracy, jedno zdanie>
Zrobione i sprawdzone: <kawałki, po jednym haśle>
W toku / czekamy na: <co, kto, od kiedy, ile jeszcze> (sprawdzone teraz: <komenda -> wynik>)
Potem: <następny krok>
```

## 5. Review limit hit (second round, defects in the same place again)

```text
Od Ciebie: decyzja - <A: uproszczenie> czy <B: wyjście>.

- <kawałek>: dwie rundy recenzji, obie znalazły błędy w <miejsce> (<n> i <m>). Kolejna łatka tego nie zamknie.
- A: <konkretny prostszy projekt, co odpada, co zostaje> - nowa runda recenzji od zera.
- B: <wyjście ustalone na starcie: porzucić / zaparkować>; zostaje: <stan gałęzi>.
- Rekomendacja: <A|B>, bo <jedno zdanie>.
```

## 6. Final report (the user reads only this one; at most 400 words)

```text
Od Ciebie: (1) <krok, nazwany>; (2) decyzja <nazwa>; (3) zgoda na push/PR, jeśli praca ma wyjść | Od Ciebie: nic

Zrobione
- <kawałek, nazwany tym, co robi>: <stan teraz>. <gdzie to widziałem: urządzenie / testy / tylko kod>.

Do decyzji
- <co jest otwarte i dlaczego, jedno-dwa zdania>
  A (rekomendacja): <opcja, co się stanie>
  B: <opcja, co się stanie>

Uwaga
- <czego NIE sprawdziłem na ostatecznej wersji>
- <co jest dowiezione częściowo>
- <stary błąd, który zobaczysz przy własnym sprawdzaniu; nie ruszam>
- Nie sprawdzone: <reszta, same nazwy>

Nic nie wyszło na zewnątrz: bez pusha, PR-a, merge'a do bazy, wiadomości. | Wyszło: <co, gdzie>
Szczegóły i dowody: <pełna ścieżka pliku>

TL;DR: <dwa zdania: stan i następny krok użytkownika>
```

The same shape as the chat answer of `../../session-digest/reference/format.md`;
its rules apply. The ones that bite here:

- Count the words. Over 400: pieces that went as planned collapse into one
  line of names; `Do decyzji` and `Uwaga` are never cut.
- A line stays only when it needs the user's action or changes what they
  know or were promised. Never rate "importance".
- Your own checks (command -> trace), commit hashes, agents' and reviewers'
  counts, and the environment's logistics (ports, addresses, servers, what
  must be switched on) go to the details file, written before the report.
  The checks still happen; only their record moves.
- Steps of a manual check go to one plan file per feature; `Od Ciebie` names
  its path and ends with `napisz "test", poprowadzę Cię`. On that word lead the
  check in chat: one step per message, the results written next to the plan.
- A decision is written once: named in `Od Ciebie`, explained in `Do decyzji`.
- A group with nothing in it is left out. TL;DR is last.

Before sending: every promise in the ledger is either done or listed here as
not done. Then delete every line that offers or asks about work outside the
task ("chyba że chcesz...", "jeśli chcesz, mogę...", "warto by też..."), and
every question about a default the user already accepted with a bare "go".
