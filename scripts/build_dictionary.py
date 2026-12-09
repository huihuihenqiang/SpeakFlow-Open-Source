"""Build the local SpeakFlow lexicon from skywind3000/ECDICT's ecdict.csv."""

import csv
import re
import sqlite3
import sys
from pathlib import Path


def build(source, dest):
    word_pattern = re.compile(r"[a-z]+(?:[-'][a-z]+)*")
    tmp = dest.with_suffix(".building")
    tmp.unlink(missing_ok=True)
    with sqlite3.connect(tmp) as db, source.open(encoding="utf-8-sig", newline="") as f:
        db.executescript("""
            CREATE TABLE words(word TEXT PRIMARY KEY, ipa TEXT, meaning TEXT, lemma TEXT) WITHOUT ROWID;
            CREATE TABLE forms(word TEXT PRIMARY KEY, lemma TEXT) WITHOUT ROWID;
        """)
        for row in csv.DictReader(f):
            word = row["word"].strip().lower()
            if not word_pattern.fullmatch(word) or not row["translation"]:
                continue
            exchange = dict(
                item.split(":", 1) for item in row["exchange"].split("/") if ":" in item
            )
            lemma = exchange.get("0", "").split(",")[0]
            meaning = row["translation"].replace("\\n", "\n")
            db.execute(
                "INSERT OR IGNORE INTO words VALUES(?,?,?,?)",
                (word, row["phonetic"], meaning, lemma),
            )
            for key in ("p", "d", "i", "3", "s", "r", "t"):
                for form in exchange.get(key, "").split(","):
                    if form != word and word_pattern.fullmatch(form):
                        db.execute(
                            "INSERT OR IGNORE INTO forms VALUES(?,?)", (form, word)
                        )
        print("ECDICT entries:", db.execute("SELECT count(*) FROM words").fetchone()[0])
    tmp.replace(dest)


if __name__ == "__main__":
    build(Path(sys.argv[1]), Path(sys.argv[2]))
