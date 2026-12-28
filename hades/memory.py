"""Personal memory in SQLite. Facts are stored only when the user asks HADES to
remember something; command history only if memory.log_history is turned on."""
from __future__ import annotations

import difflib
import json
import re
import sqlite3
import time
from pathlib import Path


def norm_key(key: str) -> str:
    k = re.sub(r"[^\w\s'-]", " ", (key or "").lower())
    k = re.sub(r"^\s*(?:my|the)\s+", "", k)
    k = k.replace("favourite", "favorite").replace("colour", "color")
    return re.sub(r"\s+", " ", k).strip()


class Memory:
    def __init__(self, path: str | Path, log_history: bool = False):
        self.log_history = log_history
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS facts (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated REAL);
            CREATE TABLE IF NOT EXISTS history (id INTEGER PRIMARY KEY, ts REAL, command TEXT, plan TEXT, ok INTEGER);
            CREATE TABLE IF NOT EXISTS contacts (name TEXT PRIMARY KEY, email TEXT NOT NULL, updated REAL);
            """
        )

    # -- contacts -------------------------------------------------------------
    @staticmethod
    def norm_name(name: str) -> str:
        n = re.sub(r"['’]s$", "", (name or "").lower().strip())        # "rahul's" -> "rahul"
        n = re.sub(r"[^\w\s.-]", " ", n).strip()
        n = re.sub(r"^(?:my|the|to)\s+", "", n)
        return re.sub(r"\s+", " ", n).strip()

    def add_contact(self, name: str, email: str) -> str:
        n = self.norm_name(name)
        self.db.execute("INSERT OR REPLACE INTO contacts VALUES (?, ?, ?)", (n, email.strip().lower(), time.time()))
        self.db.commit()
        return n

    def contacts(self) -> dict[str, str]:
        return dict(self.db.execute("SELECT name, email FROM contacts ORDER BY name"))

    def find_contact(self, name: str) -> tuple[str, str] | None:
        people = self.contacts()
        n = self.norm_name(name)
        if n in people:
            return n, people[n]
        firsts = [p for p in people if p.split()[0] == n]   # "rahul" -> "rahul sharma"
        if len(firsts) == 1:
            return firsts[0], people[firsts[0]]
        close = difflib.get_close_matches(n, people, n=1, cutoff=0.75)
        return (close[0], people[close[0]]) if close else None

    def remove_contact(self, name: str) -> bool:
        hit = self.find_contact(name)
        if hit:
            self.db.execute("DELETE FROM contacts WHERE name = ?", (hit[0],))
            self.db.commit()
        return bool(hit)

    # -- facts --------------------------------------------------------------
    def remember(self, key: str, value: str) -> str:
        k = norm_key(key)
        self.db.execute("INSERT OR REPLACE INTO facts VALUES (?, ?, ?)", (k, value.strip(), time.time()))
        self.db.commit()
        return k

    def forget(self, key: str) -> bool:
        k = self._find_key(key)
        if k is None:
            return False
        self.db.execute("DELETE FROM facts WHERE key = ?", (k,))
        self.db.commit()
        return True

    def recall(self, key: str) -> tuple[str, str] | None:
        k = self._find_key(key)
        return (k, self.facts()[k]) if k else None

    def facts(self) -> dict[str, str]:
        return dict(self.db.execute("SELECT key, value FROM facts ORDER BY key"))

    def _find_key(self, key: str) -> str | None:
        facts = self.facts()
        k = norm_key(key)
        if k in facts:
            return k
        close = difflib.get_close_matches(k, facts, n=1, cutoff=0.75)
        return close[0] if close else None

    def resolve(self, text: str) -> str:
        """Replace "my favourite song" and similar with remembered values."""
        facts = self.facts()
        whole = norm_key(re.sub(r"^(?:the|your|user'?s)\s+", "", text.strip(), flags=re.I))
        if whole in facts:  # the text is just the fact's name, e.g. "favorite song"
            return facts[whole]
        for key, value in facts.items():
            pattern = re.escape(key).replace("favorite", "favou?rite").replace("color", "colou?r")
            text = re.sub(rf"\bmy\s+{pattern}\b", value, text, flags=re.I)
        return text

    # -- history ------------------------------------------------------------
    def log(self, command: str, plan: dict, ok: bool) -> None:
        if not self.log_history:
            return
        self.db.execute("INSERT INTO history (ts, command, plan, ok) VALUES (?, ?, ?, ?)",
                        (time.time(), command, json.dumps(plan), int(ok)))
        self.db.commit()

    def frequent(self, n: int = 5) -> list[tuple[str, int]]:
        return list(self.db.execute(
            "SELECT lower(command) c, COUNT(*) n FROM history GROUP BY c ORDER BY n DESC LIMIT ?", (n,)))
