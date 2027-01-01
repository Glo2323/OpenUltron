# ruff: noqa: E501 -- playbook text is prompt prose, one instruction per line.
"""Short, task-focused playbooks for navigating desktop apps.

The brain's generic prompt says *which* tools to use; these notes say *how* each
app is laid out and what has gone wrong before. Only the guide for the app named
in the request (plus the shared desktop method) is added to the prompt, and only
for tasks, so plain conversation keeps its natural flow and small models are not
buried in instructions.
"""

from __future__ import annotations

import re
from typing import Any

# Shared method for every desktop app. Kept short: the model reads this every task.
DESKTOP_METHOD = """Desktop navigation method:
1. Call desktop_elements with the app name first. Read the window title and the numbered
   list; the numbers are re-made by every read, so never reuse an id from an earlier read.
2. Act on the exact item: desktop_click id=N app="App" (or a visible name), desktop_type
   field="Name"/id=N app="App", or desktop_keys for shortcuts. Always pass app.
3. If a click/type says the item wasn't found, call desktop_elements again instead of
   retrying the same id. If two clicks change nothing, stop and tell the user what blocked you.
4. Dismiss pop-ups/dialogs (update, sign-in, "try new", cookie banners) before the task if
   they cover the controls. Never type passwords/OTP/card numbers; ask the user to sign in.
5. Prefer built-in search and keyboard shortcuts (Ctrl+E/F, Ctrl+L, enter, esc, tab) over
   hunting through sidebars. Confirm before sending, deleting, closing or other risky clicks.
6. For a long list, menu or time picker, use desktop_scroll (direction up/down, steps) until
   the item is visible, then click it by its fresh id.
7. Only state a result a tool result shows; read the window again to verify before saying done."""

GUIDES: dict[str, str] = {
    "outlook": """Outlook playbook (new Outlook and classic):
- Open with open_app name "Outlook" (new Outlook is the default). For classic use open_app
  name "classic Outlook". If it's already open, it is brought to front; don't click
  "Try the new Outlook" to switch versions.
- Left side switches sections: Mail, Calendar, People, To Do. In classic Outlook the
  Mail/Calendar icons are at the bottom-left. If a pane is missing, check View > Folder Pane
  / Reading Pane rather than clicking blind.
- Find mail: click the Search box (or Ctrl+E), type the sender/subject, Enter. Double-click a
  result to open it; Esc returns to the list.
- Read a message: single-click selects it; read the reading pane (sender, subject, time,
  body). If the reading pane is off, double-click the message to open it in its own window.
- Compose / draft: click Button "New mail". New Outlook opens the compose pane inline in
  the Mail window (or a window titled "New mail"). Call desktop_elements for that window;
  compose controls are near the END of the list (e.g. #124 Button "To", #127 Edit
  "Subject", #128 Edit "Message body", Button "Send", Button "Discard"). The list can be
  up to 200 items, so read past the inbox rows. Fill it in this order:
  1. After clicking New mail, focus is ALREADY in the To field. Do NOT click Button "To"
     (that opens the address-book directory). Call desktop_type with app "Outlook" and
     text = recipient, with NO field, then press Enter. If a Button "Use this address:
     <email>" appears, click it; the recipient becomes a chip in the To row.
  2. Type the subject with desktop_type field="Subject" and the subject text.
  3. Type the body with desktop_type field="Message body" and the body text.
  Never click Button "Send" unless the user explicitly confirms; the tool asks approval
  anyway. Never click Button "Discard". The draft auto-saves to Drafts as you type; leave
  the compose pane open or press Esc to close it, then check the Drafts folder for the
  subject. Attach files via the paperclip/"Attach file" button if asked.
- Reply/Forward: click Reply, Reply all or Forward under the message, type the body, then
  confirm before Send.
- Calendar: first prefer calendar_events to read the schedule, change_meeting to move or
  rename a meeting and cancel_meeting to delete one. By hand: click Calendar. Find the next meeting by scanning upcoming events in time order,
  not only today. Use the date picker / "Go to date" or the next-week view for "next week".
  Click an event to see its exact start/end, attendees, location and Teams link. Read the
  exact times from the event; never invent or estimate them.
- For any request to open or join a calendar meeting, validate the selected event title,
  local date/time and link before acting. Re-fetch it with calendar_events(event_id=...) just
  before acting; if that occurrence is no longer returned, stop and report it as unavailable.
  A calendar result proves only "event found"; a browser-launch response alone does not prove
  the link loaded. After opening, call
  verify_meeting_join with the current app, event title and selected HTTPS link, then follow
  its visible evidence. Re-read after each UI change. Report only the verified state:
  event found, link opened, join screen shown, joined, failed, or unverified. Never say
  "joined" unless the verifier sees explicit in-meeting controls/state. Do not join until the
  user has asked to join; if the request is ambiguous, ask first.
- New event: for scheduling any meeting, first prefer the schedule_meeting tool; it
  drives the New event window and repeat controls itself. If you must do it by hand:
  clicking "New event" opens a separate window titled "New event - Calendar -
  account". Read and act on it with app "New event" (not "Outlook"). Click Edit "Add title"
  and type the title; click the date/time button (e.g. "Sun 12/20/2026 1:00 AM - 1:30 AM").
  The picker shows Button "Start date", "Start time" and "End time". Click Start date and
  click the wanted day (e.g. "21, December, 2026"). Click Start time to open its time
  list. Its first page shows early-morning times (1:00 AM...). If the user asked for PM,
  do NOT click a "3:00 AM" lookalike. Call desktop_type with app "New event" and text
  "3:00 PM" ONLY -- do NOT pass a field name (passing field="Start time" clicks the button
  again and closes the list). Read elements and click the exact ListItem "3:00 PM"; the
  list closes on click. Now click End time: its list shows durations from the start time
  (e.g. "3:30 PM (0.5 hour)", "4:00 PM (1 hour)"). Read elements and click the ListItem
  matching the wanted end time (e.g. "3:30 PM (0.5 hour)"), or type the end time with
  desktop_type (no field) if the wanted time is not shown. Press Esc to leave the
  date/time panel; its button should now read "Mon 12/21/2026 3:00 PM - 3:30 PM" -- check
  it before saving. Click Button "Save" (not Close). Do not add attendees; send
  invitations only after confirmation. Verify the event appears on the calendar before
  saying it is scheduled.
- Compose, reply and New event can open a separate window of the same Outlook app. If the
  window title is not the main Mail/Calendar window, pass that window's app name (e.g.
  "New event") or call desktop_elements with an empty app to read the active window.
- Organize: flag, pin, move to a folder, or archive from the toolbar/right-click; deleting
  needs confirmation. Report exactly what you clicked and what is on screen.
- Common failures: confusing the Inbox window with the Calendar window. After
  desktop_elements, blind clicks are routed to the window just read, but when switching
  sections, read again before clicking.""",
    "excel": """Excel playbook:
- Open with open_app name "Excel", or open a file with open_file. If a start screen or
  template gallery appears, choose "Blank workbook" / "Open" first.
- The grid has columns A, B, C and rows 1, 2, 3. The Name Box (top-left) shows the selected
  cell, e.g. A1; the formula bar to its right shows its contents. Read cells from the Name
  Box + formula bar, or from the visible grid.
- Jump to a cell: click the Name Box, type the address (e.g. D20), Enter; or F5/Ctrl+G.
  Ctrl+Home goes to A1, Ctrl+End to the last used cell, arrow keys move one cell.
- Enter data: select the cell, type, Enter (down) or Tab (right). Esc cancels an edit;
  F2 edits in place. Never overwrite existing data unless the user asked.
- Formulas start with "=": =SUM(A1:A10), =AVERAGE(B2:B20), =COUNTIF(C:C,"done"),
  =IF(D2>10,"High","Low"), =XLOOKUP(E2,A:A,B:B) or =VLOOKUP(E2,A:B,2,FALSE).
  Absolute references use $ (e.g. $A$1). Put calculations in an empty cell.
- Format: Ctrl+B/I/U; Home ribbon number format (currency, percent, decimals); wrap text;
  widen a column by dragging its header border or double-clicking it. Freeze headers via
  View > Freeze Panes > Freeze Top Row.
- Sort/filter: select the data, Ctrl+T makes a table, then use the header drop-downs, or
  Data > Sort / Filter. Charts: select data, Insert > Chart (column, line, pie).
- Sheets are tabs at the bottom; "+" adds one, double-click a tab to rename. Save with
  Ctrl+S (F12 Save As); handle any overwrite prompt only if the user agreed.
- Undo is Ctrl+Z. If the user asks for a calculation, prefer a formula and show the result,
  rather than changing their source data.""",
    "teams": """Microsoft Teams playbook:
- Open with open_app name "Teams". Left rail: Chat, Teams (channels), Calendar, Calls, Files.
- Chat: click Chat, pick the person/group or use the search/New chat box; type in the
  message box and press Enter or Send. Don't send until the user confirms.
- Channels: Teams -> pick team -> channel -> Posts/Files tabs. Use search (top) to find
  messages.
- Meetings: click Calendar for today/next meeting. Validate the event and link before opening
  it. A click or browser launch is not proof of success: call verify_meeting_join with app
  "Teams", the event title and selected HTTPS link after each transition. Report only its
  visible state (event found, link opened, join screen shown, joined, failed, or unverified);
  never claim joined without explicit in-meeting evidence. Join only when the user has asked
  to join. In a call, use the mic/camera/leave buttons only when asked.
- Read message text from desktop_elements; don't guess unread counts or people's names.""",
    "word": """Microsoft Word playbook:
- Open with open_app name "Word" or open_file for a document. Dismiss the start screen with
  Blank document / Open.
- Type in the document area; use Ctrl+F to find, Ctrl+H replace, Ctrl+S save, Ctrl+Z undo,
  Ctrl+B/I/U formatting. Select text with Shift+arrows or Ctrl+A for all.
- Use the Home ribbon for styles, bullets and alignment. To save as PDF: File > Save As /
  Export > PDF (only when asked). Don't overwrite the original unless asked.""",
    "files": """File Explorer playbook:
- Open with open_app name "File Explorer". Address bar: Ctrl+L then type a path and Enter.
- Navigation pane on the left: Home, Desktop, Downloads, Documents, OneDrive, This PC.
- To find a file: click the search box (top right) or Ctrl+F, type the name, wait for
  results. Double-click to open; right-click for Open with / Compress / Properties.
- Creating a folder: Ctrl+Shift+N. Rename: F2. Delete: Delete key (asks confirmation).
  Copy/cut/paste: Ctrl+C/X/V. Back/up: Alt+Left / Alt+Up.""",
    "settings": """Windows Settings playbook:
- Open with open_app name "Settings". Use the search box at the top to jump to a page
  (e.g. "default apps", "display", "bluetooth") instead of clicking through categories.
- Changes apply immediately; toggle switches show On/Off in their names. Don't change
  system, security or network settings without the user's confirmation.""",
}

# Request words that select a guide. Keep order: specific apps before generic words.
_KEYS = (
    ("outlook", ("outlook", "inbox", "email", "e-mail", "mail", "calendar", "meeting")),
    ("excel", ("excel", "spreadsheet", "workbook", "worksheet", "formula")),
    ("teams", ("teams", "channel")),
    ("word", ("word document", "microsoft word", "word", "docx")),
    ("files", ("file explorer", "explorer", "folder", "files")),
    ("settings", ("windows settings", "pc settings", "system settings")),
)

_TASK_HINT = re.compile(
    r"\b(open|click|type|find|search|read|check|look|show|go to|create|add|"
    r"move|copy|save|sort|filter|format|sum|average|reply|forward|draft|send|"
    r"calendar|meeting|schedule|event|spreadsheet|workbook|folder|file)\b",
    re.I,
)


def _matched_keys(text: str) -> list[str]:
    low = (text or "").lower()
    out: list[str] = []
    for key, words in _KEYS:
        for word in words:
            if re.search(rf"\b{re.escape(word)}\b", low):
                out.append(key)
                break
    return out


def context(request: str, recent: str = "", max_chars: int = 4200) -> str:
    """Playbook block for the app(s) named in a desktop task, or '' for chat.

    `recent` is older user text, used only to keep the app in mind for a short
    follow-up ("now click the first one").
    """
    low = (request or "").strip()
    if not _TASK_HINT.search(low):
        return ""
    keys = _matched_keys(low)
    if not keys and len(low.split()) <= 8:
        keys = _matched_keys(recent)
    parts: list[str] = [DESKTOP_METHOD]
    parts.extend(GUIDES[k] for k in keys if k in GUIDES)
    text = "\n\n".join(parts)
    if len(text) > max_chars:
        text = text[:max_chars].rsplit("\n", 1)[0].rstrip()
    return (
        " Playbook for this task (how this app is laid out; the user's request and "
        "live tool results always win):\n" + text + "\n"
    )


def available() -> list[dict[str, Any]]:
    """Names of the apps that have a guide, for review/UI."""
    return [{"app": k, "chars": len(v)} for k, v in GUIDES.items()]
