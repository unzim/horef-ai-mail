// Apple Mail side of aimail (JXA). argv[0] = JSON request, prints JSON.
// A letter leaves only through finish(), after a click on Send in the window of confirm.js.
function run(argv) {
  const q = JSON.parse(argv[0]), M = Application('Mail');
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
  // the hidden compose object would stay in Mail after the draft is saved
  const done = (o, info) => { delay(1); try { M.close(o, { saving: 'no' }); } catch (e) {} return JSON.stringify(info); };
  const finish = (o, text) => {
    // what Mail really holds, not what was asked for
    const info = { from: o.sender(), to: addrs(o.toRecipients), cc: addrs(o.ccRecipients), bcc: addrs(o.bccRecipients), subject: o.subject() };
    if (!q.send) { o.save(); return done(o, info); }
    ObjC.import('Foundation');
    const src = $.NSString.stringWithContentsOfFileEncodingError(q.confirm, $.NSUTF8StringEncoding, null).js;
    const confirmSend = new Function(src + '; return confirmSend;')();
    info.answer = confirmSend(Object.assign({}, info, { text, files: q.attach.map(p => p.split('/').pop()), wait: q.wait }));
    if (info.answer !== 'send') { o.save(); return done(o, info); }
    const start = new Date(Date.now() - 5000);
    info.sent = o.send();
    if (!info.sent) { o.save(); return done(o, info); }
    for (let k = 0; k < 15 && !info.inSent; k++) {
      delay(1);
      info.inSent = role('sent').some(([, , b]) => { try { return b.messages.whose({ _and: [{ subject: info.subject }, { dateSent: { _greaterThan: start } }] }).length > 0; } catch (e) { return false; } });
    }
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
    for (const k in PLACES) out[k] = role(k).filter(x => x[3]).map(x => [x[3], x[1]]);
    return JSON.stringify({ roles: out });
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

  if (q.action === 'draft' && !q.id) {
    if (!own().includes(q.from.toLowerCase())) return JSON.stringify({ error: 'not an address of Mail: ' + q.from });
    const o = M.OutgoingMessage({ subject: q.subject, content: q.body, sender: q.from, visible: false });
    M.outgoingMessages.push(o);
    q.to.forEach(a => o.toRecipients.push(M.Recipient({ address: a })));
    q.attach.forEach(p => o.content.attachments.push(M.Attachment({ fileName: Path(p) })));
    if (q.attach.length) delay(2);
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
    let drafts = ['drafts'];
    try { drafts = drafts.concat(role('drafts').map(x => x[1].toLowerCase())); } catch (e) {}
    if (drafts.includes(f.box.toLowerCase())) return JSON.stringify({ error: 'this is an unsent draft, there is nothing to reply to' });
    const mine = own(), got = addrs(m.toRecipients).concat(addrs(m.ccRecipients)).map(s => s.toLowerCase());
    const from = q.from || got.find(a => mine.includes(a));
    if (!from) return JSON.stringify({ error: 'the letter was sent to none of Mail\'s addresses; give --from' });
    if (!mine.includes(from.toLowerCase())) return JSON.stringify({ error: 'not an address of Mail: ' + from });
    const quote = (m.content() || '').replace(/\uFFFC/g, '').split(/\r\n|\r|\n/).filter(l => l.trim()).map(l => '> ' + l).join('\n');
    const text = q.body + '\n\n' + m.sender() + ', ' + m.dateReceived().toLocaleString() + ':\n' + quote;
    const r = M.reply(m, { openingWindow: false, replyToAll: !!q.all });
    r.sender = from;
    r.content = text;
    q.attach.forEach(p => r.content.attachments.push(M.Attachment({ fileName: Path(p) })));
    if (q.attach.length) delay(2);
    return finish(r, text);
  }
  return JSON.stringify({ error: 'unknown action' });
}
