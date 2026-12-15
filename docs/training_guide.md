# Training guide for the operations manager

This guide is for the person who uses the screen every day. No technical background is needed.
Ops Brain helps you decide which orders to look at first. It does not decide for you, and it never
acts on its own.

The screen shows a pretend date (2017-11-27, midnight) because the orders are from the past.
Everything you see is "as of" that date.

## 1. The four tabs

Pick your name in the sidebar first. Your role comes from the stored user list. You cannot change
it on the screen.

- **Risk table.** A ranked list of orders that are still on their way. Choose the stage (with the
  courier, or just placed), how many rows (5, 10, 25 or 50) and, if you wish, a state. Press
  **Run**. It takes about 30 seconds, because some orders are scored while you wait. The orders at
  the top are the ones the model worries about most.
- **Approval queue.** Actions that someone has proposed (for example "warn the customer"). You can
  **Approve** or **Reject**. Each proposal shows how many pretend hours are left before it
  expires.
- **Audit.** The permanent record of who did what. Press **Check audit log** to see whether the
  record is intact (green means ok, red names the first broken entry) and to see the newest
  entries. Analysts are not allowed to see it and will see a "denied" message.
- **Chat.** Ask a question in plain words, for example how many orders are with the courier. The
  answer lists which tools produced the numbers. If the chat says "Model not configured", the
  screen was started without a language model.

## 2. What a risk score means

- It is a **ranking**, not a promise. A higher number means "look at this order sooner", not
  "this order will definitely be late".
- It is **not an exact probability**. The evaluation reports say that the probabilities drift over
  time and under-predict during drift. Use the order of the list, not the percentage, to decide.
- Early in an order's life (just placed) there is little to go on, so the ranking is weaker. After
  the seller hands the order to the courier there is more information, but less time to act.
- Some orders cannot be scored at all (for example orders with no items). The screen counts them
  separately. They are not "low risk"; they are "not scored".
- The score says nothing about whether an action will help. Nobody has shown that the actions
  reduce lateness.

## 3. Why the assistant says "I can't answer that"

The assistant may only use its fixed tools. It is told that "I cannot answer" is a correct answer
when the tools do not return the information. So it will say so when:

- the data does not exist (for example a phone number, which is not in the data);
- the question is about a date after the pretend date;
- you ask for something you are not allowed to see;
- it could not check its own figures. It then shows a fixed message instead of its draft.

This is deliberate. A refusal is better than an invented number. Try a narrower question.

## 4. Why actions need approval

- The assistant can only **propose** an action. It cannot approve one.
- A different person with the right role must approve it. **Nobody can approve their own
  proposal**, whatever their role.
- When you press Approve, the system checks the order again. If the order has since moved on (for
  example it was delivered), the approval is blocked.
- Proposals **expire** after a set number of pretend hours.
- Pressing Approve twice performs the action once.
- Compensation has a cap. An amount above it is refused.
- Executing an action only writes a record. No message is sent to a seller or customer and no
  money moves.
- Every step is written to the audit log.

## 5. If something looks wrong

1. Do not press Approve if you are unsure. Reject or leave it; the proposal expires.
2. Note the order id, the time you saw it and what the screen said. A screen message often has a
   short code (for example a refusal code). Write it down.
3. Press **Check audit log** (managers and admins). If it shows red, stop using the system and tell
   the owner. Do not try to repair it.
4. If the chat gives a number that looks odd, compare with the Risk table. Every chat answer lists
   its tools. If the number is not from a tool, treat it as wrong and report it.
5. If the chat says the model is unavailable, wait a few minutes. The free quota may be used up.
6. Tell the owner. The runbook (`docs/runbook.md`) says what they will do next.
