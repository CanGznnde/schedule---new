import html
import os
import re
import sys
import sqlite3
import uuid
import datetime
from pathlib import Path

def get_db_path():
    """Return the database file: $PLANNER_DB if set, else planner.db next to the app."""
    override = os.environ.get("PLANNER_DB")
    if override:
        return str(Path(override).expanduser().resolve())

    if getattr(sys, 'frozen', False):
        base_dir = Path(sys.executable).resolve().parent
    else:
        base_dir = Path(__file__).resolve().parent
    return str(base_dir / "planner.db")

DB_NAME = get_db_path()

# SQL condition for tasks (alias t) in projects (alias p) that are not archived.
_ACTIVE = "ifnull(t.archived, 0) = 0 AND ifnull(p.archived, 0) = 0"

def init_db():
    with sqlite3.connect(DB_NAME) as conn:
        c = conn.cursor()
        # Projects Table
        c.execute(
            '''CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY,
                name TEXT UNIQUE,
                start_date TEXT,
                end_date TEXT,
                sort_order INTEGER
            )'''
        )
        # Tasks Table
        c.execute(
            '''CREATE TABLE IF NOT EXISTS tasks 
                     (id INTEGER PRIMARY KEY, project_id INTEGER, title TEXT, 
                      start_date TEXT, deadline TEXT, start_time TEXT, end_time TEXT, completed INTEGER DEFAULT 0, work_package TEXT DEFAULT '')'''
        )
        # Subtasks Table
        c.execute('''CREATE TABLE IF NOT EXISTS subtasks 
                     (id INTEGER PRIMARY KEY, task_id INTEGER, title TEXT, completed INTEGER DEFAULT 0)''')
        # Daily Logs Table
        c.execute('''CREATE TABLE IF NOT EXISTS daily_logs 
                     (date TEXT PRIMARY KEY, content TEXT)''')

        # Timesheet: minutes actually worked per project per day
        c.execute('''CREATE TABLE IF NOT EXISTS time_entries
                     (date TEXT, project_id INTEGER, minutes REAL, PRIMARY KEY (date, project_id))''')

        # Lightweight migrations for existing databases.
        project_columns = [row[1] for row in c.execute("PRAGMA table_info(projects)").fetchall()]
        if "start_date" not in project_columns:
            c.execute("ALTER TABLE projects ADD COLUMN start_date TEXT")
        if "end_date" not in project_columns:
            c.execute("ALTER TABLE projects ADD COLUMN end_date TEXT")
        if "sort_order" not in project_columns:
            c.execute("ALTER TABLE projects ADD COLUMN sort_order INTEGER")

        project_rows = c.execute("SELECT id, sort_order FROM projects ORDER BY id").fetchall()
        for idx, (project_id, sort_order) in enumerate(project_rows):
            if sort_order is None:
                c.execute("UPDATE projects SET sort_order = ? WHERE id = ?", (idx, project_id))

        task_columns = [row[1] for row in c.execute("PRAGMA table_info(tasks)").fetchall()]
        if "start_date" not in task_columns:
            c.execute("ALTER TABLE tasks ADD COLUMN start_date TEXT")
            c.execute("UPDATE tasks SET start_date = deadline WHERE start_date IS NULL")
        if "start_time" not in task_columns:
            c.execute("ALTER TABLE tasks ADD COLUMN start_time TEXT")
        if "end_time" not in task_columns:
            c.execute("ALTER TABLE tasks ADD COLUMN end_time TEXT")
        if "work_package" not in task_columns:
            c.execute("ALTER TABLE tasks ADD COLUMN work_package TEXT DEFAULT ''")
        if "priority" not in task_columns:
            c.execute("ALTER TABLE tasks ADD COLUMN priority INTEGER DEFAULT 0")
        if "notes" not in task_columns:
            c.execute("ALTER TABLE tasks ADD COLUMN notes TEXT DEFAULT ''")
        if "archived" not in task_columns:
            c.execute("ALTER TABLE tasks ADD COLUMN archived INTEGER DEFAULT 0")
        if "archived" not in project_columns:
            c.execute("ALTER TABLE projects ADD COLUMN archived INTEGER DEFAULT 0")
        for column, kind in (("budget_pm", "REAL"), ("duration_months", "REAL"), ("staff_count", "INTEGER"),
                             ("hours_per_day", "REAL"), ("workdays_per_month", "REAL")):
            if column not in project_columns:
                c.execute(f"ALTER TABLE projects ADD COLUMN {column} {kind}")
        if "effort_days" not in task_columns:
            c.execute("ALTER TABLE tasks ADD COLUMN effort_days REAL")
        
        # Insert a default project if empty
        c.execute("SELECT COUNT(*) FROM projects")
        if c.fetchone()[0] == 0:
            c.execute("INSERT INTO projects (name) VALUES ('General')")
        conn.commit()

def get_projects():
    with sqlite3.connect(DB_NAME) as conn:
        return conn.execute(
            "SELECT id, name, start_date, end_date FROM projects WHERE ifnull(archived, 0) = 0 ORDER BY sort_order ASC, id ASC"
        ).fetchall()

def get_project(project_id):
    with sqlite3.connect(DB_NAME) as conn:
        return conn.execute(
            "SELECT id, name, start_date, end_date FROM projects WHERE id = ?",
            (project_id,)
        ).fetchone()

def add_project(name, start_date=None, end_date=None):
    with sqlite3.connect(DB_NAME) as conn:
        max_order_row = conn.execute("SELECT COALESCE(MAX(sort_order), -1) FROM projects").fetchone()
        next_order = max_order_row[0] + 1
        conn.execute(
            "INSERT INTO projects (name, start_date, end_date, sort_order) VALUES (?, ?, ?, ?)",
            (name, start_date, end_date, next_order),
        )

def update_project_dates(project_id, start_date=None, end_date=None):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "UPDATE projects SET start_date = ?, end_date = ? WHERE id = ?",
            (start_date, end_date, project_id),
        )

def update_project_order(project_ids):
    with sqlite3.connect(DB_NAME) as conn:
        for index, project_id in enumerate(project_ids):
            conn.execute("UPDATE projects SET sort_order = ? WHERE id = ?", (index, project_id))

def delete_project(project_id):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("DELETE FROM tasks WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM time_entries WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))

        remaining = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        if remaining == 0:
            conn.execute("INSERT INTO projects (name) VALUES ('General')")

def rename_project(project_id, new_name):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("UPDATE projects SET name=? WHERE id=?", (new_name, project_id))

def get_task(task_id):
    with sqlite3.connect(DB_NAME) as conn:
        return conn.execute(
            """
            SELECT id, project_id, title, start_date, deadline, start_time, end_time, completed, work_package,
                   ifnull(priority, 0), ifnull(notes, ''), effort_days
            FROM tasks
            WHERE id=?
            """,
            (task_id,),
        ).fetchone()

def update_task_details(task_id, title, start_date, deadline, start_time, end_time, work_package, priority=0, notes="",
                        effort_days=None):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            """
            UPDATE tasks
            SET title=?, start_date=?, deadline=?, start_time=?, end_time=?, work_package=?, priority=?, notes=?,
                effort_days=?
            WHERE id=?
            """,
            (title, start_date, deadline, start_time, end_time, work_package, priority, notes,
             _clean_effort(effort_days), task_id)
        )

def get_tasks(project_id):
    with sqlite3.connect(DB_NAME) as conn:
        return conn.execute(
            """
            SELECT id, title, start_date, deadline, start_time, end_time, completed, work_package
            FROM tasks
            WHERE project_id=? AND ifnull(archived, 0) = 0
            ORDER BY completed ASC, deadline ASC, id DESC
            """,
            (project_id,),
        ).fetchall()

def add_task(project_id, title, start_date, deadline, start_time=None, end_time=None, completed=0, work_package="", priority=0, notes="",
             effort_days=None):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT INTO tasks (project_id, title, start_date, deadline, start_time, end_time, completed, work_package, priority, notes, effort_days) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (project_id, title, start_date, deadline, start_time, end_time, completed, work_package, priority, notes,
             _clean_effort(effort_days)),
        )

def get_task_extras(project_id):
    """Return {task_id: (priority, notes, effort_days)} for a project's tasks (effort_days is None when not set)."""
    with sqlite3.connect(DB_NAME) as conn:
        rows = conn.execute(
            "SELECT id, ifnull(priority, 0), ifnull(notes, ''), effort_days FROM tasks WHERE project_id=?",
            (project_id,),
        ).fetchall()
    return {row[0]: (row[1], row[2], row[3]) for row in rows}

def update_task_dates(task_id, start_date, deadline):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "UPDATE tasks SET start_date=?, deadline=? WHERE id=?",
            (start_date, deadline, task_id),
        )

def toggle_task_completion(task_id, completed):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("UPDATE tasks SET completed=? WHERE id=?", (completed, task_id))

def delete_task(task_id):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
        conn.execute("DELETE FROM subtasks WHERE task_id=?", (task_id,))

def get_subtasks(task_id):
    with sqlite3.connect(DB_NAME) as conn:
        return conn.execute("SELECT id, title, completed FROM subtasks WHERE task_id=? ORDER BY completed ASC, id ASC", (task_id,)).fetchall()

def add_subtask(task_id, title):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("INSERT INTO subtasks (task_id, title) VALUES (?, ?)", (task_id, title))

def toggle_subtask(subtask_id, completed):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("UPDATE subtasks SET completed=? WHERE id=?", (completed, subtask_id))

def delete_subtask(subtask_id):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("DELETE FROM subtasks WHERE id=?", (subtask_id,))

def get_subtask_counts(project_id):
    with sqlite3.connect(DB_NAME) as conn:
        rows = conn.execute("""
            SELECT t.id, COUNT(s.id) 
            FROM tasks t 
            LEFT JOIN subtasks s ON s.task_id = t.id 
            WHERE t.project_id = ? 
            GROUP BY t.id
        """, (project_id,)).fetchall()
        return {r[0]: r[1] for r in rows}

def get_log(date_str):
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute("SELECT content FROM daily_logs WHERE date=?", (date_str,)).fetchone()
        return row[0] if row else ""

def save_log(date_str, content):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("INSERT OR REPLACE INTO daily_logs (date, content) VALUES (?, ?)", (date_str, content))
        
def get_upcoming_deadlines():
    today = datetime.date.today().isoformat()
    with sqlite3.connect(DB_NAME) as conn:
        return conn.execute(
            f"""
            SELECT t.title, t.deadline
            FROM tasks t
            JOIN projects p ON p.id = t.project_id
            WHERE t.deadline >= ? AND t.completed = 0 AND {_ACTIVE}
            ORDER BY t.deadline ASC
            """,
            (today,),
        ).fetchall()

def get_all_tasks():
    with sqlite3.connect(DB_NAME) as conn:
        return conn.execute(
            """
            SELECT t.title, t.start_date, t.deadline, p.name as project_name, t.start_time, t.end_time, t.completed, t.id, t.project_id, t.work_package
            FROM tasks t
            JOIN projects p ON t.project_id = p.id
            WHERE ifnull(t.archived, 0) = 0 AND ifnull(p.archived, 0) = 0
            ORDER BY t.start_date ASC
            """
        ).fetchall()

def get_upcoming_meeting():
    today = datetime.date.today().isoformat()
    with sqlite3.connect(DB_NAME) as conn:
        return conn.execute(
            """
            SELECT t.title, t.deadline, p.name
            FROM tasks t
            JOIN projects p ON t.project_id = p.id
            WHERE LOWER(t.work_package) = 'meeting' AND t.completed = 0 AND t.deadline >= ?
              AND ifnull(t.archived, 0) = 0 AND ifnull(p.archived, 0) = 0
            ORDER BY t.deadline ASC
            LIMIT 1
            """,
            (today,)
        ).fetchone()

def get_tasks_for_date(date_str):
    with sqlite3.connect(DB_NAME) as conn:
        return conn.execute(
            """
            SELECT t.title, p.name, t.start_time, t.end_time, t.completed, t.work_package
            FROM tasks t
            JOIN projects p ON p.id = t.project_id
            WHERE ? BETWEEN ifnull(t.start_date, t.deadline) AND t.deadline
              AND ifnull(t.archived, 0) = 0 AND ifnull(p.archived, 0) = 0
            ORDER BY t.completed ASC, t.title COLLATE NOCASE
            """,
            (date_str,),
        ).fetchall()

def get_tasks_for_project_date(project_id, date_str):
    with sqlite3.connect(DB_NAME) as conn:
        return conn.execute(
            """
            SELECT id, title, start_time, end_time, completed, work_package
            FROM tasks
            WHERE project_id = ? AND (? BETWEEN ifnull(start_date, deadline) AND deadline)
              AND ifnull(archived, 0) = 0
            ORDER BY completed ASC, title COLLATE NOCASE
            """,
            (project_id, date_str),
        ).fetchall()

def get_dashboard_stats():
    today = datetime.date.today().isoformat()
    base = f"FROM tasks t JOIN projects p ON p.id = t.project_id WHERE {_ACTIVE}"
    with sqlite3.connect(DB_NAME) as conn:
        total = conn.execute(f"SELECT COUNT(*) {base}").fetchone()[0]
        completed = conn.execute(f"SELECT COUNT(*) {base} AND t.completed = 1").fetchone()[0]
        open_tasks = total - completed
        due_today = conn.execute(
            f"SELECT COUNT(*) {base} AND t.deadline = ? AND t.completed = 0",
            (today,),
        ).fetchone()[0]
        overdue = conn.execute(
            f"SELECT COUNT(*) {base} AND t.deadline < ? AND t.completed = 0",
            (today,),
        ).fetchone()[0]
        projects = conn.execute("SELECT COUNT(*) FROM projects WHERE ifnull(archived, 0) = 0").fetchone()[0]

    return {
        "projects": projects,
        "total_tasks": total,
        "open_tasks": open_tasks,
        "completed_tasks": completed,
        "due_today": due_today,
        "overdue": overdue,
    }


# Effort / man-month calculation.
# A task's effort is its explicit effort_days when set; otherwise it is estimated as one person working
# full time on every working day (Mon-Fri) from start to deadline. A task with a time range counts only
# that part of a WORK_HOURS_PER_DAY day (e.g. a 1-hour meeting = 0.125 man-days per day).

# 215 working days = 12 person-months, as in the EU Model Grant Agreement (MGA).
MGA_DAYS_PER_YEAR = 215
MAN_DAYS_PER_MONTH = MGA_DAYS_PER_YEAR / 12
WORK_HOURS_PER_DAY = 8
DEFAULT_WORKDAYS_PER_MONTH = 22

def _clean_effort(effort_days):
    """Store a positive effort, or NULL for 'estimate from dates'."""
    try:
        value = float(effort_days)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None

def _parse_date(value):
    try:
        return datetime.date.fromisoformat(value) if value else None
    except ValueError:
        return None

def working_days(start, end):
    """Number of Mon-Fri days from start to end inclusive (ISO strings or dates)."""
    start = _parse_date(start) if isinstance(start, str) else start
    end = _parse_date(end) if isinstance(end, str) else end
    if start is None or end is None or end < start:
        return 0
    total_days = (end - start).days + 1
    full_weeks, remainder = divmod(total_days, 7)
    count = full_weeks * 5
    for offset in range(remainder):
        if (start.weekday() + offset) % 7 < 5:
            count += 1
    return count

def _day_fraction(start_time, end_time):
    """Fraction of a working day covered by a time range; 1.0 when there is no usable range."""
    try:
        sh, sm = (int(x) for x in start_time.split(":"))
        eh, em = (int(x) for x in end_time.split(":"))
    except (AttributeError, ValueError):
        return 1.0
    minutes = (eh * 60 + em) - (sh * 60 + sm)
    if minutes <= 0:
        return 1.0
    return min(1.0, minutes / (WORK_HOURS_PER_DAY * 60))

def estimate_effort_days(start_date, deadline, start_time=None, end_time=None):
    """Effort implied by a task's dates: working days x share of the day, at least 0 man-days."""
    start = start_date or deadline
    days = working_days(start, deadline)
    if days == 0 and _parse_date(deadline):
        days = 1  # a task due on a weekend still takes a day of work
    return days * _day_fraction(start_time, end_time)

def task_effort_days(start_date, deadline, start_time=None, end_time=None, effort_days=None):
    """Returns (man_days, is_estimated)."""
    explicit = _clean_effort(effort_days)
    if explicit is not None:
        return explicit, False
    return estimate_effort_days(start_date, deadline, start_time, end_time), True

def get_project_effort(project_id):
    """Man-day/man-month totals for a project.

    Archived tasks are included: archiving finished work should not shrink the project's effort.
    """
    with sqlite3.connect(DB_NAME) as conn:
        rows = conn.execute(
            """
            SELECT start_date, deadline, start_time, end_time, effort_days, completed, ifnull(work_package, '')
            FROM tasks WHERE project_id = ?
            """,
            (project_id,),
        ).fetchall()
        project = conn.execute("SELECT start_date, end_date, budget_pm FROM projects WHERE id = ?",
                               (project_id,)).fetchone()

    total = done = 0.0
    estimated = 0
    by_wp = {}
    for start_date, deadline, start_time, end_time, effort_days, completed, wp in rows:
        days, is_estimated = task_effort_days(start_date, deadline, start_time, end_time, effort_days)
        total += days
        if completed:
            done += days
        if is_estimated:
            estimated += 1
        key = wp.strip() or "General"
        by_wp[key] = by_wp.get(key, 0.0) + days

    duration_months = None
    team_size = None
    if project:
        duration_months = months_between(project[0], project[1])
        if duration_months:
            team_size = (total / MAN_DAYS_PER_MONTH) / duration_months

    return {
        "task_count": len(rows),
        "estimated_tasks": estimated,
        "total_days": total,
        "done_days": done,
        "remaining_days": total - done,
        "total_months": total / MAN_DAYS_PER_MONTH,
        "done_months": done / MAN_DAYS_PER_MONTH,
        "remaining_months": (total - done) / MAN_DAYS_PER_MONTH,
        "by_work_package": {k: v / MAN_DAYS_PER_MONTH for k, v in sorted(by_wp.items(), key=lambda kv: -kv[1])},
        "duration_months": duration_months,
        "team_size": team_size,
        "budget_pm": project[2] if project else None,
    }

def format_effort_summary(effort):
    """One-line human-readable summary of get_project_effort() output (planned effort from tasks)."""
    if not effort["task_count"]:
        return "Planned (tasks): no tasks yet"
    text = f"Planned (tasks): {effort['total_months']:.2f} man-months ({effort['total_days']:.1f} man-days)"
    if effort["team_size"] is not None:
        text += f"  ·  ≈ {effort['team_size']:.2f} people over {effort['duration_months']:.1f} months"
    if effort.get("budget_pm"):
        share = effort["total_months"] / effort["budget_pm"] * 100
        text += f"  ·  {share:.0f}% of {effort['budget_pm']:g} MM budget"
    return text

def format_effort_breakdown(effort):
    """Multi-line tooltip text: per work package plus how many tasks were estimated from dates."""
    lines = [f"1 man-month = {MAN_DAYS_PER_MONTH:.2f} man-days ({MGA_DAYS_PER_YEAR} days = 12 months, MGA)", ""]
    for wp, months in effort["by_work_package"].items():
        lines.append(f"{wp}: {months:.2f} MM")
    if effort["estimated_tasks"]:
        lines.append("")
        lines.append(f"{effort['estimated_tasks']} of {effort['task_count']} tasks have no effort set and are "
                     "estimated from their dates (working days, full-time unless a time range is given).")
    return "\n".join(lines)


# Man-month budget -> timesheet allocation.
# Starting from the person-months a project is budgeted (e.g. from the grant's WP months data), work out how
# much time each project member must book per workday, and what is left over each month to spread by hand.

BUDGET_FIELDS = ("budget_pm", "duration_months", "staff_count", "hours_per_day", "workdays_per_month")

def months_between(start, end):
    """Calendar months from start to end inclusive, e.g. 2026-01-01..2028-12-31 -> 36.0; None if unknown."""
    start, end = _parse_date(start), _parse_date(end)
    if start is None or end is None or end < start:
        return None
    end_next = end + datetime.timedelta(days=1)
    months = (end_next.year - start.year) * 12 + (end_next.month - start.month)
    months += (end_next.day - start.day) / 30.4375
    return round(months, 2)

def get_project_budget(project_id):
    """Budget inputs as a dict (values may be None when not set yet)."""
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute(f"SELECT {', '.join(BUDGET_FIELDS)} FROM projects WHERE id = ?", (project_id,)).fetchone()
    return dict(zip(BUDGET_FIELDS, row)) if row else None

def set_project_budget(project_id, budget_pm=None, duration_months=None, staff_count=None,
                       hours_per_day=None, workdays_per_month=None):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            f"UPDATE projects SET {', '.join(f + '=?' for f in BUDGET_FIELDS)} WHERE id = ?",
            (budget_pm, duration_months, staff_count, hours_per_day, workdays_per_month, project_id),
        )

def calculate_allocation(budget_pm, duration_months, staff_count, hours_per_day=WORK_HOURS_PER_DAY,
                         workdays_per_month=DEFAULT_WORKDAYS_PER_MONTH):
    """Spread a person-month budget evenly over the project's months and people.

    Returns None when an input is missing or not positive. Mirrors the 'man-month' worksheet:
    per-month workload, per-person-per-month workload (PM, days, hours), the whole minutes each person books
    per workday, the minutes per month left over to distribute manually, and the two cross-checks.
    """
    inputs = (budget_pm, duration_months, staff_count, hours_per_day, workdays_per_month)
    if any(v is None or v <= 0 for v in inputs):
        return None
    pm_per_month = budget_pm / duration_months
    pm_per_person_month = pm_per_month / staff_count
    days_per_person_month = pm_per_person_month * MAN_DAYS_PER_MONTH
    hours_per_person_month = days_per_person_month * hours_per_day
    minutes_per_person_month = hours_per_person_month * 60
    daily_minutes = int(minutes_per_person_month // workdays_per_month)
    leftover_minutes = minutes_per_person_month - daily_minutes * workdays_per_month
    check_hours = (daily_minutes * workdays_per_month + leftover_minutes) / 60
    check_pm = check_hours / hours_per_day / MAN_DAYS_PER_MONTH * staff_count * duration_months
    return {
        "pm_per_month": pm_per_month,
        "pm_per_person_month": pm_per_person_month,
        "days_per_person_month": days_per_person_month,
        "hours_per_person_month": hours_per_person_month,
        "daily_hours": daily_minutes // 60,
        "daily_minutes": daily_minutes % 60,
        "daily_total_minutes": daily_minutes,
        "leftover_minutes": leftover_minutes,
        "check_hours": check_hours,
        "check_pm": check_pm,
    }

def get_project_allocation(project_id):
    budget = get_project_budget(project_id)
    return calculate_allocation(*(budget[f] for f in BUDGET_FIELDS)) if budget else None

def format_allocation_summary(budget, allocation):
    if not allocation:
        return ""
    return (f"Budget {budget['budget_pm']:g} MM / {budget['duration_months']:g} months / "
            f"{budget['staff_count']:g} people  →  each person books {allocation['daily_hours']} h "
            f"{allocation['daily_minutes']} min per workday, +{allocation['leftover_minutes']:.1f} min/month to spread")


# Timesheet: the minutes actually worked on a project each day, entered by hand.
# Planned effort comes from tasks; the timesheet is what was really done.

def set_time_entry(project_id, date_str, minutes):
    """Store the minutes worked on a project on a day; 0 or empty removes the entry."""
    with sqlite3.connect(DB_NAME) as conn:
        if minutes and minutes > 0:
            conn.execute("INSERT OR REPLACE INTO time_entries (date, project_id, minutes) VALUES (?, ?, ?)",
                         (date_str, project_id, minutes))
        else:
            conn.execute("DELETE FROM time_entries WHERE date = ? AND project_id = ?", (date_str, project_id))

def get_time_entries_for_date(date_str):
    """{project_id: minutes} worked on a day."""
    with sqlite3.connect(DB_NAME) as conn:
        rows = conn.execute("SELECT project_id, minutes FROM time_entries WHERE date = ?", (date_str,)).fetchall()
    return dict(rows)

def get_time_entries_for_month(project_id, year, month):
    """{iso_date: minutes} for one project and month."""
    prefix = f"{year:04d}-{month:02d}-%"
    with sqlite3.connect(DB_NAME) as conn:
        rows = conn.execute("SELECT date, minutes FROM time_entries WHERE project_id = ? AND date LIKE ?",
                            (project_id, prefix)).fetchall()
    return dict(rows)

def get_monthly_time(project_id):
    """[(YYYY-MM, minutes)] for every month with entries, oldest first."""
    with sqlite3.connect(DB_NAME) as conn:
        return conn.execute(
            """
            SELECT substr(date, 1, 7) AS month, SUM(minutes)
            FROM time_entries WHERE project_id = ?
            GROUP BY month ORDER BY month
            """,
            (project_id,),
        ).fetchall()

def get_project_time_total(project_id):
    with sqlite3.connect(DB_NAME) as conn:
        return conn.execute("SELECT ifnull(SUM(minutes), 0) FROM time_entries WHERE project_id = ?",
                            (project_id,)).fetchone()[0]

def minutes_to_pm(minutes, hours_per_day=None):
    """Convert booked minutes to person-months (215 days = 12 months)."""
    hours_per_day = hours_per_day or WORK_HOURS_PER_DAY
    return minutes / 60 / hours_per_day / MAN_DAYS_PER_MONTH

def format_minutes(minutes):
    minutes = round(minutes or 0)
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest:02d} min" if hours else f"{rest} min"

def monthly_target_minutes(allocation):
    """Minutes one person should book per month according to the man-month budget."""
    return allocation["hours_per_person_month"] * 60 if allocation else None

def get_time_summary(project_id, year=None, month=None):
    """Booked time for a month and in total, compared with the budget's per-person target."""
    today = datetime.date.today()
    year, month = year or today.year, month or today.month
    budget = get_project_budget(project_id) or {}
    allocation = get_project_allocation(project_id)
    hours_per_day = budget.get("hours_per_day")
    month_minutes = sum(get_time_entries_for_month(project_id, year, month).values())
    total_minutes = get_project_time_total(project_id)
    personal_share = None
    if allocation:
        personal_share = budget["budget_pm"] / budget["staff_count"]
    return {
        "month_minutes": month_minutes,
        "month_pm": minutes_to_pm(month_minutes, hours_per_day),
        "target_minutes": monthly_target_minutes(allocation),
        "total_minutes": total_minutes,
        "total_pm": minutes_to_pm(total_minutes, hours_per_day),
        "personal_share_pm": personal_share,
    }

def format_time_summary(summary):
    text = f"Booked this month: {format_minutes(summary['month_minutes'])}"
    if summary["target_minutes"]:
        percent = summary["month_minutes"] / summary["target_minutes"] * 100
        text += f" of {format_minutes(summary['target_minutes'])} target ({percent:.0f}%)"
    text += f"  ·  total {summary['total_pm']:.3f} PM"
    if summary["personal_share_pm"]:
        text += f" of your {summary['personal_share_pm']:.2f} PM share"
    return text


# Archive: archived tasks/projects are hidden from every view and search, but kept in the database.

def set_task_archived(task_id, archived=True):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("UPDATE tasks SET archived=? WHERE id=?", (1 if archived else 0, task_id))

def archive_completed_tasks(project_id):
    """Archive every completed task of a project; returns how many were archived."""
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.execute(
            "UPDATE tasks SET archived=1 WHERE project_id=? AND completed=1 AND ifnull(archived, 0)=0",
            (project_id,),
        )
        return cursor.rowcount

def set_project_archived(project_id, archived=True):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("UPDATE projects SET archived=? WHERE id=?", (1 if archived else 0, project_id))

def get_archived_projects():
    """Archived projects as (id, name, start_date, end_date, task_count)."""
    with sqlite3.connect(DB_NAME) as conn:
        return conn.execute(
            """
            SELECT p.id, p.name, p.start_date, p.end_date, COUNT(t.id)
            FROM projects p
            LEFT JOIN tasks t ON t.project_id = p.id
            WHERE p.archived = 1
            GROUP BY p.id
            ORDER BY p.name COLLATE NOCASE
            """
        ).fetchall()

def get_archived_tasks():
    """Individually archived tasks of active projects as (id, title, deadline, completed, project_id, project_name)."""
    with sqlite3.connect(DB_NAME) as conn:
        return conn.execute(
            """
            SELECT t.id, t.title, t.deadline, t.completed, p.id, p.name
            FROM tasks t
            JOIN projects p ON p.id = t.project_id
            WHERE t.archived = 1 AND ifnull(p.archived, 0) = 0
            ORDER BY t.deadline DESC
            """
        ).fetchall()


def _like(query):
    escaped = query.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    return f"%{escaped}%"

def search_tasks(query, limit=100):
    """Tasks whose title, notes, work package or project name contains the query."""
    pattern = _like(query)
    with sqlite3.connect(DB_NAME) as conn:
        return conn.execute(
            """
            SELECT t.id, t.title, t.deadline, t.completed, p.id, p.name
            FROM tasks t
            JOIN projects p ON p.id = t.project_id
            WHERE ifnull(t.archived, 0) = 0 AND ifnull(p.archived, 0) = 0
              AND (t.title LIKE ? ESCAPE '!' OR ifnull(t.notes, '') LIKE ? ESCAPE '!'
                   OR ifnull(t.work_package, '') LIKE ? ESCAPE '!' OR p.name LIKE ? ESCAPE '!')
            ORDER BY t.completed ASC, t.deadline ASC
            LIMIT ?
            """,
            (pattern, pattern, pattern, pattern, limit),
        ).fetchall()

def search_logs(query, limit=50):
    """Daily logs containing the query (matched on their plain text), newest first."""
    needle = query.lower()
    with sqlite3.connect(DB_NAME) as conn:
        rows = conn.execute("SELECT date, content FROM daily_logs ORDER BY date DESC").fetchall()
    matches = []
    for date_str, content in rows:
        plain = log_to_plain(content or "")
        if needle in plain.lower():
            matches.append((date_str, plain))
            if len(matches) >= limit:
                break
    return matches


# Daily-log images: files live in an "attachments" folder next to the database and are
# referenced by relative path, so moving the folder (database + attachments) keeps them working.

def attachments_dir():
    return Path(DB_NAME).parent / "attachments"

def store_attachment(data, suffix=".png"):
    """Save image bytes in the attachments folder; returns the relative path used in log HTML."""
    folder = attachments_dir()
    folder.mkdir(parents=True, exist_ok=True)
    suffix = suffix.lower() if suffix and suffix.startswith(".") else ".png"
    name = f"{uuid.uuid4().hex}{suffix}"
    (folder / name).write_bytes(data)
    return f"attachments/{name}"

def attachment_path(relative):
    return Path(DB_NAME).parent / relative

def is_rich_log(content):
    return content.lstrip()[:15].lower().startswith(("<!doctype html", "<html"))

def log_to_plain(content):
    """Plain-text view of a log (logs containing images are stored as HTML)."""
    if not is_rich_log(content):
        return content
    text = re.sub(r"(?is)<(head|style)\b.*?</\1>", "", content)
    text = re.sub(r"(?i)<img\b[^>]*>", "[image]", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", "", text)
    return html.unescape(text).strip()
