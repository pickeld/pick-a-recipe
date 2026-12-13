"""Kitchen tables and their migrations.

Unlike ui/database.py, which re-applies idempotent ALTERs on every boot, the
kitchen schema is versioned: each migration runs once, in order, and the
applied version is recorded in ``kitchen_schema_version``. Add a migration by
appending to ``MIGRATIONS``; never edit one that has shipped.

Nullable columns on existing tables go in ``ADDED_COLUMNS`` instead: they are
added by ``ALTER TABLE ... ADD COLUMN`` (no table rewrite) whenever missing, on
every boot, like ui/database.py's ``_add_column``. That keeps them free of the
version numbering, so two branches can each add a column without colliding.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import urllib.parse
from contextlib import contextmanager
from typing import Iterator

import tenancy
from config import DATA_DIR, DB_FILE
from helpers import setup_logger

logger = setup_logger(__name__)

IMAGES_DIR = os.path.join(DATA_DIR, "images")

_init_lock = threading.Lock()
# The database files already migrated in this process (None: none yet).
_initialized_for: set[str] | None = None


def db_file() -> str:
    """The kitchen database for the tenant in effect (the default one without a tenant)."""
    tenant = tenancy.current()
    return DB_FILE if tenant is None else tenancy.kitchen_db_file(tenant)


def images_dir() -> str:
    """Where the tenant in effect keeps recipe images."""
    tenant = tenancy.current()
    return IMAGES_DIR if tenant is None else tenancy.images_dir(tenant)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(db_file(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def connect_readonly() -> Iterator[sqlite3.Connection]:
    """A read-only connection to an existing database: it cannot create, migrate or write.

    Raises ``sqlite3.OperationalError`` when the file does not exist.
    """
    uri = "file:" + urllib.parse.quote(os.path.abspath(db_file())) + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        yield conn
    finally:
        conn.close()


_V1 = """
        CREATE TABLE recipes (
            id TEXT PRIMARY KEY,
            slug TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            servings REAL,
            yield_text TEXT NOT NULL DEFAULT '',
            prep_time TEXT NOT NULL DEFAULT '',
            cook_time TEXT NOT NULL DEFAULT '',
            total_time TEXT NOT NULL DEFAULT '',
            total_minutes INTEGER,
            source_url TEXT NOT NULL DEFAULT '',
            source_kind TEXT NOT NULL DEFAULT 'manual',
            language TEXT NOT NULL DEFAULT '',
            cuisine TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT '',
            history_id INTEGER UNIQUE,
            schema_json TEXT NOT NULL DEFAULT '{}',
            created_by TEXT,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE INDEX idx_recipes_source_url ON recipes(source_url);
        CREATE INDEX idx_recipes_name ON recipes(name COLLATE NOCASE);

        CREATE TABLE recipe_images (
            id TEXT PRIMARY KEY,
            recipe_id TEXT NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            filename TEXT NOT NULL,
            position INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE INDEX idx_recipe_images_recipe ON recipe_images(recipe_id, position);

        CREATE TABLE recipe_ingredients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipe_id TEXT NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            section TEXT NOT NULL DEFAULT '',
            food TEXT NOT NULL,
            quantity TEXT NOT NULL DEFAULT '',
            quantity_value REAL,
            quantity_max REAL,
            unit TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            raw TEXT NOT NULL DEFAULT '',
            optional INTEGER NOT NULL DEFAULT 0,
            scalable INTEGER NOT NULL DEFAULT 1
        );
        CREATE INDEX idx_recipe_ingredients_recipe ON recipe_ingredients(recipe_id, position);
        CREATE INDEX idx_recipe_ingredients_food ON recipe_ingredients(food COLLATE NOCASE);

        CREATE TABLE recipe_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipe_id TEXT NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            section TEXT NOT NULL DEFAULT '',
            text TEXT NOT NULL,
            timers TEXT NOT NULL DEFAULT '[]',
            ingredient_refs TEXT NOT NULL DEFAULT '[]'
        );
        CREATE INDEX idx_recipe_steps_recipe ON recipe_steps(recipe_id, position);

        CREATE TABLE recipe_nutrition (
            recipe_id TEXT PRIMARY KEY REFERENCES recipes(id) ON DELETE CASCADE,
            per_serving TEXT NOT NULL,
            total TEXT NOT NULL,
            matched INTEGER NOT NULL DEFAULT 0,
            usable INTEGER NOT NULL DEFAULT 0,
            servings REAL,
            source TEXT NOT NULL DEFAULT 'auto',
            breakdown TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );

        CREATE TABLE tags (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE
        );
        CREATE TABLE recipe_tags (
            recipe_id TEXT NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
            PRIMARY KEY (recipe_id, tag_id)
        );

        CREATE TABLE collections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            created_by TEXT,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE TABLE collection_recipes (
            collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
            recipe_id TEXT NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            position INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (collection_id, recipe_id)
        );

        CREATE VIRTUAL TABLE recipes_fts USING fts5(
            recipe_id UNINDEXED, name, description, ingredients, tags,
            tokenize = 'unicode61 remove_diacritics 2'
        );

        CREATE TABLE user_recipe_meta (
            username TEXT NOT NULL,
            recipe_id TEXT NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            favorite INTEGER NOT NULL DEFAULT 0,
            rating INTEGER,
            note TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            PRIMARY KEY (username, recipe_id)
        );

        CREATE TABLE cook_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            recipe_id TEXT NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            cooked_on TEXT NOT NULL,
            servings REAL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE INDEX idx_cook_log_recipe ON cook_log(recipe_id, cooked_on);
        CREATE INDEX idx_cook_log_user ON cook_log(username, cooked_on);

        CREATE TABLE meal_plan_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_date TEXT NOT NULL,
            slot TEXT NOT NULL,
            position INTEGER NOT NULL DEFAULT 0,
            recipe_id TEXT REFERENCES recipes(id) ON DELETE CASCADE,
            title TEXT NOT NULL DEFAULT '',
            servings REAL,
            leftover_of INTEGER REFERENCES meal_plan_entries(id) ON DELETE SET NULL,
            note TEXT NOT NULL DEFAULT '',
            created_by TEXT,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE INDEX idx_meal_plan_date ON meal_plan_entries(plan_date, slot, position);

        CREATE TABLE shopping_lists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            archived INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE TABLE shopping_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            list_id INTEGER NOT NULL REFERENCES shopping_lists(id) ON DELETE CASCADE,
            food TEXT NOT NULL,
            quantity_value REAL,
            unit TEXT NOT NULL DEFAULT '',
            aisle TEXT NOT NULL DEFAULT 'other',
            checked INTEGER NOT NULL DEFAULT 0,
            excluded INTEGER NOT NULL DEFAULT 0,
            position INTEGER NOT NULL DEFAULT 0,
            note TEXT NOT NULL DEFAULT '',
            source_recipes TEXT NOT NULL DEFAULT '[]',
            manual INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE INDEX idx_shopping_items_list ON shopping_items(list_id, aisle, position);

        CREATE TABLE pantry_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            food TEXT NOT NULL,
            quantity_value REAL,
            unit TEXT NOT NULL DEFAULT '',
            staple INTEGER NOT NULL DEFAULT 0,
            expires_on TEXT,
            note TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE INDEX idx_pantry_food ON pantry_items(food COLLATE NOCASE);

        CREATE TABLE aisle_overrides (
            food_key TEXT PRIMARY KEY,
            aisle TEXT NOT NULL
        );

        CREATE TABLE ics_tokens (
            username TEXT PRIMARY KEY,
            token_hash TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );

        CREATE TABLE share_links (
            token_hash TEXT PRIMARY KEY,
            recipe_id TEXT NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            created_by TEXT,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE INDEX idx_share_links_recipe ON share_links(recipe_id);

        CREATE TABLE kitchen_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
"""

# Each entry is one SQL script. executescript() commits whatever is open
# before it starts, so the transaction has to live inside the script itself.
# v2: on-demand translations (kitchen/translate.py), one row per recipe and
# target language. payload holds only words; quantities stay on the original.
_V2 = """
        CREATE TABLE recipe_translations (
            recipe_id TEXT NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            lang TEXT NOT NULL,
            payload TEXT NOT NULL,
            source_hash TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            PRIMARY KEY (recipe_id, lang)
        );
"""

# v3: event menus (kitchen/events.py). An event is a Shabbat or holiday meal
# with a guest count; its dishes are library recipes, each in an optional
# course. Deleting a recipe removes its dishes, deleting an event its dishes.
_V3 = """
        CREATE TABLE events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            event_date TEXT NOT NULL,
            guests INTEGER NOT NULL,
            preset TEXT,
            courses TEXT NOT NULL DEFAULT '[]',
            note TEXT NOT NULL DEFAULT '',
            created_by TEXT,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE INDEX idx_events_date ON events(event_date);

        CREATE TABLE event_dishes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
            recipe_id TEXT NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            course TEXT,
            position INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX idx_event_dishes_event ON event_dishes(event_id, position);
        CREATE INDEX idx_event_dishes_recipe ON event_dishes(recipe_id);
"""

# Kosher tagging is gone: its cached rule set. The recipes.kosher_auto and
# kosher_override columns are dropped by ``_drop_removed_columns``, because a
# fresh database never had them and SQL here cannot test for that.
_V4 = """
        DELETE FROM kitchen_meta WHERE key = 'kosher_rules';
"""

MIGRATIONS: list[tuple[int, str]] = [
    (1, _V1),
    (2, _V2),
    (3, _V3),
    (4, _V4),
]


# (table, column, type). Nullable only, never removed or retyped once shipped.
ADDED_COLUMNS: list[tuple[str, str, str]] = [
    # Who made the video a recipe came from (yt-dlp uploader/channel), its
    # profile link, and the video's upload date (YYYY-MM-DD). NULL for web
    # pages, manual recipes and recipes imported before this existed.
    ("recipes", "creator_name", "TEXT"),
    ("recipes", "creator_url", "TEXT"),
    ("recipes", "upload_date", "TEXT"),
    # The file name a video was shared under, for recipes from an uploaded
    # video (source_kind 'upload'). Display only, at most 200 characters.
    ("recipes", "source_file_name", "TEXT"),
    # The creator's written recipe a video recipe was based on (the page
    # linked_recipe.py followed from the description): its http(s) URL and
    # its recipe name, plain text of at most 200 characters. NULL for every
    # other recipe and for recipes saved before this existed.
    ("recipes", "based_on_url", "TEXT"),
    ("recipes", "based_on_name", "TEXT"),
    # The second of the source video where a step starts (local Whisper
    # timings, see chef.timed_transcript). NULL when unknown: web pages,
    # manual and imported recipes, remote transcription, edited steps.
    ("recipe_steps", "start_s", "INTEGER"),
    # A smart collection's saved library filter (kitchen/smart.py), as JSON.
    # NULL for a manual collection, whose recipes are in collection_recipes.
    ("collections", "filter", "TEXT"),
    # What the model said about an ingredient line after weighing it with the
    # nutrition tools (ingredient_facts.py); all NULL for a line without
    # grounding or edited since. grams is the weight of the whole line,
    # grams_basis one of stated/converted/typical_piece/package/estimated/unknown/negligible,
    # food_en a generic English name, per_100g a JSON object of the eight
    # nutrients, nutrition_source table/open_food_facts/estimate/none, unit_code
    # the unit of fact_amount/fact_amount_max in the model's fixed vocabulary.
    ("recipe_ingredients", "grams", "REAL"),
    ("recipe_ingredients", "grams_basis", "TEXT"),
    ("recipe_ingredients", "food_en", "TEXT"),
    ("recipe_ingredients", "per_100g", "TEXT"),
    ("recipe_ingredients", "nutrition_source", "TEXT"),
    ("recipe_ingredients", "unit_code", "TEXT"),
    ("recipe_ingredients", "fact_amount", "REAL"),
    ("recipe_ingredients", "fact_amount_max", "REAL"),
    # Share (0..1) of the recipe's weighed grams that has nutrition, and how
    # many lines were costed from the table/Open Food Facts or estimated by
    # the model. NULL for nutrition saved before this existed or pinned by hand.
    ("recipe_nutrition", "coverage", "REAL"),
    ("recipe_nutrition", "looked_up", "INTEGER"),
    ("recipe_nutrition", "estimated", "INTEGER"),
    # A counter every write to a recipe moves on (recipes._touch, bump_revision), so a
    # swap's undo can tell nothing else changed since. NULL counts as 0.
    ("recipes", "revision", "INTEGER"),
    # The backfill job (kitchen/backfill.py) that last brought the recipe up to
    # date, so a second run skips it. NULL when it never ran.
    ("recipes", "backfill_version", "TEXT"),
]


# (table, column). Columns of retired features, dropped when present (SQLite 3.35+).
REMOVED_COLUMNS: list[tuple[str, str]] = [
    ("recipes", "kosher_auto"),
    ("recipes", "kosher_override"),
]


def _drop_removed_columns(conn: sqlite3.Connection) -> None:
    # One write transaction: another process waits rather than dropping the same
    # column, and a failed drop leaves every column in place for the next boot.
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        for table, column in REMOVED_COLUMNS:
            if column in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
                conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        conn.execute("COMMIT")
    except sqlite3.OperationalError as exc:
        conn.execute("ROLLBACK")
        raise RuntimeError(
            f"Could not drop the retired columns {REMOVED_COLUMNS}: {exc}. SQLite 3.35 or newer is needed,"
            " and an index, trigger or view that uses one of them must be dropped first."
        ) from exc


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    present: dict[str, set[str]] = {}
    for table, column, typedef in ADDED_COLUMNS:
        if table not in present:
            present[table] = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column in present[table]:
            continue
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {typedef}")
        except sqlite3.OperationalError as exc:
            # Another process added it between the check and the ALTER.
            if "duplicate column" not in str(exc).lower():
                raise
        present[table].add(column)
    conn.commit()


def current_version(conn: sqlite3.Connection) -> int:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS kitchen_schema_version ("
        " version INTEGER PRIMARY KEY,"
        " applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')))"
    )
    row = conn.execute("SELECT MAX(version) FROM kitchen_schema_version").fetchone()
    return int(row[0] or 0)


def is_migrated(conn: sqlite3.Connection) -> bool:
    """True when every migration and added column is there. Reads only, unlike ``current_version``."""
    try:
        version = conn.execute("SELECT MAX(version) FROM kitchen_schema_version").fetchone()[0]
        if int(version or 0) < MIGRATIONS[-1][0]:
            return False
        present: dict[str, set[str]] = {}
        for table, column, _ in ADDED_COLUMNS:
            if table not in present:
                present[table] = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            if column not in present[table]:
                return False
    except sqlite3.Error:
        return False
    return True


def migrate() -> int:
    """Apply pending migrations. Safe to call from several threads and boots."""
    global _initialized_for
    with _init_lock:
        path = db_file()
        if _initialized_for and path in _initialized_for:
            return len(MIGRATIONS)
        os.makedirs(images_dir(), exist_ok=True)
        with connect() as conn:
            version = current_version(conn)
            conn.commit()
            for target, script in MIGRATIONS:
                if target <= version:
                    continue
                logger.info("[Kitchen] applying schema migration %d", target)
                try:
                    conn.executescript(
                        "BEGIN;\n" + script
                        + f"\nINSERT INTO kitchen_schema_version(version) VALUES ({int(target)});"
                        + "\nCOMMIT;"
                    )
                except Exception:
                    if conn.in_transaction:
                        conn.rollback()
                    raise
                version = target
            _add_missing_columns(conn)
            _drop_removed_columns(conn)
        _initialized_for = (_initialized_for or set()) | {path}
        return version


def get_meta(key: str) -> str | None:
    with connect() as conn:
        row = conn.execute("SELECT value FROM kitchen_meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(key: str, value: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO kitchen_meta(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        conn.commit()
