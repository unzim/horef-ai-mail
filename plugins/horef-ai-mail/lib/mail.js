// Apple Mail side of aimail (JXA). Reads a JSON request from stdin (arguments of a process are visible to others), prints JSON.
// A letter leaves only through finish(), and only when it is the very letter (expect) that the person allowed: in the chat
// (chat.py) or with a click on Send in the window of confirm.js. Until then nothing exists in Mail that could be changed.
function run() {
  ObjC.import('Foundation');
  const input = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile;
  const q = JSON.parse($.NSString.alloc.initWithDataEncoding(input, $.NSUTF8StringEncoding).js), M = Application('Mail');
  if (!M.running()) return JSON.stringify({ error: 'Mail is not running: open -g -a Mail' });
  const iso = d => { try { return d.toISOString(); } catch (e) { return ''; } };
  const own = () => [].concat(...M.accounts().map(a => a.emailAddresses() || [])).map(s => s.toLowerCase());
  // what a mailbox is for, as Mail itself knows it: names depend on the provider and its language
  const PLACES = { inbox: 'inbox', drafts: 'draftsMailbox', sent: 'sentMailbox', junk: 'junkMailbox', trash: 'trashMailbox' };
  const role = k => {
    const out = [];
    for (const b of M[PLACES[k]].mailboxes()) {
      let acc = null;
      try { acc = b.account(); if (!acc.enabled()) continue; } catch (e) { acc = null; }
      out.push([acc ? acc.name() : 'On My Mac', b.name(), b, acc ? acc.id() : '']);
    }
    return out;
  };
  // names: mailbox names, or 'role:inbox' and the like
  const boxes = names => {
    if (names && names.some(x => x.startsWith('role:'))) {
      const plain = names.filter(x => !x.startsWith('role:'));
      return [].concat(...names.filter(x => x.startsWith('role:')).map(x => role(x.slice(5))), plain.length ? boxes(plain) : []);
    }
    const out = [];
    for (const a of M.accounts.whose({ enabled: true })())
      for (const b of a.mailboxes()) {
        const n = b.name();
        if (!names || names.some(x => x.toLowerCase() === n.toLowerCase())) out.push([a.name(), n, b]);
      }
    return out;
  };
  const addrs = list => { try { return list.address() || []; } catch (e) { return []; } };
  const bare = s => { const m = /<([^<>]+)>\s*$/.exec(s || ''); return (m ? m[1] : s || '').trim(); };
  const squeeze = s => String(s || '').replace(/\uFFFC/g, '').replace(/[\s\u00a0]+/g, ' ').trim();
  const who = list => JSON.stringify(list.map(x => String(x).toLowerCase()).sort());
  // the letter the person allowed against the one Mail holds; Mail may only wrap lines and spaces differently, and it gives
  // a zero-width space back as a space (seen 2026-12-25), so only the allowed text is read that way
  const differs = (now, e) => {
    const same = { from: bare(now.from).toLowerCase() === bare(e.from).toLowerCase(), subject: now.subject === e.subject, text: squeeze(now.text) === squeeze(String(e.text || '').replace(/\u200b/g, ' ')), files: now.count === e.count };
    for (const k of ['to', 'cc', 'bcc']) same[k] = who(now[k]) === who(e[k]);
    return Object.keys(same).filter(k => !same[k]);
  };
  // exactly the recipients the person saw, whatever Mail put in by itself
  const address = (o, e) => {
    for (const [list, kind, want] of [[o.toRecipients, 'ToRecipient', e.to], [o.ccRecipients, 'CcRecipient', e.cc], [o.bccRecipients, 'BccRecipient', e.bcc]]) {
      if (who(list.address()) === who(want)) continue;
      for (let k = list.length - 1; k >= 0; k--) M.delete(list[k]);
      want.forEach(a => list.push(M[kind]({ address: a })));
    }
  };
  // the hidden compose object would stay in Mail after the draft is saved
  const done = (o, info) => { delay(1); try { M.close(o, { saving: 'no' }); } catch (e) {} return JSON.stringify(info); };
  // look: only says what the letter will be, and with q.confirm asks about it in the window. Mail saves even a hidden, closed
  // letter by itself (seen 2026-12-25), so none is made before the answer
  const plan = p => {
    if (q.confirm) {
      const src = $.NSString.stringWithContentsOfFileEncodingError(q.confirm, $.NSUTF8StringEncoding, null).js;
      const confirmSend = new Function(src + '; return confirmSend;')();
      p.answer = confirmSend(Object.assign({}, p, { files: q.files, wait: q.wait }));
    }
    return JSON.stringify(p);
  };
  // Mail reads a file when it is attached (seen 2026-12-25) and tells nothing about it afterwards, so the copies are compared
  // with their SHA-256 from before the question, both before and after Mail reads them. A copy swapped only for that moment
  // and put back shows in the change times of the file and its folders: writing or renaming sets them, no program can set them back
  const shell = Application.currentApplication();
  shell.includeStandardAdditions = true;
  const intact = () => {
    if (!Array.isArray(q.prints) || q.prints.length !== q.attach.length) return false;
    try { return q.attach.every((p, i) => shell.doShellScript('/usr/bin/shasum -a 256 < ' + quoted(p)).split(' ')[0] === q.prints[i]); }
    catch (e) { return false; }
  };
  const quoted = s => "'" + s.replace(/'/g, "'\\''") + "'";
  const times = () => {
    if (!q.attach.length) return '';
    const all = [q.folder];
    for (const p of q.attach) all.push(p, p.slice(0, p.lastIndexOf('/')));
    return shell.doShellScript("/usr/bin/stat -f '%d %i %Fc' " + all.map(quoted).join(' '));
  };
  let before = null;
  const untouched = () => { try { return before !== null && times() === before; } catch (e) { return false; } };
  const attach = o => {
    q.attach.forEach(p => o.content.attachments.push(M.Attachment({ fileName: Path(p) })));
    if (q.attach.length) delay(2);
  };
  const finish = (o, text) => {
    // What Mail really holds, not what was asked for. Anything that cannot be read stops the letter: no silent empty list here.
    const held = () => ({
      from: o.sender(), to: o.toRecipients.address(), cc: o.ccRecipients.address(), bcc: o.bccRecipients.address(), subject: o.subject(),
      text: (o.content() || '').replace(/\uFFFC/g, ''), count: o.content.attachments.length
    });
    let now;
    try {
      now = held();
      for (let k = 0; k < 10 && now.count !== q.attach.length; k++) { delay(1); now = held(); }
      if (![now.to, now.cc, now.bcc].every(Array.isArray) || !now.from || !now.to.length) throw new Error('no sender or recipients');
      if (now.count !== q.attach.length) throw new Error('Mail holds ' + now.count + ' attachments instead of ' + q.attach.length);
      if (!now.text.trim() && text.trim()) throw new Error('Mail holds no text');
    } catch (e) {
      o.save();
      return done(o, { error: 'the letter in Mail could not be verified (' + e.message + '); NOT sent, look at it in Drafts' });
    }
    const info = { from: now.from, to: now.to, cc: now.cc, bcc: now.bcc, subject: now.subject };
    if (!q.send) { o.save(); return done(o, info); }
    info.differs = differs(now, q.expect);
    if (!intact() || !untouched()) info.differs.push('files');
    // the last look: only what was shown may leave
    try { if (JSON.stringify(held()) !== JSON.stringify(now)) info.differs.push('letter'); } catch (e) { info.differs.push('letter'); }
    info.answer = info.differs.length ? 'changed' : 'send';
    if (info.answer !== 'send') { o.save(); return done(o, info); }
    const start = new Date(Date.now() - 5000);
    let made = null;
    try { made = o.id(); } catch (e) {}
    info.sent = o.send();
    if (!info.sent) { o.save(); return done(o, info); }
    for (let k = 0; k < 15 && !info.inSent; k++) {
      delay(1);
      info.inSent = role('sent').some(([, , b]) => { try { return b.messages.whose({ _and: [{ subject: info.subject }, { dateSent: { _greaterThan: start } }] })()
        .some(m => who(m.toRecipients.address()) === who(now.to)); } catch (e) { return false; } });
    }
    if (info.inSent) info.copy = { made, since: start.getTime(), from: info.from, to: info.to, subject: info.subject };
    return JSON.stringify(info);
  };
  const find = id => {
    // a row number of Mail's index is Mail's own message id: no search through a big mailbox
    for (const w of q.where || [])
      for (const [acc, n, b] of boxes([w.box])) {
        try { const m = b.messages.byId(w.row); if (m.messageId() === id) return { acc, box: n, m }; } catch (e) {}
      }
    for (const [acc, n, b] of boxes(q.boxes)) {
      const r = b.messages.whose({ messageId: id });
      if (r.length) return { acc, box: n, m: r[0] };
    }
    return null;
  };

  if (q.action === 'accounts')
    return JSON.stringify({ accounts: M.accounts().map(a => ({ name: a.name(), enabled: a.enabled(), addresses: a.emailAddresses(), boxes: a.mailboxes.name() })) });

  if (q.action === 'roles') {
    const out = {};
    for (const k in PLACES) out[k] = role(k).map(x => [x[3], x[1]]);
    return JSON.stringify({ roles: out });
  }

  // Some seconds after sending, Mail saves the hidden letter into Drafts once more (seen 2026-12-25), and it could be sent
  // again by mistake. Only for a letter already seen in Sent, and apart from sending, so that nothing here can hide that it
  // left. The sent letter and the copies Mail saved of it carry the same number; unless every letter in Sent that
  // could be it was read and has one and the same number, nothing is deleted. A letter to oneself is in Sent of a second
  // account as well, as it arrived, without the number (Gmail, seen 2026-12-25): the same Message-ID, so the same letter
  if (q.action === 'tidy') {
    const numberOf = m => { const h = m.allHeaders(); if (!h) throw new Error('no headers'); const x = /^X-Universally-Unique-Identifier:[ \t]*([0-9A-F-]{36})[ \t]*$/im.exec(h); return x ? x[1].toUpperCase() : ''; };
    try {
      const o = M.outgoingMessages.byId(q.made);
      if (Number.isInteger(q.made) && !o.visible() && o.subject() === q.subject) M.close(o, { saving: 'no' });
    } catch (e) {}  // already gone
    let numbers = [];
    for (let k = 0; k < 6 && !numbers.length; k++) {
      if (k) delay(1);
      const got = new Set(), without = new Set(), known = new Set();
      let whole = true;
      role('sent').forEach(([, , b]) => { try { b.messages.whose({ _and: [{ subject: q.subject }, { dateSent: { _greaterThan: new Date(q.since) } }] })().forEach(m => {
        if (who(m.toRecipients.address()) !== who(q.to) || bare(m.sender()).toLowerCase() !== bare(q.from).toLowerCase()) return;
        const n = numberOf(m), id = m.messageId();
        if (n) { got.add(n); known.add(id); } else without.add(id);
      }); } catch (e) { whole = false; } });
      numbers = whole && [...without].every(id => id && known.has(id)) ? [...got] : [];
    }
    if (numbers.length !== 1) return JSON.stringify({ error: 'the number of the sent letter is not certain' });
    const seen = {}, out = { removed: 0, left: 0, unsure: 0 };
    for (let k = 0, end = q.rounds; k < end; k++) {
      if (k) delay(2);
      out.left = out.unsure = 0;
      const boxes = role('drafts');
      if (!boxes.length) out.unsure++;
      boxes.forEach(([, , b], i) => { try { b.messages.whose({ subject: q.subject })().forEach(m => { try {
        if (m.deletedStatus() || numberOf(m) !== numbers[0]) return;
        const key = i + ' ' + m.id();
        M.delete(m);
        if (seen[key]) out.left++;  // still there after an earlier attempt
        else { seen[key] = true; out.removed++; end = Math.max(end, k + 3); }
      } catch (e) { out.unsure++; } }); } catch (e) { out.unsure++; } });
    }
    return JSON.stringify(out);
  }

  if (q.action === 'refresh') { M.checkForNewMail(); return JSON.stringify({ asked: true }); }

  if (q.action === 'search') {
    const c = [];
    if (q.days) c.push({ dateReceived: { _greaterThan: new Date(Date.now() - q.days * 864e5) } });
    if (q.from) c.push({ sender: { _contains: q.from } });
    if (q.subject) c.push({ subject: { _contains: q.subject } });
    if (q.text) c.push({ _or: [{ subject: { _contains: q.text } }, { sender: { _contains: q.text } }] });
    if (q.unread) c.push({ readStatus: false });
    let hits = []; const errors = [];
    for (const [acc, n, b] of boxes(q.boxes)) {
      try {
        const w = b.messages.whose(c.length === 1 ? c[0] : { _and: c });
        const ids = w.id(), dates = w.dateReceived();
        ids.forEach((id, i) => hits.push({ acc, box: n, b, id, t: +dates[i] || 0 }));
      } catch (e) { errors.push(n + ': ' + e.message); }
    }
    hits.sort((x, y) => y.t - x.t);
    const total = hits.length;
    // --to is checked per message: Mail cannot filter on recipients in one query
    const rows = [];
    for (const h of hits) {
      if (rows.length >= q.limit) break;
      const m = h.b.messages.byId(h.id), to = addrs(m.toRecipients);
      if (q.to && !to.concat(addrs(m.ccRecipients)).some(a => a.toLowerCase().includes(q.to.toLowerCase()))) continue;
      rows.push({ id: m.messageId(), box: h.box, date: iso(m.dateReceived()), from: m.sender(), to, subject: m.subject(), unread: !m.readStatus(), attachments: m.mailAttachments.length });
    }
    return JSON.stringify({ total, rows, errors });
  }

  if (q.action === 'draft' && !q.look) {
    if (q.send && !q.expect) return JSON.stringify({ error: 'nobody was asked about this letter; NOT sent' });
    try { before = times(); } catch (e) {}
    if (before === null || !intact()) return JSON.stringify({ error: 'an attachment changed after it was prepared; NOT sent, nothing was made in Mail' });
  }
  if (q.action === 'draft' && !q.id) {
    if (!own().includes(q.from.toLowerCase())) return JSON.stringify({ error: 'not an address of Mail: ' + q.from });
    if (q.look) return plan({ from: q.from, to: q.to, cc: [], bcc: [], subject: q.subject, text: q.body, count: q.attach.length });
    const o = M.OutgoingMessage({ subject: q.subject, content: q.body, sender: q.from, visible: false });
    M.outgoingMessages.push(o);
    q.to.forEach(a => o.toRecipients.push(M.Recipient({ address: a })));
    attach(o);
    return finish(o, q.body);
  }

  const f = find(q.id);
  if (!f) return JSON.stringify({ error: 'no message with this id in the searched mailboxes' });
  const m = f.m;

  if (q.action === 'read') {
    const was = m.readStatus();
    const out = {
      id: q.id, account: f.acc, box: f.box, date: iso(m.dateReceived()), from: m.sender(), replyTo: m.replyTo(),
      to: addrs(m.toRecipients), cc: addrs(m.ccRecipients), subject: m.subject(), body: m.content(),
      attachments: m.mailAttachments().map(a => { let s = null; try { s = a.fileSize(); } catch (e) {} return { name: a.name(), size: s }; })
    };
    if (m.readStatus() !== was) m.readStatus = was;
    return JSON.stringify(out);
  }

  if (q.action === 'source') return JSON.stringify({ source: m.source() });

  if (q.action === 'save') {
    const saved = [];
    m.mailAttachments().forEach((a, i) => {
      if (q.name && a.name() !== q.name) return;
      const p = q.dir + '/' + q.names[i];
      M.save(a, { in: Path(p) });
      saved.push(p);
    });
    return JSON.stringify({ saved });
  }

  if (q.action === 'draft') {
    // replying to an unsent draft hangs all scripting of Mail until Mail is restarted (seen 2026-12-24)
    // Google shows a draft in All Mail too, so the drafts mailboxes themselves are asked; without an answer nothing is replied to
    let unsent = f.box.toLowerCase() === 'drafts';
    try {
      const drafts = role('drafts');
      if (!drafts.length) throw new Error('Mail named no drafts mailbox');
      unsent = unsent || drafts.some(x => x[1] === f.box || x[2].messages.whose({ messageId: q.id }).length > 0);
    } catch (e) { return JSON.stringify({ error: 'cannot tell whether this is an unsent draft, nothing was prepared: ' + e.message }); }
    if (unsent) return JSON.stringify({ error: 'this is an unsent draft, there is nothing to reply to' });
    const mine = own(), got = addrs(m.toRecipients).concat(addrs(m.ccRecipients)).map(s => s.toLowerCase());
    const from = q.from || got.find(a => mine.includes(a));
    if (!from) return JSON.stringify({ error: 'the letter was sent to none of Mail\'s addresses; give --from' });
    if (!mine.includes(from.toLowerCase())) return JSON.stringify({ error: 'not an address of Mail: ' + from });
    const quote = (m.content() || '').replace(/\uFFFC/g, '').split(/\r\n|\r|\n/).filter(l => l.trim()).map(l => '> ' + l).join('\n');
    const text = q.body + '\n\n' + m.sender() + ', ' + m.dateReceived().toLocaleString() + ':\n' + quote;
    if (q.look) {
      const seen = new Set(), fresh = list => list.map(bare).filter(a => { const k = a.toLowerCase(), ok = a && !seen.has(k); seen.add(k); return ok; });
      const others = list => list.filter(a => !mine.includes(bare(a).toLowerCase()));
      const back = [m.replyTo() || m.sender()], to0 = m.toRecipients.address(), cc0 = m.ccRecipients.address();
      // an answer to a letter of one's own goes on to the people it was written to
      const to = fresh(others(back).length || !others(to0).length ? back : others(to0));
      const more = q.all ? fresh(others(to0)) : [], cc = q.all ? fresh(others(cc0)) : [], s = m.subject() || '';
      return plan({ from, to: to.concat(more), cc, bcc: [], subject: /^re:/i.test(s) ? s : 'Re: ' + s, text, count: q.attach.length });
    }
    const r = M.reply(m, { openingWindow: false, replyToAll: !!q.all });
    r.sender = from;
    r.content = text;
    if (q.expect) { r.subject = q.expect.subject; address(r, q.expect); }
    attach(r);
    return finish(r, text);
  }
  return JSON.stringify({ error: 'unknown action' });
}
