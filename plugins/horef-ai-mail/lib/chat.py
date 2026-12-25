"""Sending with the question in the chat: a small MCP server that Claude Code starts with the plugin (stdio, no network).

prepare_letter works out the letter and returns it; nothing is made in Mail yet. send_letter takes exactly those fields, builds
the letter in Mail, compares what Mail really holds with them and only then sends. It is marked so that Claude Code asks the
person on every call, in every permission mode, and shows them the fields; whatever differs from the prepared letter is refused.
"""
import argparse, contextlib, importlib.machinery, importlib.util, io, json, os, re, secrets, shutil, signal, sys, tempfile, threading, time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.realpath(__file__))
VERSION = "0.2.1"
ASKS_SINCE = (2, 1, 246)  # older versions may not ask on every call
KEEP = 1800  # seconds a prepared letter can still be sent
# the request in the chat shows these as they are, so a letter that carries them goes only through the window, which names them
HIDDEN = re.compile("[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2028-\u202e\u200b"
                    "\u2060-\u206f\u3164\ufeff\uffa0\ufff9-\ufffc\U000e0000-\U000e0fff]")
STRICT = re.compile("[\u200c-\u200f\n\t]")
MARKS = re.compile("[\u200e\u200f]")  # in a text they can reorder what is seen; joiners stay, emoji need them
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
TMP = "aimail-chat-"
DISGUISED = ("the letter has hidden characters or an address that is not plain Latin. Tell the user; "
             "it can be sent only through the window on the Mac (aimail send), which shows them")
FIELDS = ("letter", "from", "to", "cc", "bcc", "subject", "text", "quoted", "files")


def load():
    loader = importlib.machinery.SourceFileLoader("aimail", os.path.join(HERE, "..", "bin", "aimail"))
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader("aimail", loader))
    loader.exec_module(m)
    return m


class Stop(BaseException):
    """The server was told to end. Not a SystemExit: quiet() would turn that into an ordinary error."""


def stop(*_):
    raise Stop


aimail = load()
strings = {"type": "array", "items": {"type": "string"}}
TOOLS = [
    {"name": "prepare_letter", "title": "Prepare a letter",
     "description": "First step of sending an email from Apple Mail: returns the exact fields for send_letter. Nothing is "
                    "saved or sent. A reply needs reply + body; a forward needs forward + to; a new letter needs to, subject, from, body.",
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "reply": {"type": "string", "description": "Message-ID to answer"}, "forward": {"type": "string", "description": "Message-ID to pass on"},
         "all": {"type": "boolean", "description": "answer everybody"}, "to": strings, "subject": {"type": "string"},
         "from": {"type": "string", "description": "one of Mail's own addresses; a reply picks it by itself"},
         "body": {"type": "string"}, "attach": dict(strings, description="absolute paths")}}},
    {"name": "send_letter", "title": "Send this email",
     "description": "Sends the prepared email. The person is asked in the chat and sees these fields, so copy every field from "
                    "prepare_letter unchanged. Use only when the user asked to send.",
     "_meta": {"anthropic/requiresUserInteraction": True},
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["letter", "from", "to", "subject", "text"], "properties": {
         "letter": {"type": "string", "description": "the number prepare_letter gave this letter"},
         "from": {"type": "string"}, "to": strings, "cc": strings, "bcc": strings, "subject": {"type": "string"}, "text": {"type": "string"},
         "quoted": {"type": "string"}, "files": strings}}},
]


def quiet(work, *args, **kw):
    """aimail talks to a shell: its prints and exits become the text of an error here, stdout belongs to the protocol."""
    said = io.StringIO()
    try:
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            return work(*args, **kw)
    except SystemExit as e:
        raise RuntimeError(e.code if isinstance(e.code, str) else said.getvalue().strip() or "aimail stopped")


def check(name, args):
    kinds = next(t for t in TOOLS if t["name"] == name)["inputSchema"]["properties"]
    for k, v in args.items():
        kind = kinds.get(k, {}).get("type")
        if v is None or not kind:
            continue
        if not (isinstance(v, list) and all(isinstance(x, str) for x in v) if kind == "array" else isinstance(v, {"string": str, "boolean": bool}[kind])):
            raise RuntimeError(f"NOT sent: {k} must be " + {"array": "a list of strings", "string": "a string", "boolean": "true or false"}[kind])


def plain(text):
    return (text or "").replace("\r\n", "\n").replace("\r", "\n")


def shown(d, body, files):
    """The fields the person will see. The old letter under an answer is named by its size and its ends."""
    text, quoted = plain(d["text"]).strip(), ""
    body = plain(body).strip()
    if body and text.startswith(body):
        text, rest = body, text[len(body):].strip()
        if len(rest) > 600:
            ends = [" ".join(x.split()) for x in (rest[:200], rest[-120:])]
            quoted = f"{len(rest)} characters of the earlier letter follow, from: {ends[0]} ... to: {ends[1]}"
        else:
            quoted = rest
    out = {"from": d["from"], "to": d["to"], "cc": d["cc"], "bcc": d["bcc"], "subject": d["subject"], "text": text, "quoted": quoted, "files": files}
    out = {k: v for k, v in out.items() if v or k in ("from", "to", "subject", "text")}
    narrow = [out["from"], out["subject"], *out["to"], *out.get("cc", []), *out.get("bcc", []), *files]
    if MARKS.search(text) or HIDDEN.search(plain(d["text"]).replace("\n", " ")) or any(HIDDEN.search(x) or STRICT.search(x) for x in narrow) \
            or not all(x.isascii() for x in (*out["to"], *out.get("cc", []), *out.get("bcc", []))):
        raise RuntimeError(DISGUISED)
    return out


def key(fields):
    """Equal only for equal letters; an empty optional field is the same as none."""
    return json.dumps({k: fields[k] for k in FIELDS if fields.get(k)}, sort_keys=True, ensure_ascii=False)


class Chat:
    def __init__(self):
        self.asks, self.ready, self.over = False, {}, False

    def forget(self, k):
        p = self.ready.pop(k, None)
        if p:
            p["timer"].cancel()
            shutil.rmtree(p["tmp"], ignore_errors=True)

    def prepare(self, q):
        a = argparse.Namespace(cmd="send", reply=q.get("reply"), forward=q.get("forward"), to=q.get("to") or [], subject=q.get("subject"),
                               sender=q.get("from"), all=bool(q.get("all")), attach=q.get("attach") or [], box=None)
        body = plain(q.get("body")).rstrip()
        tmp = tempfile.mkdtemp(prefix=TMP)
        try:
            req = dict(quiet(aimail.compose, a, body, tmp), send=False, look=True)
            d = quiet(aimail.mail, req)
            if HIDDEN.search(body.replace("\n", " ")):  # Mail's text comes back without some of them
                raise RuntimeError(DISGUISED)
            # the number ties the question to this letter: two letters can look alike and differ in a file or in the quoted part
            fields = {"letter": secrets.token_hex(3), **shown(d, "" if a.forward else body, req["files"])}  # who gets a forward has not seen the old letter: show it whole
            k = key(fields)
            timer = threading.Timer(KEEP, self.forget, [k])
            timer.daemon = True
            self.ready[k] = {"at": time.time(), "tmp": tmp, "req": req, "plan": d, "timer": timer}
            timer.start()
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        return "Not sent yet. Call send_letter with exactly these fields; the user is asked in the chat:\n" + json.dumps(fields, ensure_ascii=False, indent=1)

    def send(self, q):
        if not self.asks:
            raise RuntimeError("this program does not promise to ask the user before a tool runs (Claude Code "
                               + ".".join(map(str, ASKS_SINCE)) + " or newer does). NOT sent. Use `aimail send`, which opens a window on the Mac")
        if set(q) - set(FIELDS):
            raise RuntimeError("NOT sent: unknown fields " + ", ".join(sorted(map(repr, set(q) - set(FIELDS)))))
        k = key(q)
        p = self.ready.pop(k, None)  # one question, one letter
        if p:
            p["timer"].cancel()
        if not p or time.time() - p["at"] > KEEP:
            if p:
                shutil.rmtree(p["tmp"], ignore_errors=True)
            raise RuntimeError("NOT sent: these fields are not those of a letter prepared in the last 30 minutes. Call prepare_letter and copy its fields unchanged")
        try:
            d = quiet(aimail.mail, dict(p["req"], look=False, send=True, expect=p["plan"]), timeout=200)
        except RuntimeError as e:
            raise e if "UNKNOWN" in str(e) or "NOT sent" in str(e) else RuntimeError(f"{e}. NOT sent")
        finally:
            shutil.rmtree(p["tmp"], ignore_errors=True)
        if not d.get("sent"):
            what = ", ".join(d.get("differs") or [])
            raise RuntimeError({"changed": f"Mail built a different letter than the one shown{' (' + what + ')' if what else ''}. "}.get(d.get("answer"), "Mail refused to send. ") + "NOT sent, it is in Drafts")
        said = "Sent." if d.get("inSent") else "Given to Mail, not seen in Sent yet: check Outbox. Do not send it again."
        try:
            return said + aimail.tidy(d)
        except Stop:  # the letter has left: say so, then end
            self.over = True
            return said + " Mail may have kept a copy in Drafts: delete it there, do not send it."

    def answer(self, m):
        method, p = m.get("method"), m.get("params")
        p = p if isinstance(p, dict) else {}
        if method == "initialize":
            who = p.get("clientInfo") if isinstance(p.get("clientInfo"), dict) else {}
            v = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", str(who.get("version")))  # a pre-release may lack the question
            self.asks = who.get("name") == "claude-code" and bool(v) and tuple(map(int, v.groups())) >= ASKS_SINCE
            return {"protocolVersion": p.get("protocolVersion") if p.get("protocolVersion") in PROTOCOLS else PROTOCOLS[0], "capabilities": {"tools": {}},
                    "serverInfo": {"name": "horef-ai-mail", "version": VERSION}}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "tools/call":
            work = {"prepare_letter": self.prepare, "send_letter": self.send}.get(str(p.get("name")))
            if work:
                try:
                    args = p.get("arguments")
                    args = args if isinstance(args, dict) else {}
                    check(p["name"], args)
                    text, bad = work(args), False
                except Exception as e:
                    text, bad = str(e) or type(e).__name__, True
                return {"content": [{"type": "text", "text": text}], "isError": bad}
        return None


def sweep():
    """Copies left by a server that was killed."""
    for d in os.scandir(tempfile.gettempdir()):
        try:
            if d.name.startswith(TMP) and d.is_dir(follow_symlinks=False) and time.time() - d.stat().st_mtime > 2 * KEEP:
                shutil.rmtree(d.path, ignore_errors=True)
        except OSError:
            pass


def say(m):
    sys.stdout.write(json.dumps(m) + "\n")
    sys.stdout.flush()


def main():
    signal.signal(signal.SIGTERM, stop)  # so that the copies below go away
    chat = Chat()
    sweep()
    try:
        for line in sys.stdin:
            try:
                m = json.loads(line)
            except ValueError:
                say({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "not JSON"}})
                continue
            if not isinstance(m, dict) or "id" not in m or "method" not in m:
                continue
            try:
                r = chat.answer(m)
            except Stop:
                p = m.get("params")
                if isinstance(p, dict) and p.get("name") == "send_letter":
                    say({"jsonrpc": "2.0", "id": m["id"], "result": {"isError": True, "content": [{"type": "text", "text":
                        "The server was ended, so it is UNKNOWN whether the letter was sent. Look in Sent, Outbox and Drafts before you try again"}]}})
                raise
            except Exception as e:
                r = None
                print(f"aimail: {type(e).__name__}", file=sys.stderr)
            out = {"jsonrpc": "2.0", "id": m["id"], **({"result": r} if r is not None else {"error": {"code": -32601, "message": "unknown method or tool"}})}
            say(out)
            if chat.over:
                break
    except Stop:
        pass
    finally:
        for k in list(chat.ready):
            chat.forget(k)


if __name__ == "__main__":
    main()
