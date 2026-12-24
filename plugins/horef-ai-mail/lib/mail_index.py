"""Read-only look into Apple Mail's own index and downloaded letters for aimail. Never writes there.

The index ("Envelope Index", SQLite) knows every letter of every mailbox, also those whose text is not on this Mac.
Reading it needs Full Disk Access for the calling app; without it open_index() returns None and aimail asks Mail itself.
Mailbox names depend on the provider and its language, so what a mailbox is for comes from Mail (its "roles").
The ideas of "waiting" and "check" come from mp-consulting/apple-mail-mcp (MIT); the code is our own."""
import email, email.policy, email.utils, glob, html, os, re, sqlite3, time
from urllib.parse import quote, unquote, urlsplit

HOME = os.path.expanduser("~/Library/Mail")
# used only for an account whose mailboxes Mail has not named by role
NAMES = {"inbox": "inbox", "drafts": "drafts", "trash": "trash", "bin": "trash", "deleted messages": "trash", "deleted items": "trash",
         "junk": "junk", "spam": "junk", "junk email": "junk", "sent": "sent", "sent messages": "sent", "sent mail": "sent",
         "sent items": "sent", "archive": "archive", "important": "extra", "starred": "extra", "notes": "notes", "outbox": "outbox"}
HIDDEN = {"trash", "drafts", "notes"}


def newest(home=None):
    """Mail keeps its data in V10, V11...: a new folder with each big macOS change."""
    found = [(int(m[1]), f) for f in glob.glob(os.path.join(glob.escape(home or HOME), "V*")) if (m := re.fullmatch(r"V(\d+)", os.path.basename(f)))
             and os.path.exists(os.path.join(f, "MailData", "Envelope Index"))]
    return max(found)[1] if found else None


def open_index(root=None, roles=None):
    """roles: a function that gives {"drafts": [[account id, mailbox name], ...], ...}, or None when Mail cannot say."""
    root = root or newest()
    if not root:
        return None
    try:
        db = sqlite3.connect(f"file:{quote(os.path.join(root, 'MailData', 'Envelope Index'))}?mode=ro", uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        db.create_function("has", 2, lambda a, b: b in (a or "").casefold(), deterministic=True)
        db.execute("select ROWID, conversation_id, global_message_id from messages limit 1")
        db.execute("select message_id_header from message_global_data limit 1")
        # every table and column the commands use: another macOS may lack some, then aimail asks Mail instead of failing halfway
        ix = Index(db, root, roles)
        ix.rows("m.ROWID < 0 and u.summary = '' and exists (select 1 from recipients r join addresses p on p.ROWID = r.address where r.message = 0 and p.comment = '' "
                "and r.type = 0 and r.position = 0) and exists (select 1 from attachments x where x.name = '')")
        return ix
    except (sqlite3.Error, AttributeError, TypeError, ValueError):
        return None


class Index:
    def __init__(self, db, root, roles=None):
        self.db, self.root = db, root
        self.boxes = {}
        listed = db.execute("select ROWID id, url, source from mailboxes").fetchall()
        # Google's All Mail, whatever its language: the mailbox that others take their letters from
        everything = {r["source"] for r in listed if r["source"]}
        self.key = sorted(r["url"] for r in listed)
        given = (roles(self.key) if roles else None) or {}
        said = {(acc.casefold(), n.casefold()): role for role, pairs in given.items() for acc, n in pairs}
        told = {(acc, role) for (acc, _), role in said.items()}
        # two mailboxes of an account with the same last name ("Drafts" and "Work/Drafts"): the role is the provider's or the upper one's
        first = {}
        for r in listed:
            u = urlsplit(r["url"])
            path = [unquote(p) for p in u.path.strip("/").split("/")]
            first.setdefault((u.netloc, path[-1].casefold()), []).append((not path[0].startswith("["), len(path), r["id"]))
        chief = {min(v)[2] for v in first.values()}
        for r in listed:
            u = urlsplit(r["url"])
            parts = [unquote(p) for p in u.path.strip("/").split("/")]
            top = "Notes" if parts[0] == "Notes" else parts[-1]
            acc, low = u.netloc.casefold(), top.casefold()
            if u.scheme == "local":
                acc = ""  # On My Mac: Mail names these without an account
            role = said.get((acc, low)) if r["id"] in chief else None
            role = role or ("all" if r["id"] in everything else None)
            if not role:
                role = NAMES.get(low)
                if (acc, role) in told and role in ("drafts", "trash", "junk", "sent"):
                    role = None  # Mail named this account's mailbox for that: a folder that is only called "Spam" is an ordinary one
            self.boxes[r["id"]] = {"account": u.netloc, "parts": parts, "name": top, "role": role or ""}

    def rows(self, where="1", args=()):
        sql = f"""select m.ROWID rowid, g.message_id_header mid, m.global_message_id gid, m.conversation_id conv, m.mailbox,
              coalesce(m.date_received, m.date_sent, 0) t, coalesce(m.subject_prefix,'') || s.subject subject, m.read,
              a.address addr, a.comment name, m.unsubscribe_type unsub, m.list_id_hash list,
              (select count(*) from attachments x where x.message = m.ROWID) files,
              (select group_concat(l.mailbox_id) from labels l where l.message_id = m.ROWID) labels
            from messages m join subjects s on s.ROWID = m.subject
            left join message_global_data g on g.ROWID = m.global_message_id
            left join addresses a on a.ROWID = m.sender left join summaries u on u.ROWID = m.summary
            where m.deleted = 0 and ({where}) order by t desc, m.ROWID desc"""
        out = []
        for r in self.db.execute(sql, args):
            d = dict(r)
            ids = [r["mailbox"]] + [int(x) for x in (r["labels"] or "").split(",") if x]
            d["names"] = [self.boxes[i]["name"] for i in ids if i in self.boxes]
            d["roles"] = [self.boxes[i]["role"] for i in ids if i in self.boxes]
            d["mid"] = (r["mid"] or "").strip("<>")
            out.append(d)
        return out

    @staticmethod
    def unique(rows):
        """One line per letter: the copy in INBOX or Sent wins over the same letter in All Mail."""
        best = {}
        for r in rows:
            old = best.get(r["gid"])
            if old is None or (old["roles"] == ["all"] and r["roles"] != ["all"]):
                best[r["gid"]] = r
        return sorted(best.values(), key=lambda r: -r["t"])

    def people(self, rowid, kind=None):
        return [r[0] for r in self.db.execute(
            "select a.address from recipients r join addresses a on a.ROWID = r.address where r.message = ? "
            + ("" if kind is None else f"and r.type = {int(kind)} ") + "order by r.type, r.position", (rowid,))]

    def public(self, r):
        box = next((n for n, role in zip(r["names"], r["roles"]) if role not in ("all", "extra")), r["names"][0] if r["names"] else "?")
        return {"id": r["mid"], "box": box, "date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(r["t"])),
                "from": f"{r['name']} <{r['addr']}>" if r["name"] else r["addr"] or "", "to": self.people(r["rowid"]),
                "subject": r["subject"], "unread": not r["read"], "attachments": r["files"]}

    def search(self, text=None, sender=None, to=None, subject=None, days=30, boxes=None, unread=False, limit=20, body=False):
        w, args = ["1"], []
        who = "exists (select 1 from recipients r join addresses p on p.ROWID = r.address where r.message = m.ROWID and (has(p.address, ?) or has(p.comment, ?)))"
        if days:
            w.append("m.date_received > ?"); args.append(time.time() - days * 86400)
        if sender:
            w.append("(has(a.address, ?) or has(a.comment, ?))"); args += [sender.casefold()] * 2
        if to:
            w.append(who); args += [to.casefold()] * 2
        if subject:
            w.append("has(s.subject, ?)"); args.append(subject.casefold())
        if unread:
            w.append("m.read = 0")
        want = {b.casefold() for b in boxes or []}

        def seen(r):
            return bool(({n.casefold() for n in r["names"]} | set(r["roles"])) & want) if want else not set(r["roles"]) & HIDDEN
        hit = f"""(has(s.subject, ?) or has(a.address, ?) or has(a.comment, ?) or has(u.summary, ?) or {who}
               or exists (select 1 from attachments x where x.message = m.ROWID and has(x.name, ?)))"""
        key = (text or "").casefold()
        found = [r for r in self.rows(" and ".join(w + ([hit] if text else [])), args + ([key] * 7 if text else [])) if seen(r)]
        no_text = 0
        if text and body:
            got = {r["gid"] for r in found}
            for r in self.unique([r for r in self.rows(" and ".join(w), args) if seen(r)]):
                if r["gid"] in got:
                    continue
                t = self.text(r)
                if t is None:
                    no_text += 1
                elif key in t.casefold():
                    found.append(r)
        found = self.unique(found)
        return {"total": len(found), "rows": [self.public(r) for r in found[:limit]], "errors": [], "noText": no_text}

    def find(self, mid):
        rows = self.rows("g.message_id_header in (?, ?)", (f"<{mid}>", mid))
        return sorted(rows, key=lambda r: bool(set(r["roles"]) & HIDDEN))

    def file(self, r):
        """The downloaded letter, or None. Mailbox names come from the server: the path must stay inside Mail's folder."""
        box = self.boxes.get(r["mailbox"])
        if not box or not box["account"] or any(p in ("", ".", "..") or "/" in p for p in [box["account"]] + box["parts"]):
            return None
        base = os.path.join(self.root, box["account"], *[p + ".mbox" for p in box["parts"]])
        n = r["rowid"] // 1000
        sub = os.path.join(*reversed(str(n))) if n else ""
        for tail in (".emlx", ".partial.emlx"):
            for f in glob.glob(os.path.join(glob.escape(base), "*", "Data", sub, "Messages", f"{r['rowid']}{tail}")):
                if os.path.realpath(f).startswith(os.path.realpath(self.root) + os.sep):
                    return f
        return None

    def raw(self, r):
        f = self.file(r)
        if not f:
            return None
        try:
            with open(f, "rb") as h:
                return h.read(int(h.readline()))
        except (OSError, ValueError):
            return None

    def text(self, r):
        raw = self.raw(r)
        return None if raw is None else plain(parse(raw))

    def thread(self, mid):
        first = self.find(mid)
        if not first:
            return None
        rows = self.rows("m.conversation_id = ?", (first[0]["conv"],)) if first[0]["conv"] else first
        rows = [r for r in rows if "trash" not in r["roles"]] or first
        out = []
        for r in reversed(self.unique(rows)):
            t = self.text(r)
            out.append(dict(self.public(r), body=None if t is None else unquoted(t)))
        return out

    def waiting(self, mine, days=30):
        """The last letter of each conversation decides: theirs and to me = I owe an answer; mine and a day old = they do."""
        mine = {m.casefold() for m in mine}
        last = {}
        for r in self.rows("m.date_received > ?", (time.time() - days * 86400,)):
            if not set(r["roles"]) & (HIDDEN | {"junk"}):
                last.setdefault(r["conv"] or -r["gid"], []).append(r)
        me, them, wrote = [], [], self.written_to(mine)
        for rows in last.values():
            r = self.unique(rows)[0]
            addr = (r["addr"] or "").casefold()
            if addr in mine:
                if time.time() - r["t"] > 86400 and [p for p in self.people(r["rowid"]) if p.casefold() not in mine]:
                    them.append(r)
            elif ("inbox" in r["roles"] and not r["unsub"] and not r["list"] and not ROBOT.search(addr)
                  and mine & {p.casefold() for p in self.people(r["rowid"], 0)} and self.personal(r, wrote)):
                me.append(r)
        order = lambda x: [self.public(r) for r in sorted(x, key=lambda r: -r["t"])]
        return {"me": order(me), "them": order(them)}

    def personal(self, r, wrote):
        """Someone I have written to, or a new sender whose letter does not call itself a mailing."""
        if (r["addr"] or "").casefold() in wrote:
            return True
        if self.letters_from(r["addr"], r["t"]) >= 3:
            return False
        raw = self.raw(r)
        msg = parse(raw) if raw else {}
        return not (msg.get("List-Unsubscribe") or msg.get("List-Id") or msg.get("Feedback-ID")
                    or str(msg.get("Precedence", "")).lower() in ("bulk", "list", "junk")
                    or str(msg.get("Auto-Submitted", "no")).lower() != "no")

    def written_to(self, mine):
        """Everyone I have ever written to."""
        mine = list(mine)
        marks = ",".join("?" * len(mine))
        rows = self.db.execute(f"""select distinct p.address from messages m join addresses a on a.ROWID = m.sender
            join recipients r on r.message = m.ROWID join addresses p on p.ROWID = r.address where a.address collate nocase in ({marks})""", mine)
        return {r[0].casefold() for r in rows if r[0]}

    def known_domains(self, mine):
        """Domains I write to, and my own."""
        return {org(x) for x in self.written_to(mine) | set(mine) if "@" in x}

    def letters_from(self, addr, before):
        return self.db.execute("select count(*) from messages m join addresses a on a.ROWID = m.sender where a.address = ? "
                               "and m.date_received < ?", (addr, before)).fetchone()[0]


ROBOT = re.compile(r"(no.?reply|do.?not.?reply|notification|mailer-daemon|postmaster|newsletter|bounce|automated|^(news|updates?|alerts?|marketing|promo)@)")


def parse(raw):
    return email.message_from_bytes(raw, policy=email.policy.default)


def part_text(msg, kind):
    try:
        part = msg.get_body((kind,))
        return part.get_content() if part else ""
    except Exception:  # a broken or half-downloaded letter is not an error of the search
        return ""


def plain(msg):
    t = part_text(msg, "plain")
    if t.strip():
        return t
    t = part_text(msg, "html")[:LONGEST]
    for tag in ("style", "script", "head"):
        t = without(t, tag)
    t = re.sub(r"(?i)<(br|/p|/div|/tr|/li)\b[^<>]*>", "\n", t)
    return re.sub(r"[ \t\xa0]+", " ", html.unescape(re.sub(r"<[^<>]+>", " ", t)))


LONGEST = 2_000_000


def without(t, tag):
    """Drop <tag>...</tag>. One pass, so a letter made of a million open tags cannot stop the program."""
    out, at, close = [], 0, re.compile(rf"(?i)</{tag}\s{{0,9}}>")
    for m in re.finditer(rf"(?i)<{tag}\b", t):
        if m.start() < at:
            continue
        end = close.search(t, m.end())
        if not end:
            break
        out += [t[at:m.start()], " "]
        at = end.end()
    return "".join(out) + t[at:]


def links(t):
    """(address, shown text) of every link, in one pass."""
    for piece in re.split(r"(?i)<a(?=\s)", t[:LONGEST])[1:]:
        tag, _, rest = piece[:20000].partition(">")
        m = re.search(r"(?i)\bhref\s{0,9}=\s{0,9}[\"']?(https?://[^\"'\s>]+)", tag)
        if m:
            yield m[1], re.split(r"(?i)</a\b", rest, maxsplit=1)[0][:2000]


def unquoted(t):
    lines = [l for l in t.replace("\r", "").split("\n") if not l.lstrip().startswith(">")]
    return re.sub(r"\n\s*\n\s*", "\n\n", "\n".join(lines)).strip()


def org(address):
    """Organisation's domain: the last two labels, three under co.il, com.au and the like."""
    d = address.rsplit("@", 1)[-1].strip(" .<>").casefold().split(".")
    n = 3 if len(d) > 2 and len(d[-1]) == 2 and d[-2] in ("co", "com", "org", "net", "ac", "gov", "edu", "muni") else 2
    return ".".join(d[-n:])


def skeleton(s):
    for a, b in (("rn", "m"), ("vv", "w"), ("0", "o"), ("1", "l"), ("i", "l"), ("5", "s"), ("-", "")):
        s = s.replace(a, b)
    return s


def near(a, b):
    """One letter changed, added, dropped, or two neighbours swapped."""
    if abs(len(a) - len(b)) > 1:
        return False
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    return a[i + 1:] == b[i + 1:] or a[i:] == b[i + 1:] or a[i + 1:] == b[i:] or (a[i:i + 2] == b[i:i + 2][::-1] and a[i + 2:] == b[i + 2:])


def written_by(server, by):
    """Is this Received line the work of the provider that signs its checks as `server`?"""
    if server == "icloud":
        return bool(re.fullmatch(r"p\d+-(?:mail[\w-]*-smtp|icloudmta-smtpin)-[\w-]+|[\w.-]+\.(icloud|me|apple)\.com", by))
    return bool(re.fullmatch(r"([\w-]+\.)*google\.com", by))


def results(msg):
    """spf, dkim, dmarc as our own mail provider wrote them. Anybody can write such a block into a letter, so it counts only
    where the provider puts its own: above it stand only the provider's own Received lines, and it is the first one there."""
    out, by, found = {}, [], None
    for k, v in msg.items():
        k = k.lower()
        if k not in ("received", "authentication-results"):
            continue
        v = re.sub(r"\([^()]*\)", " ", str(v)[:8000])
        if k == "received":
            if found:
                break
            m = re.search(r"\bby\s+([^\s;]+)", v)
            by.append(m[1].casefold() if m else "")
            continue
        head = v.split(";")[0].split()
        server = head[0].casefold() if head else ""
        kind = "icloud" if server.endswith(".icloud.com") else "google" if server in ("mx.google.com", "google.com") else None
        if found is None:
            # Google names its inner hops by a bare IPv6 address made from its private 10.x network (2002:aXX:...), often the only line above its block
            if not kind or not by or not all(written_by(kind, b) or (kind == "google" and re.fullmatch(r"2002:a[0-9a-f]{2}:[0-9a-f:]+", b)) for b in by):
                return {}
            found = server
        elif server != found and not (kind == "icloud" and found.endswith(".icloud.com")):
            break
        here = {}
        for m in re.finditer(r"\b(spf|dkim|dmarc)=(\w+)([^;]*)", v, re.I):
            want = {"dkim": r"header\.[di]", "spf": r"smtp\.mailfrom", "dmarc": r"header\.from"}[m[1].lower()]
            prop = re.search(want + r"=(\S{1,320})", m[3])
            here.setdefault(m[1].lower(), []).append((m[2].lower(), org(prop[1]) if prop else ""))
        for method, got in here.items():
            out.setdefault(method, got)
    return out


BRANDS = {"apple.com", "icloud.com", "google.com", "gmail.com", "paypal.com", "microsoft.com", "amazon.com", "cloudflare.com", "github.com"}


def check(raw, known, earlier):
    msg = parse(raw)
    name, addr = email.utils.parseaddr(str(msg.get("From", "")))
    name = name[:300]
    dom, notes = org(addr), []
    add = lambda level, text: notes.append({"level": level, "text": text})
    if len(msg.get_all("From", [])) > 1:
        add("high", "the letter has two senders in its header; mail programs may show different ones")
    auth = results(msg)
    state = {m: ("pass" if any(x == "pass" for x, _ in v) else v[0][0]) for m, v in auth.items()}
    if state.get("dmarc") == "pass" and ("pass", dom) not in auth["dmarc"]:
        state["dmarc"] = "pass for another domain"
    aligned = any(s == "pass" and d == dom for m in ("dkim", "spf") for s, d in auth.get(m, []))
    if not auth:
        add("medium", "no sender checks (SPF, DKIM, DMARC) by a provider aimail knows (iCloud, Google) in this letter, so the sender is not proven")
    elif state.get("dmarc") == "fail":
        add("high", f"DMARC failed: the letter was not sent by {dom}")
    elif state.get("dmarc") != "pass" and not aligned:
        add("medium", f"nothing proves that {dom} sent it: "
            + (", ".join(f"{m} {s}" + (f" for {auth[m][0][1]}" if auth[m][0][1] else "") for m, s in state.items())))
    shown = re.search(r"[\w.+-]+@([\w-]+\.)+\w+", name)
    if shown and org(shown[0]) != dom:
        add("high", f"the name shows {shown[0]}, the real address is {addr}")
    if dom.startswith("xn--") or ".xn--" in dom or not dom.isascii():
        add("medium", f"the domain has non-Latin letters: {dom}")
    if dom not in known | BRANDS:
        head, _, tail = dom.partition(".")
        for k in sorted(known | BRANDS):
            h, _, t = k.partition(".")
            if (skeleton(head) == skeleton(h) and len(h) > 3 and t == tail) or (len(h) > 4 and t == tail and near(head, h)):
                add("high", f"{dom} looks like {k}, but is another domain")
                break
    back = email.utils.parseaddr(str(msg.get("Reply-To", "")))[1]
    if back and org(back) != dom:
        add("low", f"answers go to another domain: {back}")
    for href, label in links(part_text(msg, "html")):
        t = re.sub(r"<[^<>]+>|\s", "", html.unescape(label))
        m = re.match(r"(?i)(?:https?://)?((?:[\w-]+\.)+[a-z]{2,})(?:[/:?#]|$)", t)
        try:
            host = urlsplit(html.unescape(href)).hostname or ""
        except ValueError:
            host = ""
        if m and org(m[1]) != org(host) and org(host) != dom:
            # shops count clicks through a foreign host; it matters when the shown name is one I trust, or the sender is unproven
            serious = org(m[1]) in known | BRANDS or not aligned and state.get("dmarc") != "pass"
            add("medium" if serious else "low", f"a link shows {m[1]} but opens {host}")
            break
    if not earlier:
        add("info", "first letter from this address")
    levels = {n["level"] for n in notes}
    return {"verdict": "danger" if "high" in levels else "caution" if "medium" in levels else "no warning signs",
            "from": f"{name} <{addr}>" if name else addr, "subject": str(msg.get("Subject", "")), "auth": state, "notes": notes}
