"""
IELTS Practice Exam Telegram Bot  —  v3 (single-command, no questions stored)
================================================================================
Every action is ONE message.  No back-and-forth steps.

TEACHER:
  SET EXAM 001: 1-a, 2-black, 3-true, 4-c
      → creates exam 001 with that answer key (no time limit)

  SET EXAM 001: 1-a, 2-black, 3-true, 4-c | 30
      → same, but auto-closes after 30 minutes

  SET EXAM: 1-a, 2-black, 3-true
      → omit the ID and the bot picks the next one (001, 002, …)

  STOP EXAM 001
      → manually closes exam 001, sends results to teacher + every student

  MY EXAMS
      → lists all exams this teacher has created

STUDENT:
  SUBMIT 001: 1-a, 2-white, 3-true, 4-d
      → grades instantly against the key and replies with the result

  MY RESULTS
      → shows history of every exam this student has submitted

SETUP:
  1. pip install python-telegram-bot
  2. Replace BOT_TOKEN below with your token from @BotFather
  3. python3 bot.py

  All data lives in ielts_exams.db (auto-created next to this file).
  The bot survives restarts — timers are re-armed from the DB.
"""

import re
import logging
import asyncio
from datetime import datetime, timedelta

from telegram import Update
from telegram.ext import (
    Application,
    MessageHandler,
    filters,
    ContextTypes,
)

import database as db

# ─────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────
BOT_TOKEN = "7580330758:AAEfDhJWfhfEPiQ7ERtjWJx4GVpesvhIUSE"   # From @BotFather

# ─────────────────────────────────────────────
# LOGGING
# ─────────────────────────────────────────────
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════
# PARSING HELPERS
# ═══════════════════════════════════════════════

def parse_answer_list(text: str) -> dict | None:
    """
    '1-a, 2-black, 3-true'  →  {"1":"a", "2":"black", "3":"true"}
    Also works with newlines instead of commas.
    Returns None if anything doesn't match the expected pattern.
    """
    answers = {}
    for part in re.split(r"[,\n]", text.strip()):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"^(\d+)\s*[-–:]\s*(.+)$", part)
        if not m:
            return None
        answers[m.group(1)] = m.group(2).strip().lower()
    return answers if answers else None


# ═══════════════════════════════════════════════
# GRADING & FORMATTING
# ═══════════════════════════════════════════════

def _band(pct: float) -> str:
    if pct >= 90: return "9.0"
    if pct >= 80: return "7.5–8.0"
    if pct >= 70: return "6.5–7.0"
    if pct >= 60: return "5.5–6.0"
    if pct >= 50: return "5.0"
    return "Below 5.0"


def grade(answer_key: dict, student_answers: dict, total: int) -> tuple[int, list, list]:
    """
    Returns (score, mistakes, missing).
      mistakes  = [(q, correct, given), …]
      missing   = [q, …]   questions the student didn't answer
    """
    score, mistakes, missing = 0, [], []
    for q in range(1, total + 1):
        qs = str(q)
        correct = answer_key.get(qs, "").lower()
        given = student_answers.get(qs)
        if given is None:
            missing.append(qs)
        elif given.lower() == correct:
            score += 1
        else:
            mistakes.append((qs, correct, given.lower()))
    return score, mistakes, missing


def student_result_card(exam_id: str, answer_key: dict, student_answers: dict, total: int) -> str:
    """The card we send back to a student after grading."""
    score, mistakes, missing = grade(answer_key, student_answers, total)
    pct = round(score / total * 100, 1) if total else 0

    lines = [
        f"📊 *Results — Exam {exam_id}*",
        f"✅ Score: *{score}/{total}* ({pct}%)",
        f"🎯 IELTS Band: *{_band(pct)}*",
        "",
    ]
    if mistakes:
        lines.append("❌ *Mistakes:*")
        for q, correct, given in mistakes:
            lines.append(f"  Q{q}: you → `{given}` | correct → `{correct}`")
        lines.append("")
    if missing:
        lines.append(f"⚠️ *Not answered:* Q{', Q'.join(missing)}")

    return "\n".join(lines)


def teacher_report(exam_id: str, exam: dict) -> str:
    """Full ranked report sent to the teacher when an exam closes."""
    total = exam["total_questions"]
    key = exam["answer_key"]
    subs = exam["submissions"]   # {str(uid): {"__name__":…, "1":…}, …}

    lines = [
        f"📋 *Exam Report — {exam_id}*",
        f"📝 Questions: {total}",
        f"👥 Submissions: {len(subs)}",
        f"⏱️  Created: {exam['created_at'].strftime('%Y-%m-%d %H:%M')}",
        "=" * 38,
    ]

    if not subs:
        lines.append("\n⚠️ No submissions.")
        return "\n".join(lines)

    # rank everyone
    ranked = []
    for uid, ans in subs.items():
        name = ans.get("__name__", f"User {uid}")
        score, _, _ = grade(key, ans, total)
        ranked.append((name, score, uid, ans))
    ranked.sort(key=lambda x: x[1], reverse=True)

    # leaderboard
    lines.append("\n📊 *Leaderboard:*\n")
    medals = ["🥇", "🥈", "🥉"]
    for i, (name, score, _, _) in enumerate(ranked):
        pct = round(score / total * 100, 1) if total else 0
        tag = medals[i] if i < 3 else f"  {i+1}."
        lines.append(f"{tag} *{name}* — {score}/{total} ({pct}%)")

    # per-student breakdown
    lines.append("\n" + "=" * 38)
    lines.append("📝 *Detailed Answers:*\n")
    for name, score, _, ans in ranked:
        lines.append(f"👤 *{name}* ({score}/{total}):")
        for q in range(1, total + 1):
            qs = str(q)
            c = key.get(qs, "—")
            g = ans.get(qs, "—")
            icon = "✅" if g.lower() == c.lower() else "❌"
            lines.append(f"  {icon} Q{q}: {g}  (correct: {c})")
        lines.append("")

    return "\n".join(lines)


# ═══════════════════════════════════════════════
# CLOSE-EXAM SHARED LOGIC  (used by STOP and timer)
# ═══════════════════════════════════════════════
async def close_exam(exam_id: str, bot) -> None:
    """
    Deactivate the exam, send the teacher the report,
    and send every student their result card.
    """
    exam = db.get_exam(exam_id)
    if exam is None or not exam["active"]:
        return

    db.deactivate_exam(exam_id)
    exam["active"] = False

    # teacher
    try:
        await bot.send_message(
            chat_id=exam["teacher_id"],
            text=f"⏰ *Exam {exam_id} closed.*\n\n{teacher_report(exam_id, exam)}",
            parse_mode="Markdown",
        )
    except Exception as e:
        logger.error("teacher notify failed (%s): %s", exam_id, e)

    # every student who submitted
    for uid_str, ans in exam["submissions"].items():
        clean = {k: v for k, v in ans.items() if k != "__name__"}
        card = student_result_card(exam_id, exam["answer_key"], clean, exam["total_questions"])
        try:
            await bot.send_message(
                chat_id=int(uid_str),
                text=f"⏰ *Exam {exam_id} closed.*\n\n{card}",
                parse_mode="Markdown",
            )
        except Exception as e:
            logger.error("student %s notify failed (%s): %s", uid_str, exam_id, e)


# ═══════════════════════════════════════════════
# TIMER TASK
# ═══════════════════════════════════════════════
async def _timer_task(exam_id: str, deadline: datetime, bot) -> None:
    wait = max(0, (deadline - datetime.now()).total_seconds())
    await asyncio.sleep(wait)
    await close_exam(exam_id, bot)


# ═══════════════════════════════════════════════
# COMMAND ROUTING  (single MessageHandler)
# ═══════════════════════════════════════════════
async def route(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Every incoming message lands here.  We normalise it and dispatch
    to the right handler based on the first keyword(s).
    """
    user = update.effective_user
    text = (update.message.text or "").strip()
    upper = text.upper()

    # ── /start or just "start" ──
    if upper in ("/START", "START", ""):
        await _cmd_start(update, user)

    # ── SET EXAM … ──
    elif upper.startswith("SET EXAM"):
        await _cmd_set_exam(update, user, text)

    # ── STOP EXAM … ──
    elif upper.startswith("STOP EXAM") or upper.startswith("STOP"):
        await _cmd_stop_exam(update, user, text)

    # ── MY EXAMS ──
    elif upper in ("MY EXAMS", "/MY_EXAMS"):
        await _cmd_my_exams(update, user)

    # ── SUBMIT … ──
    elif upper.startswith("SUBMIT"):
        await _cmd_submit(update, user, text)

    # ── MY RESULTS ──
    elif upper in ("MY RESULTS", "/MY_RESULTS"):
        await _cmd_my_results(update, user)

    # ── nothing matched ──
    else:
        await update.message.reply_text(
            "❓ I didn't understand that. Send `/start` to see available commands.",
            parse_mode="Markdown",
        )


# ═══════════════════════════════════════════════
# /start  —  help card
# ═══════════════════════════════════════════════
async def _cmd_start(update: Update, user):
    await update.message.reply_text(
        f"👋 *Hi {user.first_name}!*\n\n"
        "─── 🎓 Teacher ───\n"
        "`SET EXAM 001: 1-a, 2-black, 3-c`\n"
        "  → create exam with answer key\n\n"
        "`SET EXAM 001: 1-a, 2-black | 30`\n"
        "  → same, auto-closes in 30 min\n\n"
        "`SET EXAM: 1-a, 2-black`\n"
        "  → ID is assigned automatically\n\n"
        "`STOP EXAM 001`\n"
        "  → close exam & send all results\n\n"
        "`MY EXAMS`\n"
        "  → list your exams\n\n"
        "─── 📚 Student ───\n"
        "`SUBMIT 001: 1-a, 2-white, 3-d`\n"
        "  → grade your answers instantly\n\n"
        "`MY RESULTS`\n"
        "  → your past submissions\n",
        parse_mode="Markdown",
    )


# ═══════════════════════════════════════════════
# SET EXAM  —  teacher creates an exam
# ═══════════════════════════════════════════════
# Patterns we accept:
#   SET EXAM 001: 1-a, 2-b, 3-c
#   SET EXAM 001: 1-a, 2-b, 3-c | 30
#   SET EXAM: 1-a, 2-b, 3-c
#   SET EXAM: 1-a, 2-b, 3-c | 30
_SET_EXAM_RE = re.compile(
    r"^SET\s+EXAM\s*"          # "SET EXAM"
    r"(?:(\d+)\s*)?"           # optional exam ID (group 1)
    r":\s*"                    # colon
    r"(.+?)\s*"                # answer list (group 2)  — non-greedy, trailing ws stripped
    r"(?:\|\s*(\d+))?\s*$",    # optional | minutes (group 3)
    re.IGNORECASE,
)

async def _cmd_set_exam(update: Update, user, text: str):
    m = _SET_EXAM_RE.match(text)
    if not m:
        await update.message.reply_text(
            "⚠️ *Couldn't parse.* Use:\n"
            "`SET EXAM 001: 1-a, 2-black, 3-c`\n"
            "Add `| 30` at the end for a 30-min timer.",
            parse_mode="Markdown",
        )
        return

    raw_id, answers_str, minutes_str = m.group(1), m.group(2), m.group(3)

    # ── resolve exam ID ──
    if raw_id:
        exam_id = raw_id.zfill(3)
        # make sure it doesn't already exist
        if db.get_exam(exam_id) is not None:
            await update.message.reply_text(
                f"❌ Exam `{exam_id}` already exists. Use a different ID or omit it to auto-assign.",
                parse_mode="Markdown",
            )
            return
    else:
        exam_id = db.get_next_exam_id()

    # ── parse answers ──
    answer_key = parse_answer_list(answers_str)
    if not answer_key:
        await update.message.reply_text(
            "⚠️ *Couldn't parse answers.* Use: `1-a, 2-black, 3-true`",
            parse_mode="Markdown",
        )
        return

    # ── resolve deadline ──
    deadline = None
    if minutes_str:
        deadline = datetime.now() + timedelta(minutes=int(minutes_str))

    # ── persist ──
    db.create_exam(
        exam_id=exam_id,
        teacher_id=user.id,
        teacher_name=user.first_name or "Teacher",
        answer_key=answer_key,
        deadline=deadline,
    )

    # ── confirm ──
    dl_line = (
        f"⏱️  Auto-closes at *{deadline.strftime('%H:%M')}*\n"
        if deadline
        else "⏱️  No timer — close manually with `STOP EXAM {exam_id}`\n"
    )
    await update.message.reply_text(
        f"🎉 *Exam {exam_id} created*\n"
        f"📝 Questions: {len(answer_key)}\n"
        f"{dl_line}\n"
        f"Students submit with: `SUBMIT {exam_id}: …`",
        parse_mode="Markdown",
    )

    # ── start timer if needed ──
    if deadline:
        asyncio.create_task(_timer_task(exam_id, deadline, context_bot(update)))


# ═══════════════════════════════════════════════
# STOP EXAM  —  teacher manually closes an exam
# ═══════════════════════════════════════════════
_STOP_RE = re.compile(r"^STOP\s+EXAM\s+(\d+)\s*$", re.IGNORECASE)

async def _cmd_stop_exam(update: Update, user, text: str):
    m = _STOP_RE.match(text)
    if not m:
        await update.message.reply_text(
            "⚠️ Use: `STOP EXAM 001`", parse_mode="Markdown"
        )
        return

    exam_id = m.group(1).zfill(3)
    exam = db.get_exam(exam_id)

    if exam is None:
        await update.message.reply_text(f"❌ Exam `{exam_id}` not found.", parse_mode="Markdown")
        return
    if exam["teacher_id"] != user.id:
        await update.message.reply_text("❌ You are not the teacher of this exam.", parse_mode="Markdown")
        return
    if not exam["active"]:
        await update.message.reply_text(f"⚠️ Exam `{exam_id}` is already closed.", parse_mode="Markdown")
        return

    await close_exam(exam_id, context_bot(update))
    await update.message.reply_text(
        f"✅ Exam `{exam_id}` closed. Results sent to {len(exam['submissions'])} student(s).",
        parse_mode="Markdown",
    )


# ═══════════════════════════════════════════════
# MY EXAMS  —  teacher lists their exams
# ═══════════════════════════════════════════════
async def _cmd_my_exams(update: Update, user):
    exams = db.get_teacher_exams(user.id)
    if not exams:
        await update.message.reply_text(
            "📋 No exams yet. Create one with `SET EXAM: 1-a, 2-b …`",
            parse_mode="Markdown",
        )
        return

    lines = ["📋 *Your Exams:*\n"]
    for e in exams:
        status = "🟢 Open" if e["active"] else "🔴 Closed"
        timer = ""
        if e["deadline"]:
            if e["active"]:
                rem = (e["deadline"] - datetime.now()).total_seconds()
                timer = f" | ⏱️ {int(rem // 60)}m left" if rem > 0 else " | ⏱️ expired"
            else:
                timer = f" | closed {e['deadline'].strftime('%H:%M')}"
        lines.append(
            f"  📌 *{e['exam_id']}* — {e['total_questions']} Qs | "
            f"{e['submission_count']} submitted | {status}{timer}"
        )
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


# ═══════════════════════════════════════════════
# SUBMIT  —  student submits & gets graded live
# ═══════════════════════════════════════════════
# SUBMIT 001: 1-a, 2-white, 3-true, 4-d
_SUBMIT_RE = re.compile(
    r"^SUBMIT\s+(\d+)\s*:\s*(.+)$",
    re.IGNORECASE | re.DOTALL,
)

async def _cmd_submit(update: Update, user, text: str):
    m = _SUBMIT_RE.match(text)
    if not m:
        await update.message.reply_text(
            "⚠️ Use: `SUBMIT 001: 1-a, 2-black, 3-true`",
            parse_mode="Markdown",
        )
        return

    exam_id = m.group(1).zfill(3)
    answers_str = m.group(2)

    # ── load exam ──
    exam = db.get_exam(exam_id)
    if exam is None:
        await update.message.reply_text(f"❌ Exam `{exam_id}` not found.", parse_mode="Markdown")
        return
    if not exam["active"]:
        await update.message.reply_text(
            f"❌ Exam `{exam_id}` is closed. Submissions are no longer accepted.",
            parse_mode="Markdown",
        )
        return
    if user.id == exam["teacher_id"]:
        await update.message.reply_text("⚠️ You are the teacher — you can't submit.", parse_mode="Markdown")
        return
    if db.has_submission(exam_id, user.id):
        await update.message.reply_text(
            f"⚠️ You already submitted for Exam `{exam_id}`. Only one submission allowed.",
            parse_mode="Markdown",
        )
        return

    # ── parse student answers ──
    student_answers = parse_answer_list(answers_str)
    if not student_answers:
        await update.message.reply_text(
            "⚠️ *Couldn't parse answers.* Use: `1-a, 2-black, 3-true`",
            parse_mode="Markdown",
        )
        return

    total = exam["total_questions"]
    if len(student_answers) != total:
        await update.message.reply_text(
            f"⚠️ Exam `{exam_id}` has *{total} questions*, but you sent *{len(student_answers)} answers*.\n"
            f"Please include all {total}.",
            parse_mode="Markdown",
        )
        return

    # ── persist ──
    name = user.first_name or f"User_{user.id}"
    saved = db.save_submission(exam_id, user.id, name, student_answers)
    if not saved:
        await update.message.reply_text(
            f"⚠️ You already submitted for Exam `{exam_id}`.",
            parse_mode="Markdown",
        )
        return

    # ── grade & reply immediately ──
    card = student_result_card(exam_id, exam["answer_key"], student_answers, total)
    await update.message.reply_text(card, parse_mode="Markdown")


# ═══════════════════════════════════════════════
# MY RESULTS  —  student views history
# ═══════════════════════════════════════════════
async def _cmd_my_results(update: Update, user):
    history = db.get_student_history(user.id)
    if not history:
        await update.message.reply_text(
            "📋 No submissions yet. Try `SUBMIT 001: 1-a, 2-b …`",
            parse_mode="Markdown",
        )
        return

    lines = ["📚 *Your History:*\n"]
    all_pcts = []
    for entry in history:
        total = entry["total_questions"]
        score, _, _ = grade(entry["answer_key"], entry["answers"], total)
        pct = round(score / total * 100, 1) if total else 0
        all_pcts.append(pct)
        icon = "🟢" if entry["active"] else "🔴"
        lines.append(
            f"{icon} *Exam {entry['exam_id']}* — {score}/{total} ({pct}%) "
            f"| Band {_band(pct)} | {entry['submitted_at'][:16]}"
        )

    avg = round(sum(all_pcts) / len(all_pcts), 1)
    lines.append(f"\n📈 *{len(history)} exams | Avg {avg}% | Best {max(all_pcts)}%*")
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


# ═══════════════════════════════════════════════
# TINY HELPER — extract the bot object from an update
# ═══════════════════════════════════════════════
def context_bot(update: Update):
    """Return the bot instance so timer / close_exam can send messages."""
    return update.get_bot()


# ═══════════════════════════════════════════════
# STARTUP  —  re-arm timers that were active before restart
# ═══════════════════════════════════════════════
async def rearm_timers(application: Application):
    for exam in db.get_active_exams_with_deadline():
        deadline = exam["deadline"]
        eid = exam["exam_id"]
        if deadline <= datetime.now():
            db.deactivate_exam(eid)
            logger.info("Exam %s deadline passed during downtime — closed.", eid)
        else:
            logger.info("Re-arming timer for exam %s (deadline %s)", eid, deadline.isoformat())
            asyncio.create_task(_timer_task(eid, deadline, application.bot))


# ═══════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════
def main():
    # keep the container awake on free-tier hosts (see keepalive.py)
    from keepalive import start_keepalive
    start_keepalive()

    db.init_db()
    logger.info("📂 Database: %s", db.DB_PATH)

    application = Application.builder().token(BOT_TOKEN).build()

    # single handler catches everything
    application.add_handler(MessageHandler(filters.TEXT, route))

    # re-arm timers after startup
    application.post_init = rearm_timers

    logger.info("🤖 Bot is running…")
    application.run_polling()


if __name__ == "__main__":
    main()
