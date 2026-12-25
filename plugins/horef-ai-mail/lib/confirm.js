// The question aimail asks before a letter leaves the Mac. Used by mail.js; alone it is a preview that sends nothing:
//   osascript -l JavaScript confirm.js '{"from":"a@b.c","to":["d@e.f"],"subject":"S","text":"T","files":[],"wait":60}'
// Answers 'send' only for a click on Send; Return, Escape and no answer keep it as a draft.
function confirmSend(i) {
  ObjC.import('Cocoa');
  // Characters that hide or reorder text are shown by their number: the person must see what really leaves.
  const code = c => '‹U+' + c.codePointAt(0).toString(16).toUpperCase().padStart(4, '0') + '›';
  const HIDDEN = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b\u202a-\u202e\u2060-\u206f\u3164\ufeff\uffa0\ufff9-\ufffc]|[\u{e0000}-\u{e0fff}]/gu;
  const show = s => String(s || '').replace(/\r\n?|\u2028|\u2029/g, '\n').replace(HIDDEN, code);
  // a subject or a file name must not be able to fake another line of the summary
  const line = s => show(s).replace(/[\n\t]+/g, ' ');
  // joiners and direction marks are ordinary in a text (Hebrew, emoji), not in an address or a file name
  const strict = s => line(s).replace(/[\u200c-\u200f]/g, code);
  // an address is plain ASCII, or says that it is not
  const addr = s => { const t = strict(s); return /[^\x20-\x7e‹›]/.test(t) ? t + ' ‹not only Latin letters›' : t; };
  const app = $.NSApplication.sharedApplication;
  app.setActivationPolicy($.NSApplicationActivationPolicyAccessory);
  const a = $.NSAlert.alloc.init;
  a.messageText = 'Send this email?';
  const rows = [['From', [i.from].map(addr)], ['To', i.to.map(addr)], ['Cc', (i.cc || []).map(addr)], ['Bcc', (i.bcc || []).map(addr)],
    ['Subject', [line(i.subject)]], ['Files', (i.files || []).map(strict)]].filter(r => r[1].length);
  // The summary does not scroll. A long row gives only its count there; the whole row then opens the text that scrolls.
  const long = r => r[1].length > 4 || r[1].join(', ').length > 240;
  a.informativeText = rows.map(r => r[0] + ': ' + (!long(r) ? r[1].join(', ') : r[1].length > 1 ? r[1].length + ' in all, listed below' : 'long, shown below')).join('\n')
    + '\n\nPrepared by an AI assistant. Without an answer in ' + Math.ceil(i.wait / 60) + ' min it is saved as a draft.';
  a.icon = $.NSWorkspace.sharedWorkspace.iconForFile('/System/Applications/Mail.app');
  const box = $.NSTextView.scrollableTextView;
  box.setFrame($.NSMakeRect(0, 0, 460, 240));
  box.borderType = $.NSBezelBorder;
  const t = box.documentView;
  t.editable = false;
  t.font = $.NSFont.systemFontOfSize(13);
  t.textContainerInset = $.NSMakeSize(6, 8);
  t.string = rows.filter(long).map(r => r[0] + ' (' + r[1].length + '):\n' + r[1].join('\n') + '\n\n').join('') + (rows.some(long) ? '--- Text ---\n' : '') + show(i.text);
  t.alignment = $.NSTextAlignmentNatural;
  a.accessoryView = box;
  const keep = a.addButtonWithTitle('Keep as Draft'), send = a.addButtonWithTitle('Send');
  keep.keyEquivalent = '\r';
  send.keyEquivalent = '';
  a.window.level = $.NSFloatingWindowLevel;
  app.activateIgnoringOtherApps(true);
  app.performSelectorWithObjectAfterDelayInModes('abortModal', $(), i.wait, $(['NSModalPanelRunLoopMode']));
  // the alert scrolls the text while it lays itself out, so go to the top once it is up
  t.performSelectorWithObjectAfterDelayInModes('scrollToBeginningOfDocument:', $(), 0.2, $(['NSModalPanelRunLoopMode']));
  const r = Number(a.runModal);
  a.window.orderOut($());
  return r === 1001 ? 'send' : r === 1000 ? 'draft' : 'timeout';
}
function run(argv) { return confirmSend(JSON.parse(argv[0])); }
