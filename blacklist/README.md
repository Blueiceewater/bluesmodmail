# Blacklist

A staff blacklist with three parts.

**The list** (`?blacklistsetlist #channel`): one embed, "🚫 Staff Blacklist", listing
`• username (user id) — added Month D, YYYY`. The bot edits it whenever someone is added or removed
(it continues into extra messages if the list gets very long).

**Requests** (`?blacklistsetrequests #channel`): people post a request in this format:

```
Your username:
Your rank:

Their username:
Their user id:

Blacklist Reason:
Evidence: (must include one screenshot at least)
```

A correctly formatted request is left alone. A wrong one gets an "auto denied" reply listing what's wrong and the
required format, and the message is deleted (its text is copied into the reply). Everyone is checked, including management. The only exception is a management reply to a request (so they can discuss it).
The labels are optional: six plain lines in the same order also work. A screenshot is an attached image or an image link in the Evidence field. The user ID must be 17-20 digits.

**Decisions** (management):
- `/blacklistapproval request decision reason`: pick the request (or paste its link/ID), Approve or Deny. Your reasoning is
  required. The bot replies to the request with the verdict as an embed (approved/denied, who decided, and your reasoning). Approving also adds the person to the list.
- `/blacklistremove entry`: removes someone from the list.
- `/staffeligibility user_id`: checks a user ID against the list. Not on it: "Allowed to be hired". On it: "On the blacklist" (with their username and the date they were added).

Management = the **discipline role** (`?reactsetdisciplinerole` in the Reaction Check plugin; until it's set, the LOA manager role is used). Administrators can always use the commands. Managers can't decide a request they submitted or that
is about them, or remove themselves; the LOA plugin's override users can after pressing Override.

The Reaction Check plugin's `/terminate` can add someone to this list directly (blacklist = Yes).

**Logs** (`?blacklistsetlogs #channel`): every approval, denial, addition (including from `/terminate`), removal and eligibility check is posted in the logs channel (who did it, who it's about, reasoning, a link to the request) and saved in the plugin's history, which `/blacklistlogs [user_id]` shows (management). The history keeps removed people too.

Other admin commands: `?blacklistsettings` (also shows whether I have the permissions I need in both channels), `?blacklistrefresh`.
The bot needs View Channel, Send Messages, Embed Links and Read Message History in both channels,
and Manage Messages in the requests channel (to delete invalid requests).
