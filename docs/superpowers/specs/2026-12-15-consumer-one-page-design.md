# Consumer: one page, one-click answers

## Why
After a run, the Consumer page asks too much and spreads it over four tabs. In the Heineken run there were 6 things to do:
- two of them were the same question (Q1 and "confirm there is no share of profit");
- one was a technical coverage check;
- three needed a typed reason.

The same totals appear on two tabs, and a "Still to check" list only points to other tabs. The user wants Consumer to need fewer actions, show less, and keep everything in one place, **with no typed reasons at all**.

## Goals
- One page:
  - the answer at the top;
  - one short to-do list, answered in place;
  - the working (the sums, tables and notes), folded away.
- Every Consumer answer is a click. Nothing is typed.
- One item per real decision, so duplicates are merged.
- "Agree with all" for the AI's suggested figures.

## Non-goals
- No change to the Admin views. Admin keeps every detail, plus an optional reason box.
- No change to how the result is calculated, or to the 5% rule.

## Anti-goals
- No decision is made by the app on its own: each item still needs a person's click (this is why option C was rejected).
- No information is lost. Anything taken off the main view stays reachable on the same page (folded), or in Admin.

## Approaches considered
- **A. One-click answers on one page (picked).** Items that needed written answers become plain choices with buttons.
- **B. Hide hard items from Consumer and leave them to Admin.** Rejected: the same person runs both roles, so the work only moves.
- **C. The app settles some items itself.** Rejected: decisions would be made without a person.

## Backend
- **Reasons become optional for every ledger action.**
  - `NEEDS_RATIONALE` is removed from `review.py`.
  - The ledger row still records the subject, the action, the data, the round and the time. The reason is stored as `""`.
- **Records without a reason are shown plainly.**
  - The dossier and the Admin ledger show "No reason given" when the reason is empty.
  - The coverage line in the dossier says "acknowledged by the reviewer (no reason given)".
- **Tests:**
  - Tests that expected a rejection for a missing reason are updated to expect success.
  - A new test shows that a decision with no reason is stored and replayed.
- **Docs:** a design-decisions entry, a progress.md row, and an observability note (empty reasons are stored as empty, never made up).

## Consumer page (`ConsumerCase.tsx`)
The tabs are removed. "Find in report" stays, as a folded section at the bottom.

**1. The answer** (the top banner, kept as it is):
- the verdict, the gauge, "Finish and save result", and "Ask the AI to look again";
- the lead line says how many items are left.

**2. To do.** One list, in this order:
- **Figures.** The audited figure cards stay, but slimmer: label, amount, how it counts, page and "Show in PDF". Buttons: Agree / Change / Not used.
  - "Agree with all N" at the top of the list accepts every figure, and every suggested treatment, that is still unchecked.
  - "Not used" is one click, with no reason.
  - "Change" opens the existing amount/part/how-it-counts editor, without the reason box.
- **Parts of total income with no figure** (for example share of profit). This is one item, with "None in this report" and "Ask the AI to look again".
  - Any open question linked to that part (`question.components`) is merged into this item and closed by the same click, sent as one ledger batch.
- **Other open questions and contradictions.** The question text is shown, with "This doesn't change the result" (close) and "Ask the AI to look again".
- **Rules (applicability).** "Yes, it applies" / "No".
- **Checks.**
  - Coverage reads "N pages are mostly pictures and were not read", with "Go ahead without them" (acknowledge) and "Show the pages" (expands the page list with "Show in PDF" links).
  - The other checks get "Go ahead with the checked figures" and "Ask the AI to look again".
- **The 5% limit doesn't apply to this year.** Shown as information only.
- **Done items** collapse to a single line, for example "Revenue: agreed · Undo".

**"Ask the AI to look again" from an item:**
- It sends `investigate` with a generated instruction, for example "Look again for share of profit from associates and joint ventures. Question: …". No typing is needed.
- The general "Ask the AI to look again" in the banner keeps its optional note.

**3. How the result is worked out** (folded, closed by default):
- the sum line, the non-allowed income table and the total income table, shown once (no longer duplicated);
- the company's own figures (with Agree / Not used);
- things to note.

## Left to the builder
- Wording of the labels, within the plain-language style already used.
- Whether the done items sit under the open ones or in their own "Done" fold.
- Styling, which reuses the existing page system (`system.css`, `cards.css`).

## Checks before calling it done
- The backend tests pass.
- `tsc`, the build, and all three browser suites pass, with the browser tests updated for the new layout and the removed reason boxes.
- Screenshots of the Heineken case in Consumer are checked.
