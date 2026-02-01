"""
database.py — SQLite persistence layer for the IELTS Exam Bot (v3).

Tables
------
exams       – one row per exam.  Stores only the answer KEY (no questions).
submissions – one row per student per exam.  UNIQUE(exam_id, student_id).
"""

import sqlite3
import json
import os
from datetime import datetime
from typing import Optional

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ielts_exams.db")


# ════════════════════════════════════════════
# CONNECTION
# ════════════════════════════════════════════
def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON;")
    return c


# ════════════════════════════════════════════
# SCHEMA
# ════════════════════════════════════════════
def init_db() -> None:
    """Create tables if they don't exist. Safe to call every startup."""
    conn = _conn()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS exams (
            exam_id         TEXT    PRIMARY KEY,
            teacher_id      INTEGER NOT NULL,
            teacher_name    TEXT    NOT NULL,
            answer_key      TEXT    NOT NULL,   -- JSON {"1":"a","2":"black",…}
            total_questions INTEGER NOT NULL,
            active          INTEGER NOT NULL DEFAULT 1,
            created_at      TEXT    NOT NULL,   -- ISO-8601
            deadline        TEXT                -- ISO-8601 or NULL
        );

        CREATE TABLE IF NOT EXISTS submissions (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            exam_id         TEXT    NOT NULL,
            student_id      INTEGER NOT NULL,
            student_name    TEXT    NOT NULL,
            answers         TEXT    NOT NULL,   -- JSON {"1":"a",…}
            submitted_at    TEXT    NOT NULL,
            FOREIGN KEY (exam_id) REFERENCES exams(exam_id),
            UNIQUE(exam_id, student_id)
        );
    """)
    conn.commit()
    conn.close()


# ════════════════════════════════════════════
# EXAM — WRITE
# ════════════════════════════════════════════
def create_exam(
    exam_id: str,
    teacher_id: int,
    teacher_name: str,
    answer_key: dict,
    deadline: Optional[datetime],
) -> None:
    conn = _conn()
    conn.execute(
        """INSERT INTO exams
           (exam_id, teacher_id, teacher_name, answer_key, total_questions,
            active, created_at, deadline)
           VALUES (?, ?, ?, ?, ?, 1, ?, ?)""",
        (
            exam_id,
            teacher_id,
            teacher_name,
            json.dumps(answer_key),
            len(answer_key),
            datetime.now().isoformat(),
            deadline.isoformat() if deadline else None,
        ),
    )
    conn.commit()
    conn.close()


def deactivate_exam(exam_id: str) -> None:
    conn = _conn()
    conn.execute("UPDATE exams SET active = 0 WHERE exam_id = ?", (exam_id,))
    conn.commit()
    conn.close()


# ════════════════════════════════════════════
# EXAM — READ
# ════════════════════════════════════════════
def get_exam(exam_id: str) -> Optional[dict]:
    """Full exam dict with a 'submissions' key attached, or None."""
    conn = _conn()
    row = conn.execute("SELECT * FROM exams WHERE exam_id = ?", (exam_id,)).fetchone()
    if row is None:
        conn.close()
        return None
    exam = _to_exam(row)
    exam["submissions"] = _load_submissions(exam_id, conn)
    conn.close()
    return exam


def get_next_exam_id() -> str:
    conn = _conn()
    row = conn.execute("SELECT MAX(CAST(exam_id AS INTEGER)) AS m FROM exams").fetchone()
    conn.close()
    return str((row["m"] or 0) + 1).zfill(3)


def get_teacher_exams(teacher_id: int) -> list[dict]:
    """All exams by this teacher, newest first. Includes submission_count."""
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM exams WHERE teacher_id = ? ORDER BY created_at DESC",
        (teacher_id,),
    ).fetchall()
    out = []
    for row in rows:
        exam = _to_exam(row)
        exam["submission_count"] = conn.execute(
            "SELECT COUNT(*) AS c FROM submissions WHERE exam_id = ?", (exam["exam_id"],)
        ).fetchone()["c"]
        out.append(exam)
    conn.close()
    return out


def get_active_exams_with_deadline() -> list[dict]:
    """Used on restart to re-arm timers."""
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM exams WHERE active = 1 AND deadline IS NOT NULL"
    ).fetchall()
    result = [_to_exam(row) for row in rows]
    conn.close()
    return result


# ════════════════════════════════════════════
# SUBMISSION — WRITE
# ════════════════════════════════════════════
def save_submission(exam_id: str, student_id: int, student_name: str, answers: dict) -> bool:
    """True on success, False if already submitted."""
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO submissions
               (exam_id, student_id, student_name, answers, submitted_at)
               VALUES (?, ?, ?, ?, ?)""",
            (exam_id, student_id, student_name, json.dumps(answers), datetime.now().isoformat()),
        )
        conn.commit()
        conn.close()
        return True
    except sqlite3.IntegrityError:
        conn.close()
        return False


# ════════════════════════════════════════════
# SUBMISSION — READ
# ════════════════════════════════════════════
def has_submission(exam_id: str, student_id: int) -> bool:
    conn = _conn()
    row = conn.execute(
        "SELECT 1 FROM submissions WHERE exam_id = ? AND student_id = ?",
        (exam_id, student_id),
    ).fetchone()
    conn.close()
    return row is not None


def get_student_history(student_id: int) -> list[dict]:
    """Every submission this student has ever made, newest first."""
    conn = _conn()
    rows = conn.execute(
        """SELECT
               s.exam_id, s.answers, s.submitted_at,
               e.teacher_name, e.total_questions, e.answer_key, e.active
           FROM submissions s
           JOIN exams e ON s.exam_id = e.exam_id
           WHERE s.student_id = ?
           ORDER BY s.submitted_at DESC""",
        (student_id,),
    ).fetchall()
    conn.close()
    return [
        {
            "exam_id": r["exam_id"],
            "answers": json.loads(r["answers"]),
            "answer_key": json.loads(r["answer_key"]),
            "total_questions": r["total_questions"],
            "teacher_name": r["teacher_name"],
            "submitted_at": r["submitted_at"],
            "active": bool(r["active"]),
        }
        for r in rows
    ]


# ════════════════════════════════════════════
# PRIVATE HELPERS
# ════════════════════════════════════════════
def _to_exam(row: sqlite3.Row) -> dict:
    return {
        "exam_id": row["exam_id"],
        "teacher_id": row["teacher_id"],
        "teacher_name": row["teacher_name"],
        "answer_key": json.loads(row["answer_key"]),
        "total_questions": row["total_questions"],
        "active": bool(row["active"]),
        "created_at": datetime.fromisoformat(row["created_at"]),
        "deadline": datetime.fromisoformat(row["deadline"]) if row["deadline"] else None,
    }


def _load_submissions(exam_id: str, conn: sqlite3.Connection) -> dict:
    """
    Returns {str(student_id): {"__name__": name, "1": "a", …}, …}
    """
    rows = conn.execute(
        "SELECT student_id, student_name, answers FROM submissions WHERE exam_id = ?",
        (exam_id,),
    ).fetchall()
    out = {}
    for r in rows:
        a = json.loads(r["answers"])
        a["__name__"] = r["student_name"]
        out[str(r["student_id"])] = a
    return out
