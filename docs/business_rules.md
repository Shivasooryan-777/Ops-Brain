# Business Rules (authoritative)

No agent may change or reinterpret these rules. If something is not covered, record an assumption in docs/decisions.md and tell the owner.

## 6. [DECIDED] Business rules (the "iron-strong logic")

These are the exact rules. No agent may change or reinterpret them. If something is not covered here, the agent must record an assumption in `docs/decisions.md` and tell the owner, never silently guess.

### 6.1 Definition of "late"
- An order is **late** if its **delivered DATE** (time of day ignored) is **after** the promised delivery date. Arriving on the promised date is **on time**.
- **Cancelled or unavailable orders** are excluded from the late-or-not question and reported separately.
- **Orders not delivered by the end of the data** are excluded from training (the outcome is unknown). They are never treated as "on time".
- **Impossible records** (for example delivered before purchased) go to a **quarantine table** and are counted and reported.
- **Meaning of "late":** The promised date may be generous, so "late" means *a promise was broken*, not *slow*. We measure how early typical orders arrive and state it. **[VERIFY from data]**

### 6.2 The pretend clock
- The data is historical, so the system uses a **pretend "now"**.
- **In-flight order** = purchased before "now" and not delivered by "now".
- The assistant's idea of "today" is always the pretend clock. **No part of the system may read the real date for business logic.**

### 6.3 Two prediction checkpoints
- **Checkpoint A:** when the order is placed (earliest warning, least information).
- **Checkpoint B:** when the seller hands the order to the courier (more information, less time to act).
- We measure and report the trade-off between the two.

### 6.4 The no-peeking rule
- A prediction may use **only facts known at its checkpoint**.
- A seller's past late rate uses only orders **already delivered before that checkpoint**.
- **Time-based split:** train on earlier months, test on later months. Never random mixing.
- **New sellers** get an explicit "no history" value plus a flag, and are reported separately.
- Delays around **Black Friday 2017** are a natural stress test, if present in the data. **[VERIFY]** We report honestly how the model performs there.

### 6.5 Actions depend on the stage
| Stage | Allowed actions |
|---|---|
| Just placed (A) | Nudge the seller to ship quickly; flag for review |
| With the courier (B) | Warn the customer; offer compensation |

Never offer an action that cannot help at that stage.

### 6.6 Capacity and costs
- A team can handle only a limited number of flags per day. We rank by risk and report **precision among the top N flagged per day**.
- The cost of a **false alarm** and the cost of a **missed late order** are **adjustable settings** in a config file, never hidden numbers.
- The cost of an unhappy customer is grounded in the data (how much lower review scores are for late orders).
- Results are always shown at **half and double** each cost. A conclusion that holds across the range is trustworthy.

### 6.6b What we cannot claim
- We cannot prove that actions reduce lateness; we only evaluate the quality of the warnings. A real rollout would test actions on a small group first.

### 6.7 Legacy layer rules
- Two seller names are treated as the same seller **only if** the names are similar **and** a second clue agrees (area or pincode). Similar names alone are never enough.
- Wrongly merging two different sellers is worse than missing a duplicate, so **doubtful matches go to a human review list**.
- We generated the mess ourselves, so we have an **answer key** and can report exact numbers (duplicates found, missed, wrong merges). The cleaning code **never** reads the answer key.
- **Dates:** each source declares its date format. Anything that does not fit goes to quarantine. Ambiguous dates are **never guessed**.
- **Duplicate rows:** the **latest update wins**.
- **Indian-style fields are synthetic and must NEVER be inputs to the prediction model.** The model trains only on real Olist signals. The Indian layer exists for the data-cleaning story and for clearly labelled what-if tests. Otherwise we would be fabricating evidence.

### 6.8 Assistant and approval rules
- **Every number comes from a tool**, never from the AI model's memory. Each answer shows which tool produced it.
- **"I can't answer that" is a correct answer** when data is missing. We test this.
- **Permissions are enforced in code**, never by instructions in the prompt.
- **Approvals are re-checked at approval time.** If the order has since changed stage (for example delivered), the approval is blocked.
- **Proposals expire.** Nobody can approve their own request. Approving twice performs the action once.
- **Dry-run, a visible diff, and a recorded rollback** are supported for actions.
- The **audit log is append-only**, and each entry includes a fingerprint of the previous entry, so any edit breaks the chain visibly.

### 6.9 Fairness
- Delivery distance genuinely affects lateness, so location is a legitimate input. We still report prediction quality and flag rates **per region** to check the model does not treat any region unfairly.

### 6.10 Limits to state openly (in README and interviews)
1. We cannot prove actions reduce lateness.
2. Cost values are assumptions, shown with a sensitivity range.
3. The core data is Brazilian and from 2016 to 2018.
4. The Indian layer is synthetic.
