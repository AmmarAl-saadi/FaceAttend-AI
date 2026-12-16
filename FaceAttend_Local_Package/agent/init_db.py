"""
init_db.py — Initialize the SQLite database for local development.

Creates all tables (employees, attendance_logs, users) in the SQLite file
configured in .env, and enables WAL mode for concurrent access by both
the Python recognition service and the Laravel dashboard.

Run once before starting anything else:
    python init_db.py

Safe to re-run — uses CREATE TABLE IF NOT EXISTS.
"""

import sys
from pathlib import Path
from datetime import datetime

# Ensure we can import from this directory
sys.path.insert(0, str(Path(__file__).parent))

import config
from sqlalchemy import create_engine, text
from loguru import logger

# Minimal console logging for this script
logger.remove()
logger.add(sys.stdout, level="INFO",
           format="<level>{level:<8}</level> | {message}", colorize=True)


def init_database() -> None:
    if config.DB_DRIVER != "sqlite":
        logger.warning(
            "DB_DRIVER is not 'sqlite' — this script is only for SQLite local dev.\n"
            "For MySQL, run the Laravel migrations: php artisan migrate"
        )
        sys.exit(1)

    db_path = Path(config.DB_PATH)
    logger.info(f"Initialising SQLite database at: {db_path}")

    engine = create_engine(
        config.DATABASE_URL,
        connect_args={"check_same_thread": False},
    )

    with engine.begin() as conn:
        # WAL mode: allows one writer + multiple readers concurrently
        conn.execute(text("PRAGMA journal_mode=WAL"))
        conn.execute(text("PRAGMA synchronous=NORMAL"))
        conn.execute(text("PRAGMA foreign_keys=ON"))

        # ── employees ──────────────────────────────────────────
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS employees (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name      TEXT    NOT NULL,
                department     TEXT,
                face_embedding TEXT    NOT NULL DEFAULT '[]',
                photo_path     TEXT,
                is_active      INTEGER NOT NULL DEFAULT 1,
                created_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')),
                updated_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now'))
            )
        """))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_emp_active ON employees(is_active)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_emp_name   ON employees(full_name)"))

        # ── attendance_logs ────────────────────────────────────
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS attendance_logs (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                employee_id      INTEGER NOT NULL,
                event_type       TEXT    NOT NULL CHECK(event_type IN ('check_in','check_out')),
                timestamp        TEXT    NOT NULL,
                camera_id        TEXT    NOT NULL DEFAULT 'cam_01',
                confidence_score REAL    NOT NULL,
                created_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')),
                FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
            )
        """))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_logs_emp_ts ON attendance_logs(employee_id, timestamp)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_logs_ts     ON attendance_logs(timestamp)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_logs_evt    ON attendance_logs(event_type)"))

        # ── Seed: default admin user ───────────────────────────
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(text("""
            INSERT OR IGNORE INTO users (name, email, password, created_at, updated_at)
            VALUES (
                'System Admin',
                'admin@company.com',
                '$2y$12$92IXUNpkjO0rOQ5byMi.Ye4oKoEa3Ro9llC/.og/at2.uheWG/igi',
                :now,
                :now
            )
        """), {"now": now})

    logger.info("✓ All tables initialized successfully.")
    logger.info(f"✓ Default admin user: admin@company.com / admin123")
    logger.info(f"✓ Database location : {db_path.resolve()}")
