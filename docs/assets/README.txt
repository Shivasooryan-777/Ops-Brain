Screenshots for the README (the owner added these files by hand)

No image is created by the agent. Run the screen yourself (docs/runbook.md, section 5), take the
screenshots below and save them in this folder with EXACTLY these file names.

Redaction rules before you save any image:
- No API key, no .env content, no key field of any kind may be visible.
- No personal paths. The project folder name (ops-brain) is fine; your user name or any other
  folder is not. Crop the window title and the address bar if they show more than that.
- Use the demo users only (analyst_asha, manager_ravi, manager_meera, admin_kiran). They are fake.

Files:

screen_risk_table.png
  The "Risk table" tab after pressing Run: the ranked list of orders still on their way.
  Make sure the stage, the row count and the pretend date in the sidebar are visible.

screen_approval_queue.png
  The "Approval queue" tab with at least one pending proposal and its Approve and Reject buttons.
  (A proposal needs the real model mode to be created from chat; see docs/demo_script.md.)

screen_audit.png
  The "Audit" tab after pressing "Check audit log": the green or red chain result and the newest
  entries. Take it as manager_ravi or manager_meera; the analyst only sees a denied message.

screen_chat.png
  The "Chat" tab with one question and its answer, including the "Tools used" line.

architecture_diagram.png   (optional)
  An export of one diagram from docs/architecture.md, if you want a picture in the README.

The four files are present in this folder, and the README "Demo" section shows them with image
lines, in this order: screen_risk_table.png, screen_approval_queue.png, screen_audit.png,
screen_chat.png. The screenshots placeholder line was removed from the README after the owner
confirmed the files exist.

Owner to-do
-----------
Every placeholder in the README and the new docs starts with "[OWNER:". Each one is listed here
exactly as written, with where it is. Fill each in by hand, then remove it.