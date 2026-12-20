"""The bridge's small local memory (plan §4): a SQLite file next to the Chrome profile.

Per chat: the last row time seen and the message ids already given to the bot; and what the
bridge itself sent in the last 15 minutes, so its own bubbles count as the bot's and every
other outgoing bubble as staff. It survives a restart.
"""

import sqlite3
import time
from pathlib import Path

OWN_WINDOW = 15 * 60  # seconds a sent text still counts as the bot's (plan §4.2)
SEEN_KEPT = 30 * 24 * 3600

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (psid TEXT PRIMARY KEY, utime INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS seen (psid TEXT, mid TEXT, at REAL, PRIMARY KEY (psid, mid));
CREATE TABLE IF NOT EXISTS sent (psid TEXT, mid TEXT, text TEXT, at REAL);
"""


class Memory:
    def __init__(self, path: Path | str):
        self.db = sqlite3.connect(str(path), isolation_level=None)  # autocommit
        self.db.executescript(SCHEMA)

    def utime(self, psid: str) -> int | None:
        row = self.db.execute("SELECT utime FROM chats WHERE psid = ?", (psid,)).fetchone()
        return row[0] if row else None

    def set_utime(self, psid: str, utime: int) -> None:
        self.db.execute(
            "INSERT INTO chats VALUES (?, ?) ON CONFLICT (psid) DO UPDATE SET utime = ?",
            (psid, utime, utime),
        )

    def knows_chat(self, psid: str) -> bool:
        return self.db.execute("SELECT 1 FROM seen WHERE psid = ?", (psid,)).fetchone() is not None

    def seen(self, psid: str) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT mid FROM seen WHERE psid = ?", (psid,))}

    def mark_seen(self, psid: str, mids: list[str]) -> None:
        now = time.time()
        self.db.executemany(
            "INSERT OR IGNORE INTO seen VALUES (?, ?, ?)", [(psid, m, now) for m in mids]
        )

    def add_sent(self, psid: str, mid: str | None, text: str) -> None:
        self.db.execute("INSERT INTO sent VALUES (?, ?, ?, ?)", (psid, mid, text, time.time()))

    def is_own(self, psid: str, mid: str, text: str) -> bool:
        """The bridge sent this bubble: by its message id, or the same text lately."""
        since = time.time() - OWN_WINDOW
        return (
            self.db.execute(
                "SELECT 1 FROM sent WHERE psid = ? AND (mid = ? OR (text = ? AND text <> '' "
                "AND at >= ?))",
                (psid, mid, text, since),
            ).fetchone()
            is not None
        )

    def prune(self) -> None:
        now = time.time()
        self.db.execute("DELETE FROM sent WHERE at < ?", (now - OWN_WINDOW,))
        self.db.execute("DELETE FROM seen WHERE at < ?", (now - SEEN_KEPT,))
