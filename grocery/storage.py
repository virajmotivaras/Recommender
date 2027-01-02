"""SQLite JSON document repository and durable consumer change log."""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path


class Repository:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS stores(id TEXT PRIMARY KEY, document TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS snapshots(
                  id TEXT PRIMARY KEY, store_id TEXT NOT NULL, source_hash TEXT NOT NULL,
                  first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, document TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS snapshots_store ON snapshots(store_id, first_seen);
                CREATE TABLE IF NOT EXISTS changes(
                  sequence INTEGER PRIMARY KEY AUTOINCREMENT, snapshot_id TEXT UNIQUE NOT NULL,
                  created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, document TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS leases(name TEXT PRIMARY KEY, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS catalog_reviews(
                  snapshot_id TEXT PRIMARY KEY, document TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS image_extractions(
                  snapshot_id TEXT PRIMARY KEY, document TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS page_extractions(
                  key TEXT PRIMARY KEY, document TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS ai_spend(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, week TEXT NOT NULL,
                  cost_usd REAL NOT NULL, created_at TEXT NOT NULL);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def save_store(self, store):
        with self.connect() as db:
            db.execute("INSERT INTO stores VALUES(?,?) ON CONFLICT(id) DO UPDATE SET document=excluded.document",
                       (store["id"], json.dumps(store, ensure_ascii=False)))

    def save_snapshot(self, doc, now, image_extraction=None):
        """image_extraction marks a new snapshot as image-priced in the same transaction."""
        with self.connect() as db:
            result = db.execute("INSERT OR IGNORE INTO snapshots VALUES(?,?,?,?,?,?)",
                                (doc["id"], doc["store_id"], doc["source_hash"], now, now, json.dumps(doc, ensure_ascii=False)))
            created = result.rowcount == 1
            db.execute("UPDATE snapshots SET last_seen=? WHERE id=?", (now, doc["id"]))
            if created:
                db.execute("INSERT INTO changes(snapshot_id,created_at) VALUES(?,?)", (doc["id"], now))
                if image_extraction is not None:
                    db.execute("INSERT INTO image_extractions VALUES(?,?)",
                               (doc["id"], json.dumps(image_extraction, ensure_ascii=False)))
            return created

    def image_extraction(self, snapshot_id):
        with self.connect() as db:
            row = db.execute("SELECT document FROM image_extractions WHERE snapshot_id=?", (snapshot_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_image_extraction(self, snapshot_id, document):
        with self.connect() as db:
            db.execute("UPDATE image_extractions SET document=? WHERE snapshot_id=?",
                       (json.dumps(document, ensure_ascii=False), snapshot_id))

    def page_extraction(self, key):
        with self.connect() as db:
            row = db.execute("SELECT document FROM page_extractions WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_page_extraction(self, key, document, spend=None):
        """Persist a page result and its billed cost atomically; spend is (week, usd, now)."""
        with self.connect() as db:
            db.execute("INSERT INTO page_extractions VALUES(?,?) ON CONFLICT(key) DO UPDATE SET document=excluded.document",
                       (key, json.dumps(document, ensure_ascii=False)))
            if spend:
                db.execute("INSERT INTO ai_spend(week,cost_usd,created_at) VALUES(?,?,?)", spend)

    def ai_spend(self, week):
        with self.connect() as db:
            return db.execute("SELECT COALESCE(SUM(cost_usd),0) FROM ai_spend WHERE week=?", (week,)).fetchone()[0]

    def save_run(self, run):
        with self.connect() as db:
            db.execute("INSERT INTO runs VALUES(?,?) ON CONFLICT(id) DO UPDATE SET document=excluded.document",
                       (run["id"], json.dumps(run, ensure_ascii=False)))

    def save_catalog_review(self, snapshot_id, review):
        document = json.dumps(review, ensure_ascii=False, sort_keys=True)
        with self.connect() as db:
            result = db.execute("INSERT OR IGNORE INTO catalog_reviews VALUES(?,?)", (snapshot_id, document))
            if result.rowcount:
                return True
            existing = db.execute("SELECT document FROM catalog_reviews WHERE snapshot_id=?", (snapshot_id,)).fetchone()
            if existing["document"] != document:
                raise ValueError("A different catalog review already exists for this snapshot")
            return False

    def acquire(self, now):
        with self.connect() as db:
            return db.execute("INSERT INTO leases VALUES('fetch',?) ON CONFLICT(name) DO UPDATE SET expires=excluded.expires WHERE leases.expires < ?",
                              (now + 3600, now)).rowcount == 1

    def release(self):
        with self.connect() as db:
            db.execute("DELETE FROM leases WHERE name='fetch'")

    def documents(self, kind, limit=100, offset=0, store_id=None):
        if kind not in {"stores", "snapshots", "runs"}:
            raise ValueError("Unknown collection")
        where = " WHERE store_id=?" if kind == "snapshots" and store_id else ""
        args = [store_id] if where else []
        order = "first_seen DESC,id" if kind == "snapshots" else "id"
        with self.connect() as db:
            rows = db.execute(f"SELECT document FROM {kind}{where} ORDER BY {order} LIMIT ? OFFSET ?", [*args, limit, offset]).fetchall()
        return [json.loads(r[0]) for r in rows]

    def snapshot(self, snapshot_id):
        with self.connect() as db:
            row = db.execute("SELECT document,first_seen,last_seen FROM snapshots WHERE id=?", (snapshot_id,)).fetchone()
        return {**json.loads(row[0]), "first_seen": row[1], "last_seen": row[2]} if row else None

    def changes(self, after=0, limit=100):
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM changes WHERE sequence>? ORDER BY sequence LIMIT ?", (after, limit))]

    def catalog_state(self):
        """Cheap token that changes whenever the browsing catalog could change."""
        with self.connect() as db:
            return tuple(db.execute("""SELECT
                (SELECT COUNT(*) || ':' || COALESCE(MAX(last_seen), '') FROM snapshots),
                (SELECT COUNT(*) || ':' || COALESCE(SUM(LENGTH(document)), 0) FROM stores),
                (SELECT COUNT(*) || ':' || COALESCE(SUM(LENGTH(document)), 0) FROM runs),
                (SELECT COUNT(*) || ':' || COALESCE(SUM(LENGTH(document)), 0) FROM image_extractions),
                (SELECT COUNT(*) || ':' || COALESCE(SUM(LENGTH(document)), 0) FROM page_extractions),
                (SELECT COUNT(*) || ':' || COALESCE(SUM(LENGTH(document)), 0) FROM catalog_reviews)""").fetchone())

    def successful_week(self, week, city, *, retailer="willys"):
        with self.connect() as db:
            return db.execute("""SELECT 1 FROM runs
                WHERE json_extract(document,'$.week')=? AND json_extract(document,'$.city')=?
                AND json_extract(document,'$.retailer')=? AND json_extract(document,'$.status')='success'
                LIMIT 1""", (week, city, retailer)).fetchone() is not None
