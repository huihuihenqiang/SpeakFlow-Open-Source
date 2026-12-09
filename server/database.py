"""Initialize the database. Run before accepting requests with a single app worker."""

from . import core, learning, live, podcast, practice, speech


def initialize():
    with core.db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        core.init_core(c)
        learning.init_learning(c)
        practice.init_practice(c)
        live.init_live(c)
        speech.init_speech(c)
        podcast.init_podcast(c)
        for path in sorted((core.ROOT / "server" / "migrations").glob("*.sql")):
            version = int(path.name.split("_", 1)[0])
            if not c.execute(
                "SELECT 1 FROM migrations WHERE version=?", (version,)
            ).fetchone():
                # executescript commits implicit transactions before running. Include both
                # the DDL and its journal row in the same explicit SQLite transaction.
                c.executescript(
                    f"BEGIN IMMEDIATE;\n{path.read_text()}\nINSERT INTO migrations(version) VALUES({version});\nCOMMIT;"
                )


if __name__ == "__main__":
    initialize()
