# ruff: noqa: E501 (long lines are JavaScript run in the page)
"""Throwaway checks for S30.1 (Docs/messenger-browser-plan.md §10.1). Not shipped.

Drives the Chrome window started with --remote-debugging-port=9333 and the bridge profile.
Prints no names or message text: only ids, lengths, and whether texts match.

  python -I scripts/fbweb_probe.py rows
  python -I scripts/fbweb_probe.py read <contact id>
  python -I scripts/fbweb_probe.py send <contact id>
  python -I scripts/fbweb_probe.py attach <contact id> <file>
  python -I scripts/fbweb_probe.py ui <contact id>      # short UI labels near the chat
"""

import hashlib
import json
import sys
import time

from playwright.sync_api import sync_playwright

CDP = "http://127.0.0.1:9333"
TEST_TEXT = "Bridge test 1 🙂\nසිංහල පණිවිඩයක්​ test\nhttps://etabets.com"

ROWS_JS = r"""() => [...document.querySelectorAll('[data-maiba-contact-id]')].map(r => {
  const t = r.querySelector('abbr[data-utime]');
  const texts = [...r.querySelectorAll('div,span')].filter(e => [...e.childNodes]
      .some(n => n.nodeType === 3 && n.textContent.trim()));
  return {cid: r.getAttribute('data-maiba-contact-id'), type: r.getAttribute('data-maiba-contact-type'),
          utime: t && t.getAttribute('data-utime'),
          weights: texts.map(e => getComputedStyle(e).fontWeight).slice(0, 3),
          lens: texts.map(e => e.innerText.trim().length).slice(0, 3)};
})"""

BUBBLES_JS = r"""() => {
  const reg = document.querySelector('[role=region]');
  const R = reg.getBoundingClientRect(), mid = R.x + R.width / 2;
  // The text is in the first div[dir=auto]: text nodes, emoji drawn as <img alt>, <br> for new
  // lines. Link preview cards and attachments are siblings, outside it.
  const read = e => [...e.childNodes].map(n => n.nodeType === 3 ? n.textContent
      : n.tagName === 'BR' ? '\n' : n.tagName === 'IMG' ? (n.alt || '') : read(n)).join('');
  return [...reg.querySelectorAll('[data-message-id]')].map(b => {
    const r = b.getBoundingClientRect();
    const body = b.querySelector('div[dir=auto]');
    return {mid: b.getAttribute('data-message-id'), side: (r.x + r.width / 2) < mid ? 'in' : 'out',
            text: body ? read(body) : '',
            attach: [...b.querySelectorAll('[aria-label]')].map(e => e.getAttribute('aria-label').split(',')[0]),
            imgs: b.querySelectorAll('img').length, video: b.querySelectorAll('video').length,
            audio: b.querySelectorAll('audio,[aria-label*="udio"],[aria-label*="oice"]').length,
            links: b.querySelectorAll('a').length};
  });
}"""


def h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:8]


def page(p):
    return p.chromium.connect_over_cdp(CDP).contexts[0].pages[0]


def open_chat(pg, cid: str) -> None:
    if f"selected_item_id={cid}" not in pg.url:
        pg.locator(f'[data-maiba-contact-id="{cid}"]').first.click()
        pg.wait_for_url(f"**selected_item_id={cid}**", timeout=15000)
    pg.wait_for_selector("[role=region] [data-message-id]", timeout=15000)


def bubbles(pg) -> list[dict]:
    return pg.evaluate(BUBBLES_JS)


def show(bs: list[dict]) -> None:
    for b in bs:
        t = b.pop("text")
        print({**b, "text_len": len(t), "text_hash": h(t)})


def send(pg, cid: str, text: str) -> None:
    open_chat(pg, cid)
    before = {b["mid"] for b in bubbles(pg)}
    box = pg.get_by_role("textbox").first
    box.click()
    lines = text.split("\n")
    for i, line in enumerate(lines):
        pg.keyboard.insert_text(line)
        if i < len(lines) - 1:
            pg.keyboard.press("Shift+Enter")
    t0 = time.time()
    pg.keyboard.press("Enter")
    for _ in range(30):
        new = [b for b in bubbles(pg) if b["mid"] not in before]
        if new:
            sent = "\n".join(b["text"] for b in new)
            print(
                "new bubbles",
                len(new),
                "sides",
                [b["side"] for b in new],
                "after",
                round(time.time() - t0, 1),
                "s",
            )
            print("exact match:", sent == text, "| sent hash", h(text), "seen hash", h(sent))
            if sent != text:
                print("sent len", len(text), "seen len", len(sent))
            return
        time.sleep(0.5)
    print("no new bubble in 15 s")


def attach(pg, cid: str, path: str) -> None:
    open_chat(pg, cid)
    before = {b["mid"] for b in bubbles(pg)}
    with pg.expect_file_chooser(timeout=10000) as fc:
        pg.get_by_label("Attach a file").first.click()
    fc.value.set_files(path)
    time.sleep(1.5)
    pg.get_by_role("textbox").first.click()
    pg.keyboard.press("Enter")
    for _ in range(60):
        new = [b for b in bubbles(pg) if b["mid"] not in before]
        if new:
            show(new)
            return
        time.sleep(0.5)
    print("no new bubble in 30 s")


def ui(pg, cid: str) -> None:
    open_chat(pg, cid)
    labels = pg.evaluate("""() => [...new Set([...document.querySelectorAll('[aria-label]')]
        .map(e => e.getAttribute('aria-label')).filter(t => t.length <= 40))]""")
    print(json.dumps(labels, ensure_ascii=False))


def main() -> None:
    cmd, *args = sys.argv[1:]
    with sync_playwright() as p:
        pg = page(p)
        if cmd == "rows":
            for r in pg.evaluate(ROWS_JS):
                print(r)
        elif cmd == "read":
            open_chat(pg, args[0])
            show(bubbles(pg))
        elif cmd == "send":
            send(pg, args[0], TEST_TEXT)
        elif cmd == "attach":
            attach(pg, args[0], args[1])
        elif cmd == "ui":
            ui(pg, args[0])


if __name__ == "__main__":
    main()
