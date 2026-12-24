# Horef AI Mail

An email client for AI agents. It gives Claude Code (or any agent that can run a command) your email through the
Apple Mail app you already use. **Nothing is sent until you click Send in a window that shows the whole letter.**

Ask Claude:

- "Who is waiting for my answer?"
- "Find the invoice from last month and save the PDF."
- "Is this letter really from my bank?"
- "Answer Maria that Tuesday works, let me see it first."

## Install

You need a Mac with an account set up in Apple Mail, and Python 3 (`xcode-select --install` if `python3` is missing).

In Claude Code:

```
/plugin marketplace add unzim/horef-ai-mail
/plugin install horef-ai-mail@horef-ai-mail
```

Start a new session and ask Claude to "run aimail doctor". It says which permission is missing:

- **Automation → Mail**: macOS asks the first time. Needed for everything that goes through Mail itself.
- **Full Disk Access** for the app that runs Claude (Claude, Terminal, iTerm…): System Settings → Privacy & Security.
  Optional. With it search is fast and covers all mailboxes, and `thread`, `waiting` and `check` work. It is a wide
  permission: that app, and every command it runs, can then read all your files. Without it you have the slower
  search through Mail, reading, drafts and sending.

With another agent: clone this repository and put `plugins/horef-ai-mail/bin/aimail` on your PATH (a symbolic link is fine).
The rules for the agent are in [SKILL.md](plugins/horef-ai-mail/skills/mail/SKILL.md).

## Commands

| Command | What it does |
|---|---|
| `aimail search TEXT` | finds letters by subject, people, attachment names; `--body` also in the text |
| `aimail thread ID` | the whole conversation without repeated quotes |
| `aimail waiting` | who waits for your answer, and whose answer you wait for |
| `aimail check ID` | a hint whether the sender is real: SPF, DKIM, DMARC, look-alike domains, misleading links |
| `aimail read ID` | the letter and its list of attachments |
| `aimail save ID --dir DIR` | saves attachments, never over an existing file |
| `aimail draft …` | puts a new letter, an answer or a forward into Drafts |
| `aimail send …` | the same, then asks you in a window |
| `aimail refresh`, `accounts`, `doctor` | fetch new letters; your accounts; what works and what is missing |

## How your email is protected

- **Sending needs your click.** The window shows sender, recipients, subject, files and the full text as Mail
  holds them, and makes hidden characters visible. Return, Escape, "Keep as Draft" or no answer keep the letter in
  Drafts. If the letter changes in Mail while the window is open, it is not sent. There is no option to skip the window.
- **No deleting, no moving, no bulk mail.** There are no commands for it.
- **aimail has no server and sends no statistics.** It reads Mail's files on your Mac (read-only) and asks Mail for
  the rest. What your AI agent reads goes to that agent's provider, like everything else in the conversation.
- **What it keeps on your Mac:** the names and addresses of your mailboxes and which of them is Drafts, Sent, Junk or Trash
  (`~/Library/Caches/aimail`). Attachments are copied to a temporary folder while a letter is prepared and removed after.
- **What it cannot do:** the window protects letters sent with `aimail`. An agent that is allowed to run any
  command could write its own script for Mail, or change the letter in Mail while the window is open. Keep your agent's permission prompts on. A letter can also try to
  give the agent orders; the skill tells it not to follow them, and that is a rule, not a lock.

## Limits

- The window opens on the Mac where `aimail` runs, not on your phone.
- `check` trusts results from iCloud and Google only; for other providers it says "not proven".
- If Mail stops answering during `send`, `aimail` cannot know the result and says so: look in Sent and Drafts.
- `--body` finds only letters whose text Mail has downloaded.
- Mail's index is not documented by Apple. If an update changes it, search falls back to asking Mail.
- Tested on macOS 27.3 with iCloud and Google accounts in English. Mailboxes in other languages are recognised
  by the role Mail gives them, which is covered by automated tests but not yet by a real mailbox. Reports are welcome.

## Tests

`python3 tests/test_aimail.py` (no Mail needed, Python 3.9 or later)

## Thanks

The ideas of `waiting` and `check` come from [mp-consulting/apple-mail-mcp](https://github.com/mp-consulting/apple-mail-mcp) (MIT).
Not affiliated with Apple or Anthropic. [MIT license](LICENSE).
