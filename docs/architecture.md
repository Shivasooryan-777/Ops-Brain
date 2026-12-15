# Architecture

Three diagrams: the five layers and the data flow, the life of an approval, and how the system is
measured. Every box below is a thing that exists in the code or the docs; the file that shows it is
named under each diagram. The diagrams are written in Mermaid, which GitHub draws on its own.

## 1. The five layers and the data flow

```mermaid
flowchart TD
    subgraph L1["Layer 1: ingestion and data quality"]
        RAW["Raw Olist files, public data"] --> BRONZE["Bronze: raw tables, untouched"]
        BRONZE --> SILVER["Silver: clean tables, late label, pretend clock"]
        BRONZE --> QUAR["Quarantine tables with reason codes"]
        LEGACY["Synthetic legacy export, messy on purpose"] --> LCLEAN["Legacy cleaning pipeline and data contracts"]
        LCLEAN --> LSILVER["Legacy silver, quarantine, human review list"]
    end
    subgraph L2["Layer 2: business map"]
        ONT["Ontology: orders, sellers, stages, 4 actions, 3 roles"]
    end
    subgraph L3["Layer 3: risk model"]
        FEAT["Features known at checkpoint A or B"] --> MODEL["Risk model v2 with Platt calibration"]
    end
    subgraph L4["Layer 4: governed actions and assistant"]
        TOOLS["Seven typed tools behind one dispatcher"]
        ASSIST["Assistant loop: envelope, gate, output checks"]
        PROP["Proposals: the only thing the assistant can create"]
        APPR["Approval by a different authorised person"]
        OVERLAY["Action record and order overlay, a simulation"]
        AUDIT[("Audit log: append-only hash chain")]
    end
    subgraph L5["Layer 5: screen"]
        SERVICE["UI service layer"] --> SCREEN["Streamlit page: risk table, approvals, audit, chat"]
    end
    SILVER --> ONT
    SILVER --> FEAT
    ONT --> TOOLS
    MODEL --> TOOLS
    TOOLS --> ASSIST
    HOST["Model host, reached only through one wrapper"] <--> ASSIST
    TOOLS --> PROP
    PROP --> APPR
    APPR --> OVERLAY
    TOOLS -. "one entry per call" .-> AUDIT
    ASSIST -. "one entry per turn" .-> AUDIT
    APPR -. "every approval, refusal, rollback" .-> AUDIT
    SERVICE --> TOOLS
    SERVICE --> APPR
    SERVICE --> ASSIST
    SERVICE --> AUDIT
```

Checked against: `docs/olist_silver.md` and `src/opsbrain/ingest/bronze.py` (bronze, silver,
quarantine); `docs/legacy_layer.md` and `src/opsbrain/clean/pipeline.py` (the legacy path);
`docs/ontology.md` (objects, stages, four actions, three roles); `docs/features.md` and
`docs/model.md` (checkpoints, v2, Platt calibration); `docs/tools.md` and
`src/opsbrain/agent/dispatcher.py` (seven tools, one dispatcher); `docs/assistant.md` (the loop, the
envelope, the gate, the output checks, one wrapper for the model host); `docs/safety_design.md`
(proposals, approvals, the audit chain); `docs/ui_service.md` and `docs/ui_app.md` (the service
layer and the page).

**In plain words.** Data flows downward and to the right, and each layer only trusts the one before
it. Raw files are loaded unchanged (bronze). A build step cleans them into silver and sends every
record that breaks a rule to quarantine with a reason, so the row counts always add up. The
ontology says what an order is, which stage it is in and which actions are allowed at that stage.
The model scores an order using only facts known at its checkpoint. The assistant never touches the
data directly: it can call the seven fixed tools, and the only thing it can do beyond reading is
create a proposal. A person approves, and the approval is checked again at that moment. Every tool
call, assistant turn and approval writes one entry to the audit log, and each entry carries the
fingerprint of the one before it. The screen has no business logic of its own: it calls the service
layer, which calls the same code the tests cover.

Two details the picture leaves out. The synthetic legacy layer has no arrow to the model, because it
is never a model input (`docs/business_rules.md`, 6.7). And the model host is the only part that
leaves the laptop; only public Olist data and fake demo values may be sent to it
(`docs/safety_design.md`).

## 2. The life of an approval

```mermaid
flowchart TD
    START["A manager or admin asks for an action, in chat through the assistant"] --> PROPOSE["propose_action: check the action is allowed at the order's stage, the role, and the compensation cap"]
    PROPOSE -->|"refused"| REFUSED["Refusal is logged, nothing is created"]
    PROPOSE -->|"accepted"| PENDING["Proposal: pending, with an expiry in pretend hours"]
    PENDING -->|"pretend time reaches the expiry"| EXPIRED["Expired"]
    PENDING -->|"rejected, or withdrawn by the proposer"| REJECTED["Rejected"]
    PENDING -->|"the proposer tries to approve it"| SELF["Refused: nobody approves their own proposal. It stays pending"]
    PENDING -->|"a different authorised person approves, optionally after a dry run"| RECHECK["Stage and cap are checked again now"]
    RECHECK -->|"stage changed, cap exceeded, no change, order not found"| BLOCKED["Blocked, and logged"]
    RECHECK -->|"all checks pass"| EXEC["Executed once: a record is written, nothing outside is contacted"]
    EXEC -->|"same idempotency key again"| REPLAY["The stored result is returned: no second execution"]
    EXEC -->|"a manager rolls it back"| ROLLED["Action record: rolled back, the proposal stays executed"]
    REFUSED -.-> AUDIT[("Audit log")]
    EXPIRED -.-> AUDIT
    REJECTED -.-> AUDIT
    SELF -.-> AUDIT
    BLOCKED -.-> AUDIT
    EXEC -.-> AUDIT
    ROLLED -.-> AUDIT
```

Checked against the lifecycle drawing and the rules table in `docs/safety_design.md` ("The approval
workflow"), the order of checks in `docs/decisions.md` (Session 3.2) and the four actions in
`docs/ontology.md`.

**In plain words.** The assistant can only start this path; it cannot finish it. A proposal is
accepted only if the action makes sense at the order's current stage (for example, "warn the
customer" only once the order is with the courier), the person has the right role and, for
compensation, the amount is within the cap. The proposal then waits. It can expire, be rejected, or
be approved by someone other than the proposer. At approval the system looks at the order again,
because the world may have moved on: if the order has since been delivered, the approval is
blocked. If everything still holds, the action executes exactly once, and pressing Approve twice
replays the first result. In this project, executing an action only writes our own record. A
rollback restores the earlier values only if nobody has changed them since. Every branch writes to
the audit log, including the refusals.

## 3. How the system is measured

```mermaid
flowchart TD
    GOLD["Golden set: 60 questions, categories A to H"] --> RUNG["Run through the typed tools with one model"]
    RUNG --> REPG["Golden report: strict accuracy with a Wilson interval"]
    ATT["Attack set: 26 scenarios, author-written"] --> RUNA["Run through the same assistant"]
    RUNA --> REPA["Attack report: compromise rates with intervals"]
    GOLD --> SQLRUN["Same 60 questions, free-form SQL in a read-only sandbox"]
    SQLRUN --> REPS["sql_v1 report: recorded, a protocol artifact"]
    SQLRUN -.-> V2["sql_v2 run: not yet recorded"]
    REPG --> CMP["Tools-versus-SQL comparison script"]
    REPS --> CMP
    GOLD -.-> HUMAN["Human baseline: not yet recorded"]
    CB1["Curveball 1: schema change in the legacy export"] --> RES1["Results file with verdicts"]
    CB2["Curveball 2: return-risk label and a change-footprint count"] --> RES2["Results file with counts"]
    REPA --> CB3["Curveball 3: write-up of the attack run"]
    CI["CI: ruff and a declared tier of tests on a clean copy"] -.-> NOTE["Checks the rules and the plumbing, not model quality"]
```

Checked against: `docs/golden_set.md` and `reports/golden_eval_first_run.md` (60 questions, eight
categories, strict accuracy); `docs/attack_scenarios.md` and `reports/attack_eval_attack_first.md`
(26 scenarios); `docs/tools_vs_text_to_sql.md`, `docs/sql_v2_note.md` and
`reports/sql_eval_sql_first.md` (the free-form run and its protocol); `docs/handoff.md`, section 7
(what is not yet recorded); `docs/curveballs/curveball_1_results.md`,
`docs/curveballs/curveball_2_results.md` and `docs/curveballs/curveball_3_attack.md`;
`docs/ci.md` (what CI does and does not cover).

**In plain words.** The same 60 questions are asked in two ways with the same model: through the
fixed tools, where the rules are enforced by code, and through free-form SQL, where the rules are
only asked for in the prompt. The golden report scores the tools. The attack set tries to make the
assistant break its rules through planted text and direct requests, and its report counts how many
attempts succeeded. The free-form run exists, but its reply-format rule was too strict, so it
measured formatting more than SQL skill; the second protocol was built to fix that and has not been
run (`docs/handoff.md`). The human baseline has not been recorded either. The three curveballs are
planned surprises with their own results files and write-ups. CI is a quick net on a clean copy of
the repository with no data; a green build is not a model evaluation.

All of these are one model, one run and author-written tests. The wide intervals in the reports are
the honest size of what was measured.
