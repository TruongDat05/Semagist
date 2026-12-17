"""Local SQLite FTS5 arXiv search index with verified scoped OAI-PMH coverage."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from itertools import islice
import gzip
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Callable, Iterable

from backend.app import catalog
from backend.app.core.config import get_settings
from backend.app.retrieval.arxiv_gateway import gateway_path

from .schemas import CODES, ResearchWorkSummary, summary

OAI_ENDPOINT = "https://oaipmh.arxiv.org/oai"


_STOPWORDS = frozenset(
    "a an the of for in on to with and or by from is are be as at via using based into their this that".split()
)
_INTRO_TERMS = frozenset(
    {"survey", "surveys", "tutorial", "review", "introduction", "introductory", "overview", "primer"}
)
_WORD_RE = re.compile(r"[\w.+−-]+")


def index_path() -> Path:
    explicit = os.getenv("ARXIV_LOCAL_INDEX_PATH", "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve()
    gw = gateway_path()
    if get_settings().app.environment in {"production", "beta"}:
        return gw.with_name("local-index.sqlite3")
    app_db = Path(get_settings().db_path).resolve()
    return app_db.with_name(app_db.stem + "-arxiv-index.sqlite3")


def _enabled_flag() -> bool | None:
    raw = os.getenv("ARXIV_LOCAL_INDEX_ENABLED", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return None


def _min_ready_papers() -> int:
    raw = os.getenv("ARXIV_LOCAL_INDEX_MIN_PAPERS", "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return 1


def _clean_space(text: str | None) -> str:
    return " ".join((text or "").split())


def _parse_version_date(raw: str | None) -> str:
    if not raw:
        return ""
    s = raw.strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        try:
            parsed = datetime.fromisoformat(s.replace("Z", "+00:00"))
            return parsed.replace(tzinfo=parsed.tzinfo or UTC).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            return ""
    try:
        dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError):
        return ""


def _parse_authors(row: dict) -> list[str]:
    parsed = row.get("authors_parsed")
    if isinstance(parsed, list) and parsed:
        names: list[str] = []
        for entry in parsed[:40]:
            if not isinstance(entry, list) or not entry:
                continue
            last = _clean_space(str(entry[0]) if len(entry) > 0 else "")
            first = _clean_space(str(entry[1]) if len(entry) > 1 else "")
            suffix = _clean_space(str(entry[2]) if len(entry) > 2 else "")
            full = " ".join(part for part in (first, last, suffix) if part)
            if full:
                names.append(full)
        if names:
            return names
    raw = _clean_space(str(row.get("authors") or ""))
    if not raw:
        return []
    parts = [p.strip() for p in re.split(r",|\band\b", raw) if p.strip()]
    return parts[:40]


def _normalize_categories(raw: str | Iterable[str] | None) -> list[str]:
    if isinstance(raw, str):
        tokens = raw.split()
    elif raw:
        tokens = [str(x).strip() for x in raw if str(x).strip()]
    else:
        tokens = []
    out: list[str] = []
    seen = set()
    for code in tokens:
        if code in CODES and code not in seen:
            seen.add(code)
            out.append(code)
    return out


def _normalize_snapshot_row(row: dict) -> dict | None:
    raw_id = _clean_space(str(row.get("id") or ""))
    if not re.fullmatch(catalog.ID_PATTERN, raw_id):
        return None
    base_id = re.sub(r"v\d+$", "", raw_id)
    title = _clean_space(str(row.get("title") or ""))
    if not title:
        return None
    cats = _normalize_categories(row.get("categories"))
    if not cats:
        return None
    versions = row.get("versions") if isinstance(row.get("versions"), list) else []
    latest_v = ""
    published = ""
    if versions:
        first_v = versions[0] if isinstance(versions[0], dict) else {}
        last_v = versions[-1] if isinstance(versions[-1], dict) else {}
        if isinstance(last_v.get("version"), str) and re.fullmatch(r"v[1-9]\d*", last_v["version"]):
            latest_v = last_v["version"]
        published = _parse_version_date(first_v.get("created"))
    if not latest_v and not re.search(r"v\d+$", raw_id):
        return None
    external_id = raw_id if re.search(r"v\d+$", raw_id) else f"{base_id}{latest_v}"
    updated = _parse_version_date(str(row.get("update_date") or "")) or published
    if not published:
        published = updated
    authors = _parse_authors(row)
    abstract = _clean_space(str(row.get("abstract") or ""))
    doi = _clean_space(str(row.get("doi") or "")).split()[0] if row.get("doi") else ""
    lic = _clean_space(str(row.get("license") or ""))
    return {
        "base_id": base_id,
        "external_id": external_id,
        "title": title,
        "norm_title": catalog.normalized_title(title),
        "authors_text": ", ".join(authors),
        "authors_json": json.dumps(authors, ensure_ascii=False),
        "abstract": abstract,
        "categories_text": " ".join(cats),
        "primary_category": cats[0],
        "published": published,
        "updated": updated,
        "doi": doi,
        "license": lic,
    }


def _row_to_summary(row: sqlite3.Row) -> ResearchWorkSummary:
    base_id = str(row["base_id"])
    external_id = str(row["external_id"])
    cats = [c for c in str(row["categories_text"]).split() if c in CODES]
    try:
        authors = json.loads(row["authors_json"])
        if not isinstance(authors, list):
            authors = []
    except ValueError:
        authors = []
    ids: dict[str, str] = {"arxiv": base_id}
    if row["doi"]:
        ids["doi"] = str(row["doi"])
    abs_url = f"https://arxiv.org/abs/{external_id}"
    return summary(
        "arxiv",
        external_id,
        "preprint",
        abs_url,
        str(row["title"]),
        [str(a) for a in authors][:40],
        ids,
        published=str(row["published"]) or None,
        updated_date=str(row["updated"]) or None,
        abstract=str(row["abstract"]) or None,
        categories=cats,
    )


def _fts_quote(token: str) -> str:
    cleaned = token.replace('"', " ").strip()
    return f'"{cleaned}"' if cleaned else ""


class LocalArxivIndex:
    """SQLite FTS5 local index for zero-API-call STEM discovery across arXiv metadata."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._ready_schema = False

    @contextmanager
    def db(self, *, readonly: bool = False):
        if not self.path.exists():
            self._ready_schema = False
            if readonly:
                raise FileNotFoundError(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        uri = self.path.as_uri() + "?mode=ro" if readonly else str(self.path)
        conn = sqlite3.connect(uri, uri=readonly, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            if not readonly and not self._ready_schema:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute("PRAGMA temp_store=MEMORY")
                self._ensure_schema(conn)
                self._ready_schema = True
            yield conn
        finally:
            conn.close()

    @staticmethod
    def _ensure_schema(conn: sqlite3.Connection) -> None:
        # Older snapshot imports disabled FTS triggers until EOF. Recover if
        # interrupted, before applying updates that assume FTS already matches.
        fts_intact = conn.execute(
            "SELECT count(*) FROM sqlite_master WHERE name IN ('papers_fts','papers_ai','papers_ad','papers_au')"
        ).fetchone()[0] == 4
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sync_state (
              key TEXT PRIMARY KEY,
              value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS missing_records (base_id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS papers (
              base_id TEXT PRIMARY KEY,
              external_id TEXT NOT NULL,
              title TEXT NOT NULL,
              norm_title TEXT NOT NULL,
              authors_text TEXT NOT NULL,
              authors_json TEXT NOT NULL,
              abstract TEXT NOT NULL,
              categories_text TEXT NOT NULL,
              primary_category TEXT NOT NULL,
              published TEXT NOT NULL,
              updated TEXT NOT NULL,
              doi TEXT NOT NULL DEFAULT '',
              license TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_local_papers_norm_title ON papers(norm_title);
            CREATE INDEX IF NOT EXISTS idx_local_papers_published ON papers(published DESC);
            CREATE INDEX IF NOT EXISTS idx_local_papers_primary_cat ON papers(primary_category, published DESC);
            CREATE VIRTUAL TABLE IF NOT EXISTS papers_fts USING fts5(
              title,
              authors_text,
              abstract,
              categories_text,
              content='papers',
              content_rowid='rowid',
              tokenize='unicode61 remove_diacritics 2'
            );
            """
        )
        if not fts_intact and conn.execute("SELECT 1 FROM papers LIMIT 1").fetchone():
            conn.execute("INSERT INTO papers_fts(papers_fts) VALUES('rebuild')")
        LocalArxivIndex._create_triggers(conn)

    @staticmethod
    def _create_triggers(conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TRIGGER IF NOT EXISTS track_missing AFTER DELETE ON papers BEGIN
              INSERT OR IGNORE INTO missing_records VALUES(old.base_id);
            END;
            CREATE TRIGGER IF NOT EXISTS clear_missing AFTER INSERT ON papers BEGIN
              DELETE FROM missing_records WHERE base_id=new.base_id;
            END;
            CREATE TRIGGER IF NOT EXISTS papers_ai AFTER INSERT ON papers BEGIN
              INSERT INTO papers_fts(rowid, title, authors_text, abstract, categories_text)
              VALUES (new.rowid, new.title, new.authors_text, new.abstract, new.categories_text);
            END;
            CREATE TRIGGER IF NOT EXISTS papers_ad AFTER DELETE ON papers BEGIN
              INSERT INTO papers_fts(papers_fts, rowid, title, authors_text, abstract, categories_text)
              VALUES ('delete', old.rowid, old.title, old.authors_text, old.abstract, old.categories_text);
            END;
            CREATE TRIGGER IF NOT EXISTS papers_au AFTER UPDATE ON papers BEGIN
              INSERT INTO papers_fts(papers_fts, rowid, title, authors_text, abstract, categories_text)
              VALUES ('delete', old.rowid, old.title, old.authors_text, old.abstract, old.categories_text);
              INSERT INTO papers_fts(rowid, title, authors_text, abstract, categories_text)
              VALUES (new.rowid, new.title, new.authors_text, new.abstract, new.categories_text);
            END;
            """
        )

    def paper_count(self) -> int:
        if not self.path.exists():
            return 0
        try:
            with self.db(readonly=True) as conn:
                row = conn.execute("SELECT COUNT(*) FROM papers").fetchone()
                return int(row[0]) if row else 0
        except sqlite3.Error:
            return 0

    def is_ready(self) -> bool:
        if _enabled_flag() is False or not self.path.exists():
            return False
        from .arxiv_sync import coverage_ready, read_state
        try:
            with self.db(readonly=True) as conn:
                if not coverage_ready(read_state(conn)) or conn.execute("SELECT 1 FROM missing_records LIMIT 1").fetchone():
                    return False
                minimum = _min_ready_papers()
                return conn.execute("SELECT 1 FROM papers LIMIT 1 OFFSET ?", (minimum - 1,)).fetchone() is not None
        except (sqlite3.Error, ValueError, TypeError):
            return False

    def stats(self) -> dict:
        if not self.path.exists():
            return {
                "path": str(self.path),
                "ready": False,
                "paper_count": 0,
                "missing_records": 0,
                "last_oai_sync": None,
                "snapshot_imported_at": None,
                "db_bytes": 0,
            }
        try:
            with self.db(readonly=True) as conn:
                count = int(conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0])
                missing_count = int(conn.execute("SELECT COUNT(*) FROM missing_records").fetchone()[0])
                state = {
                    str(r["key"]): str(r["value"])
                    for r in conn.execute("SELECT key, value FROM sync_state").fetchall()
                }
        except sqlite3.Error:
            count, missing_count, state = 0, 0, {}
        return {
            "path": str(self.path),
            "ready": self.is_ready(),
            "sync": json.loads(state.get("sync_v2", "{}")),
            "paper_count": count,
            "missing_records": missing_count,
            "last_oai_sync": state.get("last_oai_sync"),
            "snapshot_imported_at": state.get("snapshot_imported_at"),
            "db_bytes": self.path.stat().st_size if self.path.exists() else 0,
        }

    def upsert_records(self, records: Iterable[dict], *, connection=None) -> int:
        sql = """
            INSERT INTO papers (
              base_id, external_id, title, norm_title, authors_text, authors_json,
              abstract, categories_text, primary_category, published, updated, doi, license
            ) VALUES (
              :base_id, :external_id, :title, :norm_title, :authors_text, :authors_json,
              :abstract, :categories_text, :primary_category, :published, :updated, :doi, :license
            )
            ON CONFLICT(base_id) DO UPDATE SET
              external_id=excluded.external_id,
              title=excluded.title,
              norm_title=excluded.norm_title,
              authors_text=excluded.authors_text,
              authors_json=excluded.authors_json,
              abstract=excluded.abstract,
              categories_text=excluded.categories_text,
              primary_category=excluded.primary_category,
              published=CASE WHEN excluded.published != '' THEN excluded.published ELSE papers.published END,
              updated=excluded.updated,
              doi=CASE WHEN excluded.doi != '' THEN excluded.doi ELSE papers.doi END,
              license=CASE WHEN excluded.license != '' THEN excluded.license ELSE papers.license END
            WHERE excluded.external_id LIKE excluded.base_id || 'v%'
              AND substr(excluded.external_id, length(excluded.base_id)+2) GLOB '[1-9]*'
              AND substr(excluded.external_id, length(excluded.base_id)+2) NOT GLOB '*[^0-9]*'
              AND (
                NOT (papers.external_id LIKE papers.base_id || 'v%'
                     AND substr(papers.external_id, length(papers.base_id)+2) GLOB '[1-9]*'
                     AND substr(papers.external_id, length(papers.base_id)+2) NOT GLOB '*[^0-9]*')
                OR CAST(substr(excluded.external_id, length(excluded.base_id)+2) AS INTEGER)
                   >= CAST(substr(papers.external_id, length(papers.base_id)+2) AS INTEGER)
              )
              AND (excluded.external_id, excluded.title, excluded.authors_json, excluded.abstract,
                   excluded.categories_text, excluded.published, excluded.updated, excluded.doi, excluded.license)
               IS NOT (papers.external_id, papers.title, papers.authors_json, papers.abstract,
                       papers.categories_text, papers.published, papers.updated, papers.doi, papers.license)
        """
        # Keep FTS triggers active throughout an interrupted snapshot import.
        inserted = 0
        source = iter(records)
        with (nullcontext(connection) if connection is not None else self.db()) as conn:
            while batch := list(islice(source, 5000)):
                if connection is None:
                    conn.execute("BEGIN IMMEDIATE")
                try:
                    inserted += conn.executemany(sql, batch).rowcount
                    if connection is None:
                        conn.execute("COMMIT")
                except BaseException:
                    if connection is None:
                        conn.execute("ROLLBACK")
                    raise
        return inserted

    def upsert_summaries(self, items: Iterable[ResearchWorkSummary]) -> int:
        records: list[dict] = []
        for item in items:
            if item.record.source != "arxiv":
                continue
            ext = item.version.external_id
            if not re.search(r"v[1-9]\d*$", ext):
                continue
            base_id = re.sub(r"v\d+$", "", ext)
            cats = _normalize_categories(item.categories)
            if not base_id or not item.title or not cats:
                continue
            records.append(
                {
                    "base_id": base_id,
                    "external_id": ext,
                    "title": _clean_space(item.title),
                    "norm_title": catalog.normalized_title(item.title),
                    "authors_text": ", ".join(item.authors[:40]),
                    "authors_json": json.dumps(item.authors[:40], ensure_ascii=False),
                    "abstract": _clean_space(item.abstract or ""),
                    "categories_text": " ".join(cats),
                    "primary_category": cats[0],
                    "published": item.published or "",
                    "updated": item.updated_date or item.published or "",
                    "doi": item.record.ids.get("doi", ""),
                    "license": "",
                }
            )
        if not records:
            return 0
        return self.upsert_records(records)

    def ingest_kaggle_jsonl(self, snapshot_path, *, limit=None, progress_cb=None):
        from .arxiv_sync import writer_lock
        with writer_lock(self) as acquired:
            if not acquired:
                raise RuntimeError("arXiv index writer busy")
            return self._ingest_kaggle_jsonl(snapshot_path, limit=limit, progress_cb=progress_cb)

    def _ingest_kaggle_jsonl(
        self,
        snapshot_path: str | Path,
        *,
        limit: int | None = None,
        progress_cb: Callable[[int], None] | None = None,
    ) -> dict:
        """Stream official Kaggle/S3 arXiv metadata JSONL (.json or .json.gz) into SQLite FTS5."""
        src = Path(snapshot_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(src)
        started = time.perf_counter()
        opener = gzip.open if src.suffix == ".gz" else open

        invalid = 0

        def gen():
            nonlocal invalid
            seen = 0
            with opener(src, "rt", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        invalid += 1
                        continue
                    rec = _normalize_snapshot_row(obj)
                    if rec is None:
                        invalid += 1
                        continue
                    yield rec
                    seen += 1
                    if progress_cb and seen % 25000 == 0:
                        progress_cb(seen)
                    if limit is not None and seen >= limit:
                        break

        # Invalidate previous coverage before modifying a snapshot in batches.
        from .arxiv_sync import read_state, write_state
        with self.db() as conn:
            write_state(conn, {"scopes": {}, "status": "importing"})
        count = self.upsert_records(gen())
        now_iso = datetime.now(UTC).isoformat()
        with self.db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO sync_state(key, value) VALUES('snapshot_imported_at', ?)",
                (now_iso,),
            )
        with self.db() as conn:
            state = read_state(conn)
            state.update(status="snapshot_unverified", invalid_rows=invalid)
            write_state(conn, state)
        return {
            "invalid": invalid,
            "imported": count,
            "elapsed_seconds": round(time.perf_counter() - started, 2),
            "total_papers": self.paper_count(),
        }

    @staticmethod
    def parse_oai_page(xml_bytes: bytes) -> tuple[list[dict], str | None]:
        from .arxiv_sync import parse_page
        rows, _, token = parse_page(xml_bytes)
        return rows, token

    async def sync_oai_pmh(
        self, *, from_date=None, until_date=None, set_spec=None,
        max_pages=50, endpoint=OAI_ENDPOINT, pace_seconds=3.0,
    ) -> dict:
        """Legacy entrypoint: only a complete scoped backfill establishes coverage."""
        from .arxiv_sync import sync_once
        return await sync_once(
            self, from_date=from_date, until_date=until_date, set_spec=set_spec,
            max_pages=max_pages, endpoint=endpoint, pace_seconds=pace_seconds,
        )

    def search(
        self,
        q: str,
        fields: list[str],
        mode: str = "all",
        offset: int = 0,
        *,
        sort: str = "relevance",
        lower: date | None = None,
        upper: date | None = None,
        size: int = 20,
        intro: bool = False,
    ) -> list[ResearchWorkSummary] | None:
        """Query local FTS5 index. Returns None when index is unpopulated or exact ID is missing."""
        if not self.is_ready():
            return None
        from .scope import equivalent_codes, supported_codes
        allowed = equivalent_codes(supported_codes())
        if fields and not set(fields) <= allowed:
            return None
        if fields:
            fields = sorted(equivalent_codes(fields))
        elif not CODES <= allowed:
            fields = sorted(allowed)

        clean_q = (q or "").strip()
        exact = catalog.identifier_query(clean_q)

        with self.db(readonly=True) as conn:
            if exact:
                base_id = re.sub(r"v\d+$", "", exact)
                row = conn.execute("SELECT * FROM papers WHERE base_id=?", (base_id,)).fetchone()
                if not row:
                    # Brand-new arXiv paper posted after last OAI-PMH sync -> let caller hit live API.
                    return None
                item = _row_to_summary(row)
                if not catalog.matches_requested_id(item.version.external_id, exact):
                    return None
                if fields and not set(fields).intersection(item.categories):
                    return []
                if lower and (not item.published or item.published[:10] < lower.isoformat()):
                    return []
                if upper and (not item.published or item.published[:10] > upper.isoformat()):
                    return []
                return [item]

            terms = [t for t in _WORD_RE.findall(clean_q) if re.search(r"\w", t)][:32]
            where_clauses: list[str] = []
            sql_params: list = []

            if fields:
                cat_clauses = []
                for code in fields:
                    cat_clauses.append("(' ' || p.categories_text || ' ') LIKE ?")
                    sql_params.append(f"% {code} %")
                where_clauses.append("(" + " OR ".join(cat_clauses) + ")")
            if lower:
                where_clauses.append("substr(p.published, 1, 10) >= ?")
                sql_params.append(lower.isoformat())
            if upper:
                where_clauses.append("substr(p.published, 1, 10) <= ?")
                sql_params.append(upper.isoformat())

            effective_sort = "newest" if sort == "relevance" and not terms else sort

            # Category/date browse can use the publication-date index.
            if not terms:
                order = "p.published ASC" if effective_sort == "oldest" else "p.published DESC"
                where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
                rows = conn.execute(
                    f"SELECT p.* FROM papers p {where_sql} ORDER BY {order} LIMIT ? OFFSET ?",
                    (*sql_params, size, offset),
                ).fetchall()
                return [_row_to_summary(r) for r in rows]

            def _run_fts(match_expr: str) -> list[sqlite3.Row]:
                if not match_expr:
                    return []
                clauses = ["papers_fts MATCH ?", *where_clauses]
                params = [match_expr, *sql_params]
                if effective_sort == "newest":
                    order_sql = "p.published DESC"
                elif effective_sort == "oldest":
                    order_sql = "p.published ASC"
                else:
                    order_sql = "(p.norm_title = ?) DESC, bm25(papers_fts, 10.0, 4.0, 1.0, 3.0) ASC"
                    params.append(catalog.normalized_title(clean_q))
                return conn.execute(
                    f"""
                    SELECT p.* FROM papers_fts
                    JOIN papers p ON p.rowid = papers_fts.rowid
                    WHERE {' AND '.join(clauses)}
                    ORDER BY {order_sql}, p.rowid
                    LIMIT ? OFFSET ?
                    """,
                    (*params, size, offset),
                ).fetchall()

            content_terms = [t for t in terms if t.lower() not in _STOPWORDS]
            search_terms = content_terms if len(content_terms) >= 2 else terms

            if intro:
                topic = [t for t in search_terms if t.lower() not in _INTRO_TERMS] or search_terms
                topic_expr = " AND ".join(_fts_quote(t) for t in topic)
                intro_expr = " OR ".join(sorted(_INTRO_TERMS))
                rows = _run_fts(f"({topic_expr}) AND ({intro_expr})")
            elif mode == "ti":
                expr = " AND ".join(f"title:{_fts_quote(t)}" for t in search_terms if _fts_quote(t))
                rows = _run_fts(expr)
            elif mode == "au":
                expr = " AND ".join(f"authors_text:{_fts_quote(t)}" for t in terms if _fts_quote(t))
                rows = _run_fts(expr)
            else:
                expr = " AND ".join(_fts_quote(t) for t in search_terms if _fts_quote(t))
                rows = _run_fts(expr)

            # Rank before applying LIMIT/OFFSET so pages cannot overlap.
            return [_row_to_summary(row) for row in rows]


_INDEXES: dict[str, LocalArxivIndex] = {}


def local_index() -> LocalArxivIndex:
    path = index_path()
    return _INDEXES.setdefault(str(path), LocalArxivIndex(path))
