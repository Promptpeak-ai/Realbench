"""Persistent run journal and independently provisioned synthetic warehouse."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3

import psycopg
from psycopg import sql

from .corpus import ROWS, SCHEMA, TABLES, WAREHOUSE_VERSION

ROOT = Path(os.getenv("REALBENCH_STORAGE", "/data"))
SECRET_NAMES = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "LOCAL_API_KEY", "BC_MCP_TOKEN", "AO_MCP_TOKEN")

def secret_values(updates=None):
    path = ROOT / "secrets.sqlite3"
    flags = os.O_CREAT | os.O_RDWR
    fd = os.open(path, flags, 0o600)
    os.close(fd)
    with sqlite3.connect(path, timeout=15) as db:
        db.execute("CREATE TABLE IF NOT EXISTS secrets (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
        for name, value in (updates or {}).items():
            if name not in SECRET_NAMES:
                raise ValueError("Unknown credential field")
            if value is None:
                db.execute("DELETE FROM secrets WHERE name=?", (name,))
            elif isinstance(value, str) and 1 <= len(value) <= 8192:
                db.execute("INSERT INTO secrets VALUES (?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",
                           (name, value))
            else:
                raise ValueError("Invalid credential")
        return {**dict(db.execute("SELECT name,value FROM secrets")),
                **{name: os.environ[name] for name in SECRET_NAMES if os.getenv(name)}}

@contextmanager
def journal():
    ROOT.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(ROOT / "runs.sqlite3", timeout=15) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        yield db

def close_evaluated_run(db, run_id):
    db.execute("""
        UPDATE runs SET state='completed', finished=CURRENT_TIMESTAMP
        WHERE id=? AND state='evaluating' AND NOT EXISTS (
          SELECT 1 FROM observations WHERE run_id=runs.id
        )
    """, (run_id,))

def initialize_journal():
    with journal() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS runs (
              id TEXT PRIMARY KEY, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
              finished TEXT, state TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
              plan TEXT NOT NULL, total INTEGER NOT NULL, settings TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS case_expectations (
              signature TEXT PRIMARY KEY, payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS results (
              run_id TEXT NOT NULL REFERENCES runs(id), case_id TEXT NOT NULL, attempt INTEGER NOT NULL,
              payload TEXT NOT NULL, PRIMARY KEY (run_id, case_id, attempt)
            );
            CREATE TABLE IF NOT EXISTS attempt_activity (
              run_id TEXT NOT NULL REFERENCES runs(id), case_id TEXT NOT NULL, attempt INTEGER NOT NULL,
              payload TEXT NOT NULL, PRIMARY KEY (run_id, case_id, attempt)
            );
            CREATE TABLE IF NOT EXISTS wiki_revisions (
              run_id TEXT NOT NULL REFERENCES runs(id), case_id TEXT NOT NULL, attempt INTEGER NOT NULL,
              revision INTEGER NOT NULL, markdown TEXT NOT NULL,
              PRIMARY KEY (run_id, case_id, attempt, revision)
            );
            CREATE TABLE IF NOT EXISTS observations (
              run_id TEXT NOT NULL REFERENCES runs(id), case_id TEXT NOT NULL, attempt INTEGER NOT NULL,
              state TEXT NOT NULL DEFAULT 'queued', payload TEXT NOT NULL,
              PRIMARY KEY (run_id, case_id, attempt)
            );
            CREATE INDEX IF NOT EXISTS observations_ready ON observations(state);
            CREATE TABLE IF NOT EXISTS ontology_builds (
              run_id TEXT PRIMARY KEY REFERENCES runs(id), payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)

def initialize():
    initialize_journal()
    with psycopg.connect(os.environ["POSTGRES_URL"]) as connection:
        connection.execute("SELECT pg_advisory_xact_lock(6041042)")
        connection.execute("CREATE TABLE IF NOT EXISTS bench_version(version text PRIMARY KEY)")
        seeded = connection.execute("SELECT version FROM bench_version").fetchone()
        if seeded:
            if seeded[0] != WAREHOUSE_VERSION:
                raise RuntimeError("The warehouse volume holds a different dataset version")
            return
        connection.execute(SCHEMA)
        if not connection.execute("SELECT 1 FROM pg_roles WHERE rolname='bench_reader'").fetchone():
            connection.execute("CREATE ROLE bench_reader LOGIN PASSWORD 'bench_reader'")
        connection.execute("GRANT USAGE ON SCHEMA public TO bench_reader")
        for table, columns in TABLES.items():
            statement = sql.SQL("INSERT INTO {} VALUES ({})").format(
                sql.Identifier(table), sql.SQL(",").join(sql.Placeholder() for _ in columns))
            with connection.cursor() as cursor:
                cursor.executemany(statement, ROWS[table])
            connection.execute(sql.SQL("GRANT SELECT ON {} TO bench_reader").format(sql.Identifier(table)))
        connection.execute("INSERT INTO bench_version VALUES (%s)", (WAREHOUSE_VERSION,))

def query_warehouse(statement):
    with psycopg.connect(os.environ["POSTGRES_READ_URL"]) as connection:
        connection.read_only = True
        connection.execute("SET LOCAL statement_timeout = '2s'")
        with connection.cursor() as cursor:
            cursor.execute(statement, prepare=True)
            if cursor.description is None:
                raise ValueError("A SELECT result is required")
            rows = cursor.fetchmany(101)
            if len(rows) > 100:
                raise ValueError("Return at most 100 rows")
            return {"columns": [column.name for column in cursor.description], "rows": rows}

def table_preview(name, offset):
    if name not in TABLES:
        raise KeyError(name)
    with psycopg.connect(os.environ["POSTGRES_READ_URL"]) as connection:
        statement = sql.SQL("SELECT * FROM {} ORDER BY id LIMIT 30 OFFSET %s").format(sql.Identifier(name))
        with connection.cursor() as cursor:
            cursor.execute(statement, (offset,))
            return {"columns": list(TABLES[name]), "rows": cursor.fetchall(), "total": len(ROWS[name]), "offset": offset}

def read_settings(db):
    value = db.execute("SELECT value FROM settings WHERE key='integrations'").fetchone()
    defaults = {"bc_enabled": bool(os.getenv("BC_MCP_URL")), "bc_url": os.getenv("BC_MCP_URL", ""),
                "bc_tools": os.getenv("BC_MCP_TOOLS", ""), "ao_enabled": bool(os.getenv("REALBENCH_COMPILER_URL")),
                "ao_url": os.getenv("AO_MCP_URL", ""),
                "ao_tools": os.getenv("AO_MCP_TOOLS", "search_terms,describe_table,get_term_columns"),
                "default_judge_provider": "", "default_judge_model": ""}
    saved = json.loads(value[0]) if value else {}
    return {key: saved.get(key, default) for key, default in defaults.items()}
