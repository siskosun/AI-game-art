"""Transactional state and immutable evidence. No credentials live here."""

import base64
import hashlib
import io
import json
import os
import re
import sqlite3
import tempfile
import threading
import zipfile
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from .errors import ArtError

MAX_IMAGE_BYTES = 32 * 1024 * 1024
MAX_IMAGE_PIXELS = 16 * 1024 * 1024
JSON_FIELDS = {"spec", "dependencies", "request", "metadata", "qa", "dimensions", "data",
               "manifest", "validation", "candidates", "holdout_subjects", "scores", "dependency_snapshot"}


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(data: bytes):
    return hashlib.sha256(data).hexdigest()


def decode_row(row):
    if row is None:
        return None
    result = dict(row)
    for key in JSON_FIELDS & result.keys():
        if result[key] is not None:
            result[key] = json.loads(result[key])
    return result


SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, brief TEXT NOT NULL, target_engine TEXT NOT NULL,
 budget_usd REAL NOT NULL CHECK(budget_usd>=0), active_style_id TEXT, demo_key TEXT UNIQUE, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS objects (
 hash TEXT PRIMARY KEY, ext TEXT NOT NULL, bytes INTEGER NOT NULL, width INTEGER NOT NULL,
 height INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS styles (
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), version INTEGER NOT NULL,
 name TEXT NOT NULL, fingerprint TEXT NOT NULL, spec TEXT NOT NULL, created_at TEXT NOT NULL,
 UNIQUE(project_id,version)
);
CREATE TABLE IF NOT EXISTS assets (
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), slug TEXT NOT NULL,
 name TEXT NOT NULL, category TEXT NOT NULL, family TEXT NOT NULL, entity TEXT NOT NULL,
 style_id TEXT NOT NULL REFERENCES styles(id), spec TEXT NOT NULL, dependencies TEXT NOT NULL,
 canonical_id TEXT REFERENCES assets(id), revision INTEGER NOT NULL DEFAULT 1,
 status TEXT NOT NULL DEFAULT 'planned', current_attempt_id TEXT, approved_attempt_id TEXT,
 created_at TEXT NOT NULL, UNIQUE(project_id,slug)
);
CREATE TABLE IF NOT EXISTS attempts (
 id TEXT PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES assets(id), provider TEXT NOT NULL,
 model TEXT NOT NULL, actor TEXT NOT NULL, state TEXT NOT NULL,
 estimated_cost REAL NOT NULL CHECK(estimated_cost>=0), actual_cost REAL CHECK(actual_cost>=0),
 idempotency_key TEXT, input_fingerprint TEXT NOT NULL, request TEXT NOT NULL,
 dependency_snapshot TEXT NOT NULL, style_id TEXT NOT NULL REFERENCES styles(id), asset_revision INTEGER NOT NULL,
 job_id TEXT, source_hash TEXT REFERENCES objects(hash), output_hash TEXT REFERENCES objects(hash),
 qa TEXT, metadata TEXT NOT NULL DEFAULT '{}', error TEXT,
 lease_owner TEXT, lease_until REAL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 UNIQUE(asset_id,idempotency_key)
);
CREATE TABLE IF NOT EXISTS reviews (
 id TEXT PRIMARY KEY, attempt_id TEXT NOT NULL REFERENCES attempts(id), decision TEXT NOT NULL,
 actor TEXT NOT NULL, actor_type TEXT NOT NULL, note TEXT NOT NULL, dimensions TEXT NOT NULL,
 created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL REFERENCES projects(id),
 kind TEXT NOT NULL, data TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS exports (
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), target TEXT NOT NULL,
 status TEXT NOT NULL, path TEXT NOT NULL, manifest TEXT NOT NULL, validation TEXT NOT NULL,
 created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evaluations (
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), name TEXT NOT NULL,
 actor TEXT NOT NULL, candidates TEXT NOT NULL, holdout_subjects TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'open', scores TEXT, reviewer TEXT, reviewer_type TEXT,
 notes TEXT, created_at TEXT NOT NULL, completed_at TEXT
);
CREATE TABLE IF NOT EXISTS holdouts (
 project_id TEXT NOT NULL REFERENCES projects(id), subject TEXT NOT NULL, evaluation_id TEXT NOT NULL,
 PRIMARY KEY(project_id,subject)
);
CREATE INDEX IF NOT EXISTS attempts_state ON attempts(state,lease_until);
CREATE INDEX IF NOT EXISTS attempts_asset ON attempts(asset_id,created_at);
CREATE INDEX IF NOT EXISTS assets_project ON assets(project_id);
CREATE INDEX IF NOT EXISTS events_project ON events(project_id,id);
PRAGMA user_version=1;
"""


class Store:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db_path = self.root / "state.sqlite3"
        self._object_lock = threading.RLock()
        for subdir in ("objects", "work", "exports"):
            (self.root / subdir).mkdir(exist_ok=True, mode=0o700)
        with closing(self.connect()) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise ArtError("schema_version", "This workspace needs a newer AI Game Art version", 409)
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    def connect(self):
        db = sqlite3.connect(self.db_path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=15000")
        return db

    @contextmanager
    def transaction(self):
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def one(self, sql, args=(), db=None):
        if db is not None:
            return decode_row(db.execute(sql, args).fetchone())
        with closing(self.connect()) as conn:
            return decode_row(conn.execute(sql, args).fetchone())

    def all(self, sql, args=(), db=None):
        if db is not None:
            return [decode_row(r) for r in db.execute(sql, args).fetchall()]
        with closing(self.connect()) as conn:
            return [decode_row(r) for r in conn.execute(sql, args).fetchall()]

    def required(self, table, item_id, db=None):
        if table not in {"projects", "styles", "assets", "attempts", "exports", "evaluations"}:
            raise ValueError("Unknown table")
        row = self.one(f"SELECT * FROM {table} WHERE id=?", (item_id,), db)
        if row is None:
            raise ArtError("not_found", f"{table.rstrip('s')} not found", 404)
        return row

    def event(self, db, project_id, kind, data):
        db.execute("INSERT INTO events(project_id,kind,data,created_at) VALUES(?,?,?,?)",
                   (project_id, kind, canonical(data), utcnow()))

    def object_path(self, object_hash):
        if not isinstance(object_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", object_hash):
            raise ArtError("invalid_hash", "Invalid object hash")
        row = self.one("SELECT * FROM objects WHERE hash=?", (object_hash,))
        if row is None:
            raise ArtError("object_not_found", "Reference image not found", 404)
        path = self.root / "objects" / (object_hash + row["ext"])
        if path.is_symlink() or not path.is_file():
            raise ArtError("object_missing", "Image evidence is missing or unsafe", 409)
        if digest(path.read_bytes()) != object_hash:
            raise ArtError("integrity", "Image evidence has changed on disk", 409)
        return path

    def put_image(self, data: bytes):
        if not data or len(data) > MAX_IMAGE_BYTES:
            raise ArtError("image_size", "Image must be between 1 byte and 32 MiB")
        try:
            with Image.open(io.BytesIO(data)) as image:
                if image.format not in {"PNG", "JPEG", "WEBP"}:
                    raise ArtError("image_format", "Use PNG, JPEG or WebP raster images")
                if getattr(image, "n_frames", 1) != 1:
                    raise ArtError("animated_image", "Import animation as an explicit sprite sheet")
                width, height = image.size
                if width < 1 or height < 1 or width * height > MAX_IMAGE_PIXELS or max(width, height) > 8192:
                    raise ArtError("image_dimensions", "Image exceeds the 16 megapixel / 8192-pixel-side limit")
                ext = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}[image.format]
                image.verify()
            # Decode once to reject truncated images before storing them as evidence.
            with Image.open(io.BytesIO(data)) as image:
                image.load()
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError,
                Image.DecompressionBombWarning) as exc:
            raise ArtError("invalid_image", "Image cannot be safely decoded") from exc
        object_hash = digest(data)
        path = self.root / "objects" / (object_hash + ext)
        with self._object_lock:
            if path.exists():
                if path.is_symlink() or digest(path.read_bytes()) != object_hash:
                    raise ArtError("integrity", "Existing image object is damaged", 409)
            else:
                handle, tmp = tempfile.mkstemp(prefix=".ingest-", dir=path.parent)
                try:
                    with os.fdopen(handle, "wb") as stream:
                        stream.write(data)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(tmp, path)
                finally:
                    if os.path.exists(tmp):
                        os.unlink(tmp)
            with self.transaction() as db:
                db.execute("INSERT OR IGNORE INTO objects VALUES(?,?,?,?,?,?)",
                           (object_hash, ext, len(data), width, height, utcnow()))
        return {"object_hash": object_hash, "image_url": f"/api/objects/{object_hash}",
                "width": width, "height": height}

    def put_base64(self, value):
        try:
            data = base64.b64decode(value, validate=True)
        except (ValueError, base64.binascii.Error) as exc:
            raise ArtError("invalid_base64", "Image data must be base64 encoded") from exc
        return self.put_image(data)

    def backup(self, destination: str | Path):
        destination = Path(destination).expanduser().resolve()
        if destination.exists():
            raise ArtError("exists", "Backup destination already exists", 409)
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Consistent SQLite snapshot; immutable objects added later do not affect it.
        with tempfile.TemporaryDirectory() as temp:
            snapshot = Path(temp) / "state.sqlite3"
            with closing(self.connect()) as source, closing(sqlite3.connect(snapshot)) as target:
                source.backup(target)
            with closing(sqlite3.connect(snapshot)) as snap:
                rows = snap.execute("SELECT hash,ext FROM objects").fetchall()
            entries = {"state.sqlite3": snapshot}
            for sha, ext in rows:
                entries[f"objects/{sha}{ext}"] = self.object_path(sha)
            # Exports are derived and can be rebuilt; records remain historical.
            manifest = {"format": "ai-game-art-workspace", "version": 1, "created_at": utcnow(),
                        "files": {k: digest(v.read_bytes()) for k, v in entries.items()}}
            with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("backup-manifest.json", canonical(manifest))
                for name, path in entries.items():
                    archive.write(path, name)
        return {"path": str(destination), "objects": len(rows), "sha256": digest(destination.read_bytes())}


def restore_backup(source: str | Path, destination: str | Path):
    """Restore into a fresh workspace; never overwrite an existing database."""
    destination = Path(destination).expanduser().resolve()
    if destination.exists() and any(destination.iterdir()):
        raise ArtError("exists", "Restore destination must be empty", 409)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(source) as archive, tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        infos = archive.infolist()
        if sum(i.file_size for i in infos) > 4 * 1024**3 or len(infos) > 100000:
            raise ArtError("archive_size", "Backup is too large")
        for info in infos:
            limit = 256 * 1024**2 if info.filename == "state.sqlite3" else 32 * 1024**2
            if info.file_size > limit:
                raise ArtError("archive_size", "A backup entry exceeds its supported size limit")
        names = [i.filename for i in infos]
        if len(set(names)) != len(names) or "backup-manifest.json" not in names:
            raise ArtError("archive_format", "Invalid backup index")
        if archive.getinfo("backup-manifest.json").file_size > 32 * 1024**2:
            raise ArtError("archive_format", "Backup manifest is too large")
        manifest = json.loads(archive.read("backup-manifest.json"))
        if manifest.get("format") != "ai-game-art-workspace" or manifest.get("version") != 1:
            raise ArtError("archive_format", "Unsupported backup format")
        files = manifest.get("files", {})
        if set(names) != set(files) | {"backup-manifest.json"} or "state.sqlite3" not in files:
            raise ArtError("archive_format", "Backup file list does not match")
        for name, sha in files.items():
            if name != "state.sqlite3" and not re.fullmatch(r"objects/[a-f0-9]{64}\.(png|jpg|webp)", name):
                raise ArtError("archive_path", "Unexpected backup path")
            data = archive.read(name)
            if digest(data) != sha:
                raise ArtError("integrity", f"Backup checksum mismatch: {name}")
            if name.startswith("objects/") and digest(data) != Path(name).stem:
                raise ArtError("integrity", f"Backup content address mismatch: {name}")
            path = Path(temp) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        db_path = Path(temp) / "state.sqlite3"
        with closing(sqlite3.connect(db_path)) as db:
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ArtError("integrity", "Backup database is damaged")
            if db.execute("PRAGMA foreign_key_check").fetchall():
                raise ArtError("integrity", "Backup database has broken references")
            if db.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise ArtError("schema_version", "Unsupported backup database schema")
            expected = {f"objects/{sha}{ext}" for sha, ext in db.execute("SELECT hash,ext FROM objects")}
            if expected != set(files) - {"state.sqlite3"}:
                raise ArtError("integrity", "Backup object index does not match database")
            # Ambiguous in-flight calls require reconciliation after a restore, never replay.
            db.execute("UPDATE attempts SET state='unknown',lease_owner=NULL,lease_until=NULL,"
                       "error='Restored job; reconcile before retry' WHERE state IN ('running','queued')")
            db.execute("UPDATE exports SET status='historical',path=''")
            db.commit()
        destination.mkdir(exist_ok=True, mode=0o700)
        for path in Path(temp).iterdir():
            os.replace(path, destination / path.name)
    store = Store(destination)
    return {"path": str(store.root), "status": "restored"}
