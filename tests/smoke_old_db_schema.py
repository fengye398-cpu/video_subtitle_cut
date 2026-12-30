# -*- coding: utf-8 -*-
"""Opening a pre-bilingual app.db copy must migrate old subtitle segments."""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_old_db_schema_"))
os.environ["USERPROFILE"] = str(TMP)
os.environ["HOME"] = str(TMP)

from database.manager import DatabaseManager  # noqa: E402


def main():
    db_path = TMP / "legacy_app.db"
    con = sqlite3.connect(db_path)
    con.executescript("""
        CREATE TABLE projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            video_path TEXT NOT NULL,
            subtitle_path TEXT NOT NULL,
            cache_dir TEXT NOT NULL,
            created_at TIMESTAMP,
            updated_at TIMESTAMP
        );
        CREATE TABLE subtitle_segments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL,
            index_num INTEGER NOT NULL,
            start_time REAL NOT NULL,
            end_time REAL NOT NULL,
            text TEXT NOT NULL,
            video_file TEXT,
            audio_file TEXT,
            subtitle_file TEXT,
            created_at TIMESTAMP
        );
        INSERT INTO projects (name, video_path, subtitle_path, cache_dir, created_at, updated_at)
        VALUES ('legacy', 'C:/missing/video.mp4', 'C:/missing/sub.srt', 'C:/missing/cache',
                CURRENT_TIMESTAMP, CURRENT_TIMESTAMP);
        INSERT INTO subtitle_segments
            (project_id, index_num, start_time, end_time, text, created_at)
        VALUES (1, 1, 0.5, 2.5, '旧字幕', CURRENT_TIMESTAMP);
    """)
    con.commit()
    con.close()

    manager = DatabaseManager(str(db_path))
    columns = set()
    with sqlite3.connect(db_path) as check:
        columns = {row[1] for row in check.execute(
            "PRAGMA table_info(subtitle_segments)")}
    assert "text_primary" in columns and "text_secondary" in columns, columns
    project = manager.get_project(1)
    assert project is not None and project.name == "legacy"
    segments = manager.get_all_segments_by_project(1)
    assert len(segments) == 1
    assert segments[0].text_primary == "旧字幕"
    assert segments[0].text_secondary is None

    print("SUBTITLELEARN_OLD_DB_SCHEMA", {
        "migrated_columns": ["text_primary", "text_secondary"],
        "project_readable": True,
        "legacy_text_preserved": True,
    }, flush=True)


if __name__ == "__main__":
    main()
