"""Read-only ECDICT lookup. The dictionary ships with the server image."""

import re
import sqlite3
from contextlib import closing

from fastapi import APIRouter, Depends, HTTPException, Query

from .core import ROOT, require_user

router = APIRouter()


@router.get("/api/dictionary")
def lookup(
    word: str = Query(min_length=1, max_length=80), uid: str = Depends(require_user)
):
    term = word.strip().lower().replace("’", "'").strip(".,!?\";:()[]“”‘’'")
    if not re.fullmatch("[a-z]+(?:[-'][a-z]+)*", term):
        raise HTTPException(422, "请选择一个英文单词。")
    uri = (ROOT / "data" / "ecdict.lexicon").as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.row_factory = sqlite3.Row

        def get(key):
            return conn.execute("SELECT * FROM words WHERE word=?", (key,)).fetchone()

        exact = get(term)
        alias = conn.execute("SELECT lemma FROM forms WHERE word=?", (term,)).fetchone()
        lemma = exact["lemma"] if exact else alias["lemma"] if alias else None
        entry = (lemma and get(lemma)) or exact
        if entry is None and term.endswith("'s"):
            entry = get(term[:-2])
        if entry is None:
            raise HTTPException(404, "本地词典未收录这个词。")
        return {
            "term": term,
            "word": entry["word"],
            "phonetic": (exact or entry)["ipa"],
            "meanings": entry["meaning"].splitlines()[:6],
            "surfaceMeanings": exact["meaning"].splitlines()[:4]
            if exact and exact["word"] != entry["word"]
            else [],
            "source": "ECDICT",
        }
