"""SQLite persistence for the accounting ledger.

This stores only the platform's own transactional book (journal entries and postings), never
vendor market data.  Decimal values are stored as fixed-precision strings to avoid binary-float
drift; SQLite WAL mode keeps single-writer commits fast while allowing concurrent readers
(e.g. API + background worker).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.accounting.ledger import JournalEntry, Ledger, Posting

_SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    book_id TEXT PRIMARY KEY,
    base_currency TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS journal_entries (
    book_id TEXT NOT NULL,
    entry_id INTEGER NOT NULL,
    entry_date TEXT NOT NULL,
    description TEXT NOT NULL,
    reference TEXT,
    metadata TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (book_id, entry_id),
    FOREIGN KEY (book_id) REFERENCES books(book_id)
);
CREATE TABLE IF NOT EXISTS postings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL,
    entry_id INTEGER NOT NULL,
    sequence INTEGER NOT NULL,
    account TEXT NOT NULL,
    amount TEXT NOT NULL,
    currency TEXT NOT NULL,
    base_amount TEXT NOT NULL,
    fx_rate TEXT NOT NULL,
    FOREIGN KEY (book_id, entry_id) REFERENCES journal_entries(book_id, entry_id)
);
CREATE INDEX IF NOT EXISTS idx_postings_entry ON postings(book_id, entry_id);
CREATE INDEX IF NOT EXISTS idx_entries_date ON journal_entries(book_id, entry_date);
"""


class LedgerStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> LedgerStore:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def ensure_book(self, book_id: str, base_currency: str) -> None:
        row = self._conn.execute(
            "SELECT base_currency FROM books WHERE book_id = ?", (book_id,)
        ).fetchone()
        if row is None:
            self._conn.execute(
                "INSERT INTO books(book_id, base_currency, created_at) VALUES (?, ?, ?)",
                (book_id, base_currency.upper(), datetime.now(timezone.utc).isoformat()),
            )
            self._conn.commit()
        elif row["base_currency"] != base_currency.upper():
            raise ValueError(
                f"book {book_id!r} has base currency {row['base_currency']}, not {base_currency}"
            )

    def list_books(self) -> list[dict[str, str]]:
        rows = self._conn.execute(
            "SELECT book_id, base_currency, created_at FROM books ORDER BY book_id"
        ).fetchall()
        return [dict(r) for r in rows]

    def append_entry(self, book_id: str, entry: JournalEntry, base_currency: str) -> None:
        """Persist one new entry.  Raises if its id already exists for this book."""
        if entry.id is None:
            raise ValueError("entry must be assigned an id by a Ledger before persisting")
        self.ensure_book(book_id, base_currency)
        try:
            self._conn.execute(
                "INSERT INTO journal_entries"
                "(book_id, entry_id, entry_date, description, reference, metadata, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    book_id,
                    entry.id,
                    entry.date.isoformat(),
                    entry.description,
                    entry.reference,
                    json.dumps(entry.metadata or {}, default=str),
                    (entry.created_at or datetime.now(timezone.utc)).isoformat(),
                ),
            )
            self._conn.executemany(
                "INSERT INTO postings"
                "(book_id, entry_id, sequence, account, amount, currency, base_amount, fx_rate) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        book_id,
                        entry.id,
                        i,
                        p.account,
                        str(p.amount),
                        p.currency,
                        str(p.base_amount),
                        str(p.fx_rate),
                    )
                    for i, p in enumerate(entry.postings)
                ],
            )
            self._conn.commit()
        except sqlite3.IntegrityError:
            self._conn.rollback()
            raise

    def save_ledger(self, book_id: str, ledger: Ledger) -> None:
        """Append any entries not already stored for this book (idempotent by entry id)."""
        self.ensure_book(book_id, ledger.base_currency)
        existing = {
            r["entry_id"]
            for r in self._conn.execute(
                "SELECT entry_id FROM journal_entries WHERE book_id = ?", (book_id,)
            )
        }
        for entry in ledger.entries:
            if entry.id not in existing:
                self.append_entry(book_id, entry, ledger.base_currency)

    def load_ledger(self, book_id: str) -> Ledger:
        book = self._conn.execute(
            "SELECT base_currency FROM books WHERE book_id = ?", (book_id,)
        ).fetchone()
        if book is None:
            raise KeyError(f"unknown book: {book_id}")
        rows = self._conn.execute(
            "SELECT entry_id, entry_date, description, reference, metadata, created_at "
            "FROM journal_entries WHERE book_id = ? ORDER BY entry_id",
            (book_id,),
        ).fetchall()
        postings_by_entry: dict[int, list[Posting]] = {}
        for p in self._conn.execute(
            "SELECT entry_id, account, amount, currency, base_amount, fx_rate "
            "FROM postings WHERE book_id = ? ORDER BY entry_id, sequence",
            (book_id,),
        ):
            postings_by_entry.setdefault(p["entry_id"], []).append(
                Posting(
                    account=p["account"],
                    amount=Decimal(p["amount"]),
                    currency=p["currency"],
                    base_amount=Decimal(p["base_amount"]),
                    fx_rate=Decimal(p["fx_rate"]),
                )
            )
        entries = [
            JournalEntry(
                date=date.fromisoformat(r["entry_date"]),
                description=r["description"],
                postings=postings_by_entry.get(r["entry_id"], []),
                reference=r["reference"],
                metadata=json.loads(r["metadata"]),
                id=r["entry_id"],
                created_at=datetime.fromisoformat(r["created_at"]),
            )
            for r in rows
        ]
        return Ledger(base_currency=book["base_currency"], entries=entries)

    def entry_count(self, book_id: str) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS n FROM journal_entries WHERE book_id = ?", (book_id,)
        ).fetchone()
        return int(row["n"])
