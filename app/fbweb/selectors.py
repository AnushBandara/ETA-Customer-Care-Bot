# ruff: noqa: E501 (long lines are JavaScript run in the page)
"""Every place the bridge looks on the Business Suite screen (plan §4, S30.1 results).

When Facebook changes its screen, this is the one file to fix. Checked on 2026-12-20 in
Docs/fbweb-feasibility.md.
"""

INBOX_URL = "https://business.facebook.com/latest/inbox/messenger?asset_id={page}&mailbox_id={page}"
CHAT_PARAM = "selected_item_id"
# The open chat's id: its links (right panel) carry it. The address no longer does (2026-12-20).
OPEN_CHAT_JS = r"""() => { const a = document.querySelector('a[href*="selected_item_id="]');
  return a ? new URL(a.href).searchParams.get('selected_item_id') : null; }"""

ROW = "[data-maiba-contact-id]"
ROW_OF = '[data-maiba-contact-id="{psid}"]'
BUBBLE = "[role=region] [data-message-id]"
COMPOSER_ROLE = "textbox"
ATTACH = "Attach a file"  # label of the button that opens the file chooser
SEND = "Send"  # label of the send button; files need it (Enter does not send them)
MARK_READ = "Mark as Read"  # shown while the chat is unread
MARK_UNREAD = "Mark as Unread"  # shown while the chat is read
ADD_LABEL = (
    "Add label"  # hint text (placeholder) of the label box in the right panel; it has no name
)
HUMAN_NEEDED = "Human Needed"
LOGIN_HINTS = ("/login", "checkpoint", "two_step_verification")
LOGIN_FORM = "input[type=password]"  # noqa: S105 (a selector: a login form is showing)

# The top chats: id, name, exact time of the last message (Unix seconds), unread (bold).
ROWS_JS = r"""(limit) => [...document.querySelectorAll('[data-maiba-contact-id]')].slice(0, limit).map(r => {
  const t = r.querySelector('abbr[data-utime]');
  const texts = [...r.querySelectorAll('div,span')].filter(e => [...e.childNodes]
      .some(n => n.nodeType === 3 && n.textContent.trim()));
  return {psid: r.getAttribute('data-maiba-contact-id'),
          name: texts.length ? texts[0].innerText.trim() : '',
          utime: t ? Number(t.getAttribute('data-utime')) : 0,
          unread: texts.length > 0 && Number(getComputedStyle(texts[0]).fontWeight) >= 600};
})"""

# The bubbles of the open chat. Direction: the bubble's centre left (in) or right (out) of
# the message list's centre. Text: the first div[dir=auto], with <br> as new lines and emoji
# drawn as <img alt>. Kinds come from aria-labels; a bubble with only a picture is a sticker.
BUBBLES_JS = r"""() => {
  const reg = document.querySelector('[role=region]');
  if (!reg) return null;
  const R = reg.getBoundingClientRect(), centre = R.x + R.width / 2;
  const read = e => [...e.childNodes].map(n => n.nodeType === 3 ? n.textContent
      : n.tagName === 'BR' ? '\n' : n.tagName === 'IMG' ? (n.alt || '') : read(n)).join('');
  return [...reg.querySelectorAll('[data-message-id]')].map(b => {
    const r = b.getBoundingClientRect();
    const body = b.querySelector('div[dir=auto]');
    const text = body ? read(body) : '';
    const kinds = new Set();
    for (const e of b.querySelectorAll('[aria-label]')) {
      const l = e.getAttribute('aria-label');
      if (l.startsWith('Image attachment')) kinds.add('image');
      else if (l.startsWith('Voice Message')) kinds.add('audio');
      else if (l.startsWith('Video player')) kinds.add('video');
    }
    if (b.querySelector('audio')) kinds.add('audio');
    if (b.querySelector('video')) kinds.add('video');
    if (!kinds.size && !text.trim() && b.querySelector('img')) kinds.add('image');
    return {mid: b.getAttribute('data-message-id'), dir: (r.x + r.width / 2) < centre ? 'in' : 'out',
            text, attach: [...kinds]};
  });
}"""

# The remove button of one label chip, found from the chip with that name.
CLEAR_LABEL_JS = r"""(name) => {
  const chip = [...document.querySelectorAll('[role=button],button')]
      .find(e => e.getAttribute('aria-label') === name || e.innerText.trim() === name);
  if (!chip) return false;
  for (let p = chip; p; p = p.parentElement) {
    const x = p.querySelector('[aria-label="clearLabel"]');
    if (x) { x.click(); return true; }
  }
  return false;
}"""
