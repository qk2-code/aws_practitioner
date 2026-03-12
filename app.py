import random
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Tuple, Dict, Set

try:
    from rich import print
    from rich.console import Console
    from rich.table import Table
    from rich.prompt import Prompt, IntPrompt
except ImportError:
    print("[red]The 'rich' package is required. Install with 'pip install -r requirements.txt'.[/red]")
    sys.exit(1)

# ------------------------------------------------------------
# 1. Configuration
# ------------------------------------------------------------

# Path to the markdown file containing questions
MARKDOWN_PATH = Path("questions.md")

# SQLite database file
DB_PATH = Path("database.db")

# Number of questions per random test
TEST_QUESTION_COUNT = 20

# ------------------------------------------------------------
# 2. Data structures
# ------------------------------------------------------------

class Question:
    """Represents a single question extracted from the Markdown file."""
    def __init__(self, qid: int, text: str, options: List[Tuple[str, bool]]):
        self.id = qid                # integer id used in the DB
        self.text = text.strip()     # question text
        self.options = options       # list of (option_text, is_correct) tuples

    def correct_indices(self) -> Set[int]:
        """Return the set of 1‑based indices that are correct."""
        return {idx + 1 for idx, (_, correct) in enumerate(self.options) if correct}

    def display(self) -> None:
        """Pretty‑print the question and its options."""
        console = Console()
        console.print(f"[bold underline]Q{self.id}: {self.text}[/bold underline]")
        for idx, (opt_text, _) in enumerate(self.options, 1):
            console.print(f"  {idx}. {opt_text}")

    def answer_correct(self, user_choices: Set[int]) -> bool:
        """Return True if the user’s choices match the correct indices."""
        return user_choices == self.correct_indices()

    def correct_answer_text(self) -> str:
        """Return a human‑readable string of the correct answer(s)."""
        correct = [f"{idx}. {opt_text}"
                   for idx, (opt_text, is_corr) in enumerate(self.options, 1)
                   if is_corr]
        return ", ".join(correct)


# ------------------------------------------------------------
# 3. Markdown parsing
# ------------------------------------------------------------

def load_questions_from_md(md_path: Path) -> List[Question]:
    """Parse the Markdown file and return a list of Question objects."""
    if not md_path.is_file():
        print(f"[red]Markdown file not found: {md_path}[/red]")
        sys.exit(1)

    content = md_path.read_text(encoding="utf-8")

    # Pattern for question header (level‑3 heading)
    question_header_re = re.compile(r"^### (.+)", re.MULTILINE)
    # Pattern for options
    option_re = re.compile(r"^- \[([ x])\]\s+(.+)$", re.MULTILINE)

    # Find all question positions
    headers = [(m.start(), m.group(1)) for m in question_header_re.finditer(content)]
    questions: List[Question] = []

    for idx, (pos, header_text) in enumerate(headers):
        # Determine the slice for this question: from header to just before next header
        next_start = headers[idx + 1][0] if idx + 1 < len(headers) else len(content)
        block = content[pos:next_start]

        # Extract options
        options = []
        for opt_match in option_re.finditer(block):
            is_correct = opt_match.group(1).lower() == "x"
            opt_text = opt_match.group(2).strip()
            options.append((opt_text, is_correct))

        if not options:
            print(f"[yellow]Warning: No options found for question '{header_text}'. Skipping.[/yellow]")
            continue

        q = Question(qid=idx + 1, text=header_text, options=options)
        questions.append(q)

    print(f"[green]Loaded {len(questions)} questions from {md_path}.[/green]")
    return questions


# ------------------------------------------------------------
# 4. Database helpers
# ------------------------------------------------------------

def get_db_conn() -> sqlite3.Connection:
    """Return a SQLite connection, creating tables if necessary."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    # Create tables if they do not exist
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            correct INTEGER NOT NULL,
            total INTEGER NOT NULL,
            percentage REAL NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS wrong_answers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            question_id INTEGER NOT NULL,
            timestamp TEXT NOT NULL
        )
    """)
    conn.commit()
    return conn


def record_attempt(correct: int, total: int) -> None:
    """Store a finished test attempt in the database."""
    conn = get_db_conn()
    cur = conn.cursor()
    pct = (correct / total) * 100 if total else 0.0
    cur.execute("""
        INSERT INTO attempts (timestamp, correct, total, percentage)
        VALUES (?,?,?,?)
    """, (datetime.now(timezone.utc).date().isoformat(), correct, total, pct))
    conn.commit()
    conn.close()


def add_wrong_answer(question_id: int) -> None:
    """Insert a question into the wrong_answers table."""
    conn = get_db_conn()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO wrong_answers (question_id, timestamp)
        VALUES (?, ?)
    """, (question_id, datetime.now(timezone.utc).date().isoformat()))
    conn.commit()
    conn.close()


def clear_wrong_answer(question_id: int) -> None:
    """Remove a question from the wrong_answers table when answered correctly."""
    conn = get_db_conn()
    cur = conn.cursor()
    cur.execute("""
        DELETE FROM wrong_answers WHERE question_id = ?
    """, (question_id,))
    conn.commit()
    conn.close()


def get_wrong_questions() -> List[int]:
    """Return a list of question_ids that are currently marked wrong."""
    conn = get_db_conn()
    cur = conn.cursor()
    cur.execute("SELECT DISTINCT question_id FROM wrong_answers")
    rows = cur.fetchall()
    conn.close()
    return [row["question_id"] for row in rows]


# ------------------------------------------------------------
# 5. Quiz logic
# ------------------------------------------------------------

def present_question(q: Question) -> bool:
    """Show a question, prompt for answer(s) and return True if correct."""
    q.display()

    # Determine if multiple answers are expected
    correct_cnt = len(q.correct_indices())
    if correct_cnt > 1:
        user_input = Prompt.ask(
            f"[cyan]Select all correct options (comma separated, e.g. 1,3)[/cyan]"
        )
        try:
            selections = {int(s.strip()) for s in user_input.split(",") if s.strip()}
        except ValueError:
            selections = set()
    else:
        # Single answer
        try:
            sel = IntPrompt.ask("[cyan]Select the correct option number[/cyan]")
            selections = {sel}
        except Exception:
            selections = set()

    if q.answer_correct(selections):
        print("[bold green]Correct![/bold green]")
        return True
    else:
        print("[bold red]Incorrect.[/bold red]")
        print(f"[italic]Correct answer(s):[/italic] {q.correct_answer_text()}")
        return False


def take_random_test(questions: List[Question]) -> None:
    """Conduct a random test of TEST_QUESTION_COUNT questions."""
    selected = random.sample(questions, k=min(TEST_QUESTION_COUNT, len(questions)))
    correct_cnt = 0
    for q in selected:
        print("\n")
        if present_question(q):
            correct_cnt += 1
        else:
            add_wrong_answer(q.id)
    # After all questions
    print("\n[bold underline]Test finished![/bold underline]")
    print(f"You answered [bold]{correct_cnt}[/bold] out of [bold]{len(selected)}[/bold] correctly.")
    record_attempt(correct_cnt, len(selected))


def take_wrong_test(questions: List[Question]) -> None:
    """Conduct a test using only previously wrong answers."""
    wrong_ids = get_wrong_questions()
    if not wrong_ids:
        print("[yellow]No previously wrong answers recorded. Take a random test first![/yellow]")
        return

    # Map ids to question objects
    id_to_q = {q.id: q for q in questions}

    # Filter questions that are in wrong_ids
    wrong_qs = [id_to_q[qid] for qid in wrong_ids if qid in id_to_q]
    if not wrong_qs:
        print("[yellow]Some wrong answers refer to missing questions.[/yellow]")
        return

    # Limit to 20 if more
    selected = random.sample(wrong_qs, k=min(TEST_QUESTION_COUNT, len(wrong_qs)))
    correct_cnt = 0
    for q in selected:
        print("\n")
        if present_question(q):
            correct_cnt += 1
            clear_wrong_answer(q.id)  # remove from wrong list
        else:
            # keep it already marked wrong – do nothing
            pass
    print("\n[bold underline]Wrong‑answers test finished![/bold underline]")
    print(f"You answered [bold]{correct_cnt}[/bold] out of [bold]{len(selected)}[/bold] correctly.")
    record_attempt(correct_cnt, len(selected))


# ------------------------------------------------------------
# 6. Stats
# ------------------------------------------------------------

def week_range(option_num: int) -> Tuple[datetime, datetime]:
    """
    Return the start and end datetime for a given week option.

    option_num: 1 – current week (last 7 days), 2 – previous week, etc.
    """
    today = datetime.now(timezone.utc).date()
    # End of the week is today
    end_date = today
    # Start is 7 days ago
    start_date = end_date - timedelta(days=7 * (option_num - 1)) - timedelta(days=7) + timedelta(days=1)
    # Convert to datetime for comparison
    start_dt = datetime.combine(start_date, datetime.min.time())
    end_dt = datetime.combine(end_date, datetime.max.time())
    return start_dt, end_dt


def show_stats() -> None:
    """Display statistics for a selected week."""
    options = [
        "This week (last 7 days)",
        "Previous week",
        "2 weeks ago",
        "3 weeks ago",
    ]

    print("\n[bold]Select a week to view statistics:[/bold]")
    for idx, opt in enumerate(options, 1):
        print(f"  {idx}. {opt}")

    try:
        sel = IntPrompt.ask(
            "Enter choice:", choices=[str(i) for i in range(1, 5)]
        )
        week_start, week_end = week_range(sel)
    except Exception:
        print("[red]Invalid selection. Returning to main menu.[/red]")
        return

    conn = get_db_conn()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT correct, total, percentage, timestamp
        FROM attempts
        WHERE timestamp BETWEEN ? AND ?
        ORDER BY timestamp ASC
        """,
        (week_start.isoformat(), week_end.isoformat()),
    )
    rows = cur.fetchall()
    conn.close()

    if not rows:
        print("[yellow]No attempts recorded for this period.[/yellow]")
        return

    attempts = len(rows)

    # --- NEW AGGREGATION LOGIC ---------------------------------------------
    # Sum the raw counts across all attempts in the period
    total_correct = sum(r["correct"] for r in rows)
    total_total   = sum(r["total"]   for r in rows)

    # Compute a single overall percentage from the aggregated totals
    overall_pct = (
        (total_correct / total_total * 100) if total_total > 0 else 0.0
    )
    # ------------------------------------------------------------------------

    print("\n[bold underline]Statistics[/bold underline]")
    print(f"Period: {week_start.date()} – {week_end.date()}")
    print(f"Number of correctly answered questions: [bold]{total_correct}[/bold]")
    print(f"Number of answered questions overall: [bold]{total_total}[/bold]")
    print(f"Overall score: [bold]{overall_pct:.2f}%[/bold]")
    print("\n[bold]Attempts detail:[/bold]")

    table = Table(show_header=True, header_style="bold magenta")
    table.add_column("Timestamp")
    table.add_column("Correct")
    table.add_column("Total")
    table.add_column("Score")

    for r in rows:
        table.add_row(
            r["timestamp"],
            str(r["correct"]),
            str(r["total"]),
            f"{r['percentage']:.2f}%",
        )

    console = Console()
    console.print(table)


# ------------------------------------------------------------
# 7. Main menu
# ------------------------------------------------------------

def main_menu() -> None:
    """Display the main menu and dispatch actions."""
    # Load all questions once
    all_questions = load_questions_from_md(MARKDOWN_PATH)
    if not all_questions:
        print("[red]No questions loaded. Exiting.[/red]")
        return

    while True:
        print("\n[bold underline]AWS Learning Quiz[/bold underline]")
        print("1. Take a random test (20 questions)")
        print("2. Take a test from questions previously answered incorrectly")
        print("3. Stats")
        print("4. Exit")

        choice = Prompt.ask("Select an option:", choices=["1", "2", "3", "4"])

        if choice == "1":
            take_random_test(all_questions)
        elif choice == "2":
            take_wrong_test(all_questions)
        elif choice == "3":
            show_stats()
        elif choice == "4":
            print("[green]Goodbye![/green]")
            break
        else:
            print("[red]Unknown choice. Try again.[/red]")


# ------------------------------------------------------------
# 8. Entry point
# ------------------------------------------------------------

if __name__ == "__main__":
    # Ensure database file exists
    if not DB_PATH.exists():
        # Touch file to create
        DB_PATH.touch()
    main_menu()