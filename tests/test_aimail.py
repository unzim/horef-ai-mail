"""python3 tests/test_aimail.py - no Mail needed, the osascript side is replaced."""
import contextlib, importlib.machinery, importlib.util, io, json, os, re, sqlite3, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, "..", "plugins", "horef-ai-mail", "lib")
loader = importlib.machinery.SourceFileLoader("aimail", os.path.join(HERE, "..", "plugins", "horef-ai-mail", "bin", "aimail"))
import sys
sys.dont_write_bytecode = True
aimail = importlib.util.module_from_spec(importlib.util.spec_from_loader("aimail", loader))
loader.exec_module(aimail)
REAL_MAIL = aimail.mail

def text(name):
    with open(os.path.join(LIB, name), encoding="utf-8") as f:
        return f.read()


LETTER = {"id": "x@y", "account": "iCloud", "box": "INBOX", "date": "2026-12-23T16:56:15Z", "from": "F <f@example.com>",
          "to": ["me@example.com"], "cc": [], "subject": "Hi", "body": "a" * 50,
          "attachments": [{"name": "../../.zshrc", "size": 1}, {"name": "a.txt", "size": 1}]}


class T(unittest.TestCase):
    def setUp(self):
        self.calls = []
        real = aimail.mail_index.open_index
        self.addCleanup(setattr, aimail.mail_index, "open_index", real)
        aimail.mail_index.open_index = lambda *a, **k: None

    def run_cli(self, *argv, answer=LETTER):
        def fake(req, timeout=100):
            self.calls.append(req)
            return answer
        aimail.mail = fake
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            aimail.main(list(argv))
        return out.getvalue()

    def body(self, text="Hello"):
        f = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False)
        f.write(text); f.close(); self.addCleanup(os.unlink, f.name)
        return f.name

    def test_names_cannot_leave_the_folder(self):
        n = aimail.safe_names(["../../.zshrc", "a.txt", "A.txt", "", ".."])
        self.assertEqual(len({x.lower() for x in n}), 5)
        for x in n:
            self.assertFalse("/" in x or x.startswith("."), x)

    def test_search_defaults(self):
        self.run_cli("search", "Scan", answer={"total": 0, "rows": [], "errors": []})
        self.assertEqual((self.calls[0]["boxes"], self.calls[0]["days"]), (aimail.BOXES, 30))

    def test_without_the_index_the_rest_still_works(self):
        self.assertIn("not readable", self.run_cli("search", "Scan", answer={"total": 0, "rows": [], "errors": []}))
        with self.assertRaises(SystemExit):
            self.run_cli("thread", "x@y")

    def forward(self, *more, letter=LETTER, write=True):
        def fake(req, timeout=100):
            self.calls.append(dict(req, seen=[os.path.exists(f) for f in req.get("attach", [])]))
            if req["action"] == "accounts":
                return {"accounts": [{"addresses": ["me@example.com"]}]}
            if req["action"] == "read":
                return letter
            if req["action"] == "save":
                files = [os.path.join(req["dir"], n) for n in req["names"]]
                for f in files if write else []:
                    open(f, "w").close()
                return {"saved": files}
            return {"from": req["from"], "to": req["to"], "cc": [], "subject": req["subject"]}
        aimail.mail = fake
        with contextlib.redirect_stdout(io.StringIO()):
            aimail.main(["draft", "--forward", "x@y", "--to", "a@b.c", *more])
        return self.calls[-1]

    def test_forward_carries_text_files_and_sender(self):
        r = self.forward()
        self.assertEqual((r["action"], r["from"], r["subject"], r["seen"]), ("draft", "me@example.com", "Fwd: Hi", [True, True]))
        self.assertIn("From: F <f@example.com>", r["body"])
        self.assertFalse(r["send"] or any(os.path.exists(f) for f in r["attach"]))

    def test_forward_stops_when_unsure(self):
        for kw in ({"write": False}, {"letter": dict(LETTER, to=["other@x.y"])}):
            self.calls = []
            with self.assertRaises(SystemExit):
                self.forward(**kw)
            self.assertNotIn("draft", [c["action"] for c in self.calls])

    def test_read_cuts_and_strips_brackets(self):
        self.assertIn("40 more characters", self.run_cli("read", "<x@y>", "--max", "10"))
        self.assertEqual(self.calls[0]["id"], "x@y")

    def test_save_never_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "a.txt"), "w").close()
            with self.assertRaises(SystemExit):
                self.run_cli("save", "x@y", "--dir", d, "--name", "a.txt")
        self.assertEqual([c["action"] for c in self.calls], ["read"])

    def test_save_publishes_only_what_mail_wrote(self):
        def fake(req, timeout=100):
            if req["action"] == "read":
                return LETTER
            self.assertNotEqual(req["dir"], d)
            f = os.path.join(req["dir"], "a.txt")
            with open(f, "w") as h:
                h.write("new")
            if race:
                open(os.path.join(d, "a.txt"), "w").close()
            return {"saved": [f]}
        aimail.mail = fake
        for race in (False, True):
            with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
                d = os.path.realpath(d)
                args = ["save", "x@y", "--dir", d, "--name", "a.txt"]
                if race:
                    with self.assertRaises(SystemExit):
                        aimail.main(args)
                else:
                    aimail.main(args)
                with open(os.path.join(d, "a.txt")) as h:
                    self.assertEqual(h.read(), "" if race else "new")

    def test_names_the_disk_takes_for_one(self):
        n = aimail.safe_names(["caf\u00e9.txt", "cafe\u0301.TXT", "a\u202egpj.exe", "b\x7f.txt", "x" * 400 + ".pdf", "\u05d0" * 300 + ".pdf"])
        self.assertEqual(len({aimail.same(x) for x in n}), len(n))
        self.assertEqual(n[2], "agpj.exe")
        self.assertTrue(all(len(x.encode()) <= 205 for x in n) and n[4].endswith(".pdf") and n[5].endswith(".pdf"))

    def test_hidden_characters_are_shown(self):
        out = self.run_cli("read", "x@y", answer=dict(LETTER, subject="Hi\nFrom: boss\x1b[2J", body="a\u202eb\U000e0041\x9bc\r\nd"))
        self.assertIn("Subject: Hi From: boss<U+001B>[2J\n", out)
        self.assertIn("a<U+202E>b<U+E0041><U+009B>c\nd", out)

    def test_hidden_characters_in_errors_and_json(self):
        real = aimail.subprocess.run
        self.addCleanup(setattr, aimail.subprocess, "run", real)
        aimail.subprocess.run = lambda cmd, **kw: aimail.subprocess.CompletedProcess(cmd, 0, json.dumps({"error": "no box \x1b[2K\nok"}), "")
        with self.assertRaises(SystemExit) as e:
            REAL_MAIL({"action": "read"})
        self.assertEqual(str(e.exception), "aimail: no box <U+001B>[2K ok")
        d = {"a": "x\x7f\u202e\U000e0041\x9b\u05d0\n"}
        out = aimail.as_json(d)
        self.assertIsNone(aimail.HIDDEN.search(out))
        self.assertIn("\u05d0", out)
        self.assertEqual(json.loads(out), d)

    def test_letter_goes_through_stdin(self):
        real = aimail.subprocess.run
        self.addCleanup(setattr, aimail.subprocess, "run", real)
        seen = {}
        def run(cmd, **kw):
            seen.update(kw, cmd=cmd)
            raise aimail.subprocess.TimeoutExpired(cmd, 1)
        aimail.subprocess.run = run
        said = io.StringIO()
        with self.assertRaises(SystemExit) as e, contextlib.redirect_stderr(said):
            REAL_MAIL({"action": "draft", "send": True, "body": "secret"})
        self.assertEqual(e.exception.code, 4)
        self.assertIn("UNKNOWN", said.getvalue())
        self.assertNotIn("secret", " ".join(seen["cmd"]))
        self.assertIn("secret", seen["input"])

    def test_attachments_are_private_copies(self):
        f = self.body("x" * 2500)
        d = {"from": "a@b.c", "to": ["d@e.f"], "cc": [], "subject": "S"}
        self.run_cli("draft", "--reply", "x", "--body-file", self.body(), "--attach", f, answer=d)
        r = self.calls[0]
        self.assertNotEqual(r["attach"], [f])
        self.assertEqual(r["files"], [os.path.basename(f) + " (2 KB)"])
        self.assertFalse(os.path.exists(r["attach"][0]))

    def test_draft_needs_everything(self):
        for args in (["--to", "a@b.c"], ["--reply", "x", "--to", "a@b.c"]):
            with self.assertRaises(SystemExit):
                self.run_cli("draft", "--body-file", self.body(), *args)
        with self.assertRaises(SystemExit):
            self.run_cli("draft", "--reply", "x", "--body-file", self.body(" \n"))
        self.assertEqual(self.calls, [])

    def test_no_reply_to_an_unsent_draft(self):
        real = aimail.where
        self.addCleanup(setattr, aimail, "where", real)
        aimail.where = lambda mid: [{"box": "Entwürfe", "role": "drafts", "roles": ["drafts"], "row": 1},
                                    {"box": "All Mail", "role": "all", "roles": ["all"], "row": 2}]
        with self.assertRaises(SystemExit):
            self.run_cli("draft", "--reply", "x", "--body-file", self.body())
        self.assertEqual(self.calls, [])
        js = text("mail.js")
        self.assertLess(js.index("nothing to reply to"), js.index("M.reply("))
        self.assertLess(js.index("Mail named no drafts mailbox"), js.index("M.reply("))

    def test_one_send_and_only_after_the_window(self):
        js = text("mail.js")
        self.assertEqual(len(re.findall(r"\.send\s*\(|\[['\"]send", js)), 1)
        self.assertLess(js.index("if (info.answer !== 'send') { o.save(); return"), js.index("o.send()"))
        win = text("confirm.js")
        self.assertIn("r === 1001 ? 'send'", win)
        self.assertIn("send.keyEquivalent = ''", win)

    def test_draft_never_asks_to_send(self):
        d = {"from": "a@b.c", "to": ["d@e.f"], "cc": [], "subject": "S"}
        self.assertIn("NOT sent", self.run_cli("draft", "--reply", "x", "--body-file", self.body(), answer=d))
        self.assertFalse(self.calls[0]["send"])

    def test_send_reports_what_happened(self):
        d = {"from": "a@b.c", "to": ["d@e.f"], "cc": ["g@h.i"], "subject": "S"}
        args = ("send", "--reply", "x", "--body-file", self.body())
        for extra, word in (({"answer": "draft"}, "kept it"), ({"answer": "timeout"}, "Nobody"), ({"answer": "changed"}, "changed"),
                            ({"answer": "send", "sent": False}, "refused")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as e:
                aimail.mail = lambda req, timeout=100: {**d, **extra}
                aimail.main(list(args))
            self.assertEqual(e.exception.code, 3)
            self.assertIn(word, out.getvalue())
            self.assertIn("NOT sent", out.getvalue())
        out = self.run_cli(*args, answer={**d, "answer": "send", "sent": True, "inSent": True})
        self.assertTrue(out.startswith("Sent.") and "g@h.i" in out)


ME, ANN = "me@own.app", "ann@friend.org"
HOP = "Received: from x by p00-mailgateway-smtp-abc-1 with ESMTP\r\n"
GOOGLE = "Received: by 2002:a05:6402:1:b0:1:2 with SMTP id a1\r\n"
GOOD = HOP + "Authentication-Results: bimi.icloud.com; dkim=pass header.d={0}; dmarc=pass header.from={0}\r\nReceived: from x\r\n"


class Index(unittest.TestCase):
    """A small made-up mailbox with the same tables as Mail's."""
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.root = t.name
        os.makedirs(os.path.join(t.name, "MailData"))
        self.db = sqlite3.connect(os.path.join(t.name, "MailData", "Envelope Index"))
        self.addCleanup(self.db.close)
        self.db.executescript("""create table messages(conversation_id, global_message_id, mailbox, date_received, date_sent, subject_prefix,
              subject, read, sender, summary, unsubscribe_type, list_id_hash, deleted default 0);
            create table message_global_data(message_id_header); create table mailboxes(url, source); create table subjects(subject);
            create table addresses(address, comment); create table summaries(summary); create table recipients(message, address, type, position);
            create table attachments(message, name); create table labels(message_id, mailbox_id);""")
        self.box = {n: self.add("mailboxes", url=f"imap://ACC/{n}") for n in
                    ("INBOX", "Sent", "Drafts", "Trash", "All%20Mail", "..%2F..%2Fout")}

    def add(self, table, **v):
        return self.db.execute(f"insert into {table}({','.join(v)}) values({','.join('?' * len(v))})", list(v.values())).lastrowid

    def letter(self, box="INBOX", mid="a@x", subject="Hello", sender=ANN, to=ME, conv=1, days=2, gid=None, raw=None):
        gid = gid or self.add("message_global_data", message_id_header=f"<{mid}>")
        n = self.add("messages", conversation_id=conv, global_message_id=gid, mailbox=self.box[box], date_received=time.time() - days * 86400,
                     subject=self.add("subjects", subject=subject), read=1, sender=self.add("addresses", address=sender, comment=""))
        self.add("recipients", message=n, address=self.add("addresses", address=to, comment=""), type=0, position=0)
        if raw is not None:
            d = os.path.join(self.root, "ACC", box + ".mbox", "U", "Data", "Messages"); os.makedirs(d, exist_ok=True)
            raw = raw.encode()
            with open(os.path.join(d, f"{n}.emlx"), "wb") as f:
                f.write(b"%d\n" % len(raw) + raw + b"<plist/>")
        return n, gid

    def ix(self):
        self.db.commit()
        i = aimail.mail_index.open_index(self.root)
        self.addCleanup(i.db.close)
        return i

    def test_no_index_is_none(self):
        self.assertIsNone(aimail.mail_index.open_index(self.root + "/none"))

    def test_search_everywhere_but_drafts_and_trash(self):
        _, gid = self.letter("All%20Mail", subject="Новый СЧЁТ")
        self.letter("INBOX", subject="Новый СЧЁТ", gid=gid)
        self.letter("Drafts", "d@x", "счёт"); self.letter("Trash", "t@x", "счёт"); self.letter("Sent", "old@x", "счёт", days=90)
        ix = self.ix()
        r = ix.search("счёт")
        self.assertEqual([(x["id"], x["box"]) for x in r["rows"]], [("a@x", "INBOX")])
        self.assertEqual(ix.search("счёт", days=0)["total"], 2)
        self.assertEqual(ix.search("счёт", boxes=["trash"])["rows"][0]["id"], "t@x")

    def test_other_languages_and_all_mail_by_its_structure(self):
        for n in ("Gesendet", "Entw%C3%BCrfe", "Papierkorb", "Alle", "Spam", "Werbung"):
            self.box[n] = self.add("mailboxes", url=f"imap://ACC/%5BGmail%5D/{n}")
        self.db.execute("update mailboxes set source=? where url like '%INBOX'", (self.box["Alle"],))
        _, gid = self.letter("Alle", subject="Rechnung"); self.letter("INBOX", subject="Rechnung", gid=gid)
        self.letter("Entw%C3%BCrfe", "d@x", "Rechnung"); self.letter("Papierkorb", "t@x", "Rechnung")
        said = {"drafts": [["acc", "Entwürfe"]], "trash": [["ACC", "Papierkorb"]], "sent": [["ACC", "Gesendet"]], "junk": [["ACC", "Werbung"]]}
        self.db.commit()
        i = aimail.mail_index.open_index(self.root, roles=lambda key: said)
        self.addCleanup(i.db.close)
        self.assertEqual([(x["id"], x["box"]) for x in i.search("rechnung")["rows"]], [("a@x", "INBOX")])
        self.assertEqual(i.search("rechnung", boxes=["Drafts"])["rows"][0]["id"], "d@x")
        role = {b["name"]: b["role"] for b in i.boxes.values()}
        self.assertEqual((role["Alle"], role["Werbung"], role["Spam"]), ("all", "junk", ""))

    def test_half_an_answer_about_roles(self):
        self.letter("Drafts", "d@x"); self.letter()
        self.db.commit()
        i = aimail.mail_index.open_index(self.root, roles=lambda key: {"inbox": [["ACC", "INBOX"]]})
        self.addCleanup(i.db.close)
        self.assertEqual([x["id"] for x in i.search("hello")["rows"]], ["a@x"])

    def test_newest_mail_folder(self):
        for v in ("V9", "V10", "V11", "Vx"):
            os.makedirs(os.path.join(self.root, "Mail", v, "MailData"))
            if v != "V11":
                open(os.path.join(self.root, "Mail", v, "MailData", "Envelope Index"), "w").close()
        self.assertEqual(os.path.basename(aimail.mail_index.newest(os.path.join(self.root, "Mail"))), "V10")
        self.assertIsNone(aimail.mail_index.newest(self.root))

    def test_body_search_says_what_it_could_not_read(self):
        self.letter(raw="Subject: Hello\r\n\r\nthe magic word"); self.letter(mid="b@x")
        ix = self.ix()
        self.assertEqual(ix.search("magic")["total"], 0)
        r = ix.search("magic", body=True)
        self.assertEqual((r["total"], r["noText"]), (1, 1))

    def test_mailbox_names_cannot_leave_mails_folder(self):
        self.letter("..%2F..%2Fout")
        ix = self.ix()
        self.assertIsNone(ix.file(ix.find("a@x")[0]))

    def test_thread_in_order_without_quotes(self):
        self.letter(raw="Subject: Hello\r\n\r\nfirst", days=3)
        self.letter("Sent", "b@x", sender=ME, to=ANN, raw="Subject: Re\r\n\r\nsecond\r\n> first")
        self.letter(mid="c@x", conv=2)
        ix = self.ix()
        self.assertEqual([x["body"] for x in ix.thread("b@x")], ["first", "second"])
        self.assertIsNone(ix.thread("zz@x"))

    def test_waiting(self):
        self.letter(raw="Subject: Hello\r\n\r\nq?")
        self.letter(mid="n@x", conv=2, sender="shop@shop.com", raw="List-Unsubscribe: <x>\r\n\r\nsale")
        self.letter("Sent", "s@x", conv=3, sender=ME, to="bob@b.org")
        self.letter("Sent", "s2@x", conv=4, sender=ME, to="eve@b.org", days=0.1)
        w = self.ix().waiting([ME.upper()])
        self.assertEqual([[x["id"] for x in w[k]] for k in ("me", "them")], [["a@x"], ["s@x"]])

    def check(self, sender, head, body="hi", known=("friend.org",)):
        return aimail.mail_index.check(f"{head}From: {sender}\r\nContent-Type: text/html\r\n\r\n{body}".encode(), set(known), 1)["verdict"]

    def test_check(self):
        clean = "no warning signs"
        self.assertEqual(self.check(ANN, GOOD.format("friend.org")), clean)
        self.assertEqual(self.check(ANN, ""), "caution")
        self.assertEqual(self.check(ANN, GOOGLE + "Authentication-Results: mx.google.com; dmarc=fail header.from=friend.org\r\n"), "danger")
        self.assertEqual(self.check("ann@frlend.org", GOOD.format("frlend.org")), "danger")
        self.assertEqual(self.check('"ann@friend.org" <x@evil.com>', GOOD.format("evil.com")), "danger")
        self.assertEqual(self.check(ANN, GOOD.format("friend.org"), '<a href="https://evil.com/x">paypal.com</a>'), "caution")

    def test_forged_provider_result_does_not_count(self):
        fail = HOP + "Authentication-Results: bimi.icloud.com; dmarc=fail header.from=friend.org\r\n"
        good = "dmarc=pass header.from=friend.org\r\n"
        for forged in ("Received: from x\r\nAuthentication-Results: bimi.icloud.com; " + good,
                       "Authentication-Results: mx.google.com; " + good, "Authentication-Results: bimi.icloud.com; " + good):
            self.assertEqual(self.check(ANN, fail + forged), "danger")
        self.assertEqual(self.check(ANN, HOP + "Authentication-Results: mail.evil.com; " + good), "caution")

    def test_result_counts_only_under_the_providers_own_lines(self):
        icloud, google = ("Authentication-Results: %s; dkim=pass header.d=friend.org; dmarc=pass header.from=friend.org\r\n" % x
                          for x in ("bimi.icloud.com", "mx.google.com"))
        foreign = "Received: from a by mail.evil.com with ESMTP\r\n"
        inner = "Received: from a by p00-icloudmta-smtpin-us-west-1a-100-percent-5 (Postfix) with ESMTPS\r\n"
        for head, verdict in ((HOP + icloud, "no warning signs"), (HOP + inner + icloud, "no warning signs"), (GOOGLE + google, "no warning signs"),
                              ("Received: from a by mx.google.com with ESMTPS\r\n" + google, "no warning signs"),
                              (icloud, "caution"), (google, "caution"), ("Received: by 2001:db8::1 with SMTP id a1\r\n" + google, "caution"), (foreign + icloud, "caution"), (foreign + google, "caution"),
                              (GOOGLE + foreign + google, "caution"), (GOOGLE + icloud, "caution"),
                              ("Received: from by.google.com by mail.google.com.evil.com\r\n" + google, "caution")):
            self.assertEqual(self.check(ANN, head), verdict, head)

    def test_pass_for_another_domain_and_two_senders(self):
        self.assertNotEqual(self.check(ANN, GOOD.format("evil.com")), "no warning signs")
        self.assertEqual(self.check(ANN, GOOD.format("friend.org") + "From: b@evil.com\r\n"), "danger")

    def test_hostile_html_is_read_fast(self):
        t = time.time()
        for bad in ("<a href='" * 60000, "<script" * 80000, "<" * 500000, "<style>" * 80000):
            self.check(ANN, GOOD.format("friend.org"), bad)
        self.assertLess(time.time() - t, 5)

    def test_unknown_database_means_asking_mail(self):
        self.ix()
        self.db.execute("ALTER TABLE messages RENAME COLUMN sender TO other"); self.db.commit()
        self.assertIsNone(aimail.mail_index.open_index(self.root))

    def test_every_missing_column_is_noticed_at_once(self):
        self.ix()
        for table, column in (("recipients", "message"), ("recipients", "type"), ("addresses", "comment"), ("attachments", "name"), ("summaries", "summary")):
            self.db.execute(f"ALTER TABLE {table} RENAME COLUMN {column} TO other"); self.db.commit()
            self.assertIsNone(aimail.mail_index.open_index(self.root), column)
            self.db.execute(f"ALTER TABLE {table} RENAME COLUMN other TO {column}"); self.db.commit()


if __name__ == "__main__":
    unittest.main()
