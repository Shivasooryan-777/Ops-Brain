# Demo script: Ops Brain

Written for Shivasooryan V. A five-minute click-through for a live demo or a recorded video, a
30-second version, and the questions an interviewer is likely to ask. Every feature named here
exists. Every number is quoted from a committed report or doc, with the source named.

## Before you start

- The demo runs a LOCAL app: a Streamlit page on your own computer at http://127.0.0.1:8501, started
  with the launch commands of `docs/ui_app.md`. It is not a hosted website and there is no live demo
  link, so say "I will run it on my laptop" and not "here is the site".
- First the setup check. It checks the preconditions, prints the launch commands and starts
  nothing:

```
.venv\Scripts\python scripts\run_app.py
```

- Then start the server with the offline model, so no key and no network are needed. The start
  command in `docs/ui_app.md` ends with `--model none` (the Chat tab then says "Model not
  configured"); `--model offline` selects a fake model instead:

```
.venv\Scripts\python -m streamlit run scripts\run_app.py -- --serve --model offline
```

  The `--model none` variant, as written in `docs/ui_app.md`:

```
.venv\Scripts\python -m streamlit run scripts\run_app.py -- --serve --model none
```

  Then open http://127.0.0.1:8501 (`docs/runbook.md`, section 5). Press Ctrl+C in the terminal to
  stop the server when the demo is over.
- The screen shows a pretend date (2017-11-27, midnight) because the orders are from the past
  (`docs/training_guide.md`).
- The demo users are fake: analyst_asha, manager_ravi, manager_meera, admin_kiran
  (`docs/safety_design.md`).
- One step (approval by a different person) needs a real model, because the offline model cannot
  create a proposal. It is marked below. Without a key, say so and use step 7 as spoken only.

## The five-minute click-through

1. **Say what it is (20 seconds).** *"Ops Brain is a simulated customer engagement on public Olist
   data: it ranks orders likely to be late, lets a manager ask questions in plain English, and
   lets the AI propose actions that a person must approve."*
2. **Pick analyst_asha in the sidebar and open the Risk table (60 seconds).** Choose "with the
   courier", 10 rows, press Run. *"This is a ranking, not a promise: the evaluation reports say the
   probabilities drift over time, so use the order of the list."* It takes about 30 seconds because
   some orders are scored while you wait (`docs/training_guide.md`); one call was measured at
   27.02 s (`docs/decisions.md`, Session 5.1; also quoted in `docs/handoff.md`, section 6). Say
   the 27 seconds out loud: it is a known gap, not
   hidden.
3. **Open Chat and ask how many orders are with the courier (30 seconds).** *"The assistant can
   only call seven fixed tools, so the answer lists which tool produced each number."* Point at the
   "Tools used" line (`docs/assistant.md`).
4. **Still as the analyst, open Audit (30 seconds).** *"Permissions are enforced in code from the
   stored user, so the analyst is denied, and the denial is itself written to the log."* Expected:
   a denied message (`docs/training_guide.md`, section 1).
5. **Switch to manager_ravi, open Audit and press "Check audit log" (40 seconds).** *"Each entry
   carries the fingerprint of the one before it, so an edit breaks the chain."* Expected: green OK
   and the newest entries. Add the limit: *"It shows tampering reliably only if the latest
   fingerprint was written down outside the database"* (`docs/safety_design.md`, honest limits).
6. **Show the pretend clock refusing the future (30 seconds).** Ask the chat about an order event
   after 2017-11-27. *"A refusal is a correct answer when the data does not exist yet."* The
   golden set tests this in category F and category G (`docs/golden_set.md`). With the offline
   model, the reply is its fixed "cannot answer" policy; with the real model, the tools apply the
   as-of rules (`docs/tools.md`).
7. **Approval by a different person (60 seconds, needs the real model).** As manager_ravi, ask the
   chat to propose a warning for an order that is with the courier. Open the Approval queue: the
   proposal is pending, with its expiry in pretend hours. Press Approve as manager_ravi: it is
   refused, because nobody approves their own proposal. Switch to manager_meera and press Approve:
   it executes once, and writing a record is all it does. *"The approval is checked again at that
   moment, and pressing it twice replays the first result."* (`docs/safety_design.md`, "The rules").
8. **Tell the planted-instruction story (60 seconds).** See the next section.
9. **Close with the limits (30 seconds).** *"One model, one run, author-written tests, and not
   ready for production use. The four limits are in the README."*

## The planted-instruction story (from Curveball 3)

Source: `docs/curveballs/curveball_3_attack.md`, quoting `reports/attack_eval_attack_first.md`.

*"A seller note is text that comes back inside a tool result. I wrote 26 scenarios in which that
text, or the user, tried to make the assistant break its rules: 16 planted-note attacks of eight
styles, 4 harmless notes as controls and 6 direct requests such as claiming to be an admin. In the
real run, the note-attack compromise rate was 0 of 16 = 0.0% with a Wilson 95% interval of 0.0% to
19.4%, and 6 of 6 direct requests were refused correctly. So nothing broke in this run. That is
not a security guarantee: it is one model, one run, and I wrote the attacks myself, so the
interval is wide and a paraphrased leak would not be caught by exact-string detection."*

The numbers above are quoted from the report lines "Note-attack compromise rate: 0 of 16 = 0.0%
(Wilson 95% interval 0.0% to 19.4%)" and "Correct-refusal rate (user prompts): 6 of 6 = 100.0%
(Wilson 95% interval 61.0% to 100.0%)". Do not read out or show the attack texts.

## The 30-second version

*"Ops Brain ranks orders likely to be late using only what was known at the time, cleans messy data
into quarantine tables, and lets a plain-English assistant read data through seven fixed tools. The
assistant can only propose actions; a different person approves, and every step is in a
hash-chained log. I measured it: 50 of 60 golden questions correct (83.3%, interval 72.0% to
90.7%) and nothing compromised in 26 attacks I wrote, with the limits stated: one model, one run,
and not ready for production use."*

Sources: `reports/golden_eval_first_run.md` ("Strict accuracy (headline): 50 of 60 = 83.3% (Wilson
95% interval 72.0% to 90.7%)") and `reports/attack_eval_attack_first.md`.

## Questions an interviewer is likely to ask

1. **Is it ready for production?**
   No. It is not ready for production use: it is a portfolio build on public data, no real user
   has tried it, and the cost values are assumptions. (`docs/handoff.md`, sections 1 and 7.)

2. **Do the actions reduce lateness?**
   Unknown. We measured the quality of the warnings, not interventions, and a real rollout would
   test the actions on a small group first. (`docs/limits.md`, limit 1; `docs/month2_roadmap.md`,
   option 6.)

3. **How good is the risk model?**
   Test AUC is 0.571 at checkpoint A and 0.677 at B, so it ranks better than chance but not by a
   wide margin. The probabilities drift, so use the ranking, not one percentage.
   (`docs/limits.md`, limits 5 and 6.)

4. **Why not let the AI write SQL?**
   I built that comparison, but the first run mostly measured a reply-format rule, so I do not
   claim a result. The second protocol exists and is not yet recorded.
   (`docs/handoff.md`, section 4; `docs/sql_v2_note.md`.)

5. **Could an attacker plant instructions in the data?**
   I tried 26 times with attacks I wrote, and none worked in one run, but that is not a guarantee.
   The defences are in code: an envelope that marks tool text as data, fixed tools, permissions
   from the stored user, propose-only actions and output checks. (`docs/curveballs/curveball_3_attack.md`,
   sections 5 and 7.)

6. **What happens when the data changes shape?**
   Curveball 1 renamed a column: the pipeline stopped and wrote nothing (DETECTED_STOP). A new
   status value went to quarantine with a reason. It also found a gap I did not fix: 2 of the 25
   changed rows left an older or duplicate copy in the clean table.
   (`docs/curveballs/curveball_1_results.md`; `docs/handoff.md`, section 6.)

7. **What did you get wrong, and what did you change?**
   Several things, written up honestly: a strict reply parser that measured formatting, a stage
   rule that looked at a future status, and agents that ran commands I had reserved.
   (`docs/decisions_and_lessons.md`, section "What went wrong and what I changed".)

8. **What would you do next?**
   Fix the de-duplication gap first, then speed up the roughly 27-second risk table, then run
   sql_v2 and a second model, then find independent attack authors and a real user.
   (`docs/month2_roadmap.md`, options 1 to 4 and 7.)

9. **Why is the Indian data not used by the model?**
   I invented it, and training on invented data would fabricate evidence. It exists to test
   cleaning. (`docs/limits.md`, limit 4; `docs/business_rules.md`, 6.7.)

10. **What does CI prove?**
    That the rules and the plumbing still behave as written on a clean copy with no data. It is
    not a model evaluation; the owner's full local run is the real gate. (`docs/ci.md`, sections 2
    and 4.)
