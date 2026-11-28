import os
import re
import time
import sqlite3
from datetime import date, timedelta
from contextlib import contextmanager
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

try:
    import psycopg2
    from psycopg2 import pool
    HAS_PSYCOPG2 = True
except ImportError:
    HAS_PSYCOPG2 = False

# Configuration from Environment Variables (Supports Docker & Local PostgreSQL)
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = os.getenv("DB_PORT", "5432")
DB_NAME = os.getenv("DB_NAME", "exam_db")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "postgrespassword")
DATABASE_URL = os.getenv("DATABASE_URL")

SQLITE_DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "exam_db.sqlite3")

db_pool = None
active_engine = "uninitialized"


def get_connection_kwargs():
    """Extract connection parameters from DATABASE_URL or individual env vars."""
    if DATABASE_URL:
        return {"dsn": DATABASE_URL}
    return {
        "host": DB_HOST,
        "port": DB_PORT,
        "dbname": DB_NAME,
        "user": DB_USER,
        "password": DB_PASSWORD,
        "connect_timeout": 2,
    }


def _init_sqlite_schema():
    """Creates the 6-table schema and seeds mock data in SQLite when PostgreSQL is unavailable."""
    conn = sqlite3.connect(SQLITE_DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON;")
    cur = conn.cursor()

    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='Student';")
    if cur.fetchone():
        # Check if schema already includes bench layout columns
        cur.execute("PRAGMA table_info(Classroom);")
        classroom_cols = {row[1] for row in cur.fetchall()}
        cur.execute("PRAGMA table_info(Seating_Plan);")
        seating_cols = {row[1] for row in cur.fetchall()}
        if "Num_Rows" in classroom_cols and "Row_No" in seating_cols:
            if "Column_Benches_Json" not in classroom_cols:
                cur.execute("ALTER TABLE Classroom ADD COLUMN Column_Benches_Json TEXT;")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS Room_Seat_Template (
                    Template_ID INTEGER PRIMARY KEY AUTOINCREMENT,
                    Room_No VARCHAR(20) NOT NULL REFERENCES Classroom(Room_No) ON DELETE CASCADE,
                    Row_No INT NOT NULL CHECK (Row_No > 0),
                    Bench_No INT NOT NULL CHECK (Bench_No > 0),
                    Bench_Position INT NOT NULL CHECK (Bench_Position BETWEEN 1 AND 3),
                    Assigned_Branch VARCHAR(50),
                    CONSTRAINT uq_room_template_seat UNIQUE (Room_No, Row_No, Bench_No, Bench_Position)
                );
            """)
            conn.commit()
            conn.close()
            return
        # Rebuild local preview DB if upgrading from the legacy schema
        cur.executescript("""
            DROP TABLE IF EXISTS Invigilation;
            DROP TABLE IF EXISTS Seating_Plan;
            DROP TABLE IF EXISTS Exam_Session;
            DROP TABLE IF EXISTS Classroom;
            DROP TABLE IF EXISTS Faculty;
            DROP TABLE IF EXISTS Student;
        """)

    cur.executescript("""
        CREATE TABLE Student (
            USN VARCHAR(20) PRIMARY KEY,
            Name VARCHAR(100) NOT NULL,
            Branch VARCHAR(50) NOT NULL,
            Semester INT NOT NULL CHECK (Semester >= 1 AND Semester <= 8)
        );

        CREATE TABLE Faculty (
            Faculty_ID VARCHAR(20) PRIMARY KEY,
            Name VARCHAR(100) NOT NULL,
            Department VARCHAR(50) NOT NULL
        );

        CREATE TABLE Classroom (
            Room_No VARCHAR(20) PRIMARY KEY,
            Num_Rows INT NOT NULL DEFAULT 5 CHECK (Num_Rows > 0),
            Benches_Per_Row INT NOT NULL DEFAULT 3 CHECK (Benches_Per_Row > 0),
            Bench_Capacity INT NOT NULL DEFAULT 2 CHECK (Bench_Capacity IN (2, 3)),
            Column_Benches_Json TEXT,
            Exam_Capacity INT NOT NULL CHECK (Exam_Capacity > 0)
        );

        CREATE TABLE Exam_Session (
            Exam_ID INTEGER PRIMARY KEY AUTOINCREMENT,
            Course_Code VARCHAR(20) NOT NULL,
            Exam_Type VARCHAR(50) NOT NULL,
            Exam_Date DATE NOT NULL,
            Time_Slot VARCHAR(50) NOT NULL
        );

        CREATE TABLE Seating_Plan (
            Allocation_ID INTEGER PRIMARY KEY AUTOINCREMENT,
            Exam_ID INT NOT NULL REFERENCES Exam_Session(Exam_ID) ON DELETE CASCADE,
            USN VARCHAR(20) NOT NULL REFERENCES Student(USN) ON DELETE CASCADE,
            Room_No VARCHAR(20) NOT NULL REFERENCES Classroom(Room_No) ON DELETE CASCADE,
            Seat_No INT NOT NULL CHECK (Seat_No > 0),
            Row_No INT NOT NULL DEFAULT 1 CHECK (Row_No > 0),
            Bench_No INT NOT NULL DEFAULT 1 CHECK (Bench_No > 0),
            Bench_Position INT NOT NULL DEFAULT 1 CHECK (Bench_Position BETWEEN 1 AND 3),
            CONSTRAINT uq_exam_student UNIQUE (Exam_ID, USN),
            CONSTRAINT uq_exam_room_bench_pos UNIQUE (Exam_ID, Room_No, Row_No, Bench_No, Bench_Position)
        );

        CREATE TABLE Invigilation (
            Duty_ID INTEGER PRIMARY KEY AUTOINCREMENT,
            Exam_ID INT NOT NULL REFERENCES Exam_Session(Exam_ID) ON DELETE CASCADE,
            Room_No VARCHAR(20) NOT NULL REFERENCES Classroom(Room_No) ON DELETE CASCADE,
            Faculty_ID VARCHAR(20) NOT NULL REFERENCES Faculty(Faculty_ID) ON DELETE CASCADE,
            CONSTRAINT uq_exam_faculty UNIQUE (Exam_ID, Faculty_ID),
            CONSTRAINT uq_exam_room UNIQUE (Exam_ID, Room_No)
        );

        CREATE TABLE Room_Seat_Template (
            Template_ID INTEGER PRIMARY KEY AUTOINCREMENT,
            Room_No VARCHAR(20) NOT NULL REFERENCES Classroom(Room_No) ON DELETE CASCADE,
            Row_No INT NOT NULL CHECK (Row_No > 0),
            Bench_No INT NOT NULL CHECK (Bench_No > 0),
            Bench_Position INT NOT NULL CHECK (Bench_Position BETWEEN 1 AND 3),
            Assigned_Branch VARCHAR(50),
            CONSTRAINT uq_room_template_seat UNIQUE (Room_No, Row_No, Bench_No, Bench_Position)
        );
    """)

    today = date.today().isoformat()
    tomorrow = (date.today() + timedelta(days=1)).isoformat()

    cur.executemany(
        "INSERT INTO Classroom (Room_No, Num_Rows, Benches_Per_Row, Bench_Capacity, Exam_Capacity) VALUES (?, ?, ?, ?, ?);",
        [
            ("LH-101", 4, 3, 2, 24),
            ("LH-102", 5, 3, 2, 30),
            ("LH-103", 3, 2, 2, 12),
            ("CS-LAB-1", 5, 2, 3, 30),
            ("AUDITORIUM", 8, 4, 3, 96),
        ],
    )

    cur.executemany(
        "INSERT INTO Faculty (Faculty_ID, Name, Department) VALUES (?, ?, ?);",
        [
            ("FAC001", "Dr. Ramesh Kumar", "Computer Science & Engineering"),
            ("FAC002", "Prof. Priya Sharma", "Information Science & Engineering"),
            ("FAC003", "Dr. Anand Verma", "Computer Science & Engineering"),
            ("FAC004", "Prof. Sunita Rao", "Electronics & Communication"),
            ("FAC005", "Dr. Suresh Patil", "Mechanical Engineering"),
            ("FAC006", "Prof. Divya Hegde", "Computer Science & Engineering"),
        ],
    )

    cur.executemany(
        "INSERT INTO Exam_Session (Exam_ID, Course_Code, Exam_Type, Exam_Date, Time_Slot) VALUES (?, ?, ?, ?, ?);",
        [
            (1, "21CS51", "CIE-1", today, "09:30 AM - 11:00 AM"),
            (2, "21CS52", "CIE-1", today, "02:00 PM - 03:30 PM"),
            (3, "21IS53", "CIE-2", tomorrow, "09:30 AM - 11:00 AM"),
        ],
    )

    students = [
        ("1RV21CS001", "Aarav Sharma", "CSE", 5),
        ("1RV21CS002", "Aditi Rao", "CSE", 5),
        ("1RV21CS003", "Akash Nair", "CSE", 5),
        ("1RV21CS004", "Ananya Gupta", "CSE", 5),
        ("1RV21CS005", "Ayush Verma", "CSE", 5),
        ("1RV21CS006", "Bhavana Reddy", "CSE", 5),
        ("1RV21CS007", "Chetan Kumar", "CSE", 5),
        ("1RV21CS008", "Deepika Bhat", "CSE", 5),
        ("1RV21CS009", "Dhruv Patel", "CSE", 5),
        ("1RV21CS010", "Esha Joshi", "CSE", 5),
        ("1RV21CS011", "Gaurav Kulkarni", "CSE", 5),
        ("1RV21CS012", "Harshita Iyer", "CSE", 5),
        ("1RV21CS013", "Ishaan Deshmukh", "CSE", 5),
        ("1RV21CS014", "Janani Krishnan", "CSE", 5),
        ("1RV21CS015", "Karthik Prabhu", "CSE", 5),
        ("1RV21CS016", "Lavanya Shenoy", "CSE", 5),
        ("1RV21CS017", "Manish Hegde", "CSE", 5),
        ("1RV21CS018", "Neha Kulkarni", "CSE", 5),
        ("1RV21CS019", "Omkar Patil", "CSE", 5),
        ("1RV21CS020", "Pooja Kamath", "CSE", 5),
        ("1RV21CS021", "Pranav Menon", "CSE", 5),
        ("1RV21CS022", "Rhea Chakraborty", "CSE", 5),
        ("1RV21CS023", "Rohan Gowda", "CSE", 5),
        ("1RV21CS024", "Sahana Hegde", "CSE", 5),
        ("1RV21CS025", "Siddharth Rao", "CSE", 5),
        ("1RV21CS026", "Tanvi Pai", "CSE", 5),
        ("1RV21CS027", "Utkarsh Singh", "CSE", 5),
        ("1RV21CS028", "Varun Nayak", "CSE", 5),
        ("1RV21CS029", "Vidya Murthy", "CSE", 5),
        ("1RV21CS030", "Yashaswini K", "CSE", 5),
        ("1RV21CS099", "Zoya Khan (Unallocated Demo)", "CSE", 5),
        ("1RV21AM001", "Abhinav Rao", "AML", 5),
        ("1RV21AM002", "Bhargavi Nair", "AML", 5),
        ("1RV21AM003", "Charan Gowda", "AML", 5),
        ("1RV21AM004", "Divyashree K", "AML", 5),
        ("1RV21AM005", "Eshwar Hegde", "AML", 5),
        ("1RV21AM006", "Farhan Ali", "AML", 5),
        ("1RV21AM007", "Gayathri Menon", "AML", 5),
        ("1RV21AM008", "Harish Shetty", "AML", 5),
        ("1RV21AM009", "Indira Joshi", "AML", 5),
        ("1RV21AM010", "Jayanth Patil", "AML", 5),
        ("1RV21AM011", "Kavya Sharma", "AML", 5),
        ("1RV21AM012", "Lokesh Verma", "AML", 5),
        ("1RV21AM013", "Meghana Bhat", "AML", 5),
        ("1RV21AM014", "Nikhil Kulkarni", "AML", 5),
        ("1RV21AM015", "Ojaswini Pai", "AML", 5),
        ("1RV21AM016", "Pavan Kumar", "AML", 5),
        ("1RV21AM017", "Qasim Ahmed", "AML", 5),
        ("1RV21AM018", "Raksha Deshmukh", "AML", 5),
        ("1RV21AM019", "Sanjay Kamath", "AML", 5),
        ("1RV21AM020", "Tejaswini Iyer", "AML", 5),
        ("1RV21IS001", "Arjun Nambiar", "ISE", 5),
        ("1RV21IS002", "Bhavya Shetty", "ISE", 5),
        ("1RV21IS003", "Chirag Sethi", "ISE", 5),
    ]
    cur.executemany("INSERT INTO Student (USN, Name, Branch, Semester) VALUES (?, ?, ?, ?);", students)

    # LH-103: 3 rows x 2 benches x 2 seats = 12 seats; LH-101: 4 rows x 3 benches x 2 seats = 24 seats
    seating = []
    for i in range(1, 13):
        idx = i - 1
        row_no = (idx // 4) + 1
        bench_no = ((idx % 4) // 2) + 1
        pos = (idx % 2) + 1
        seating.append((1, f"1RV21CS0{i:02d}", "LH-103", i, row_no, bench_no, pos))
    for i in range(13, 26):
        idx = i - 13
        row_no = (idx // 6) + 1
        bench_no = ((idx % 6) // 2) + 1
        pos = (idx % 2) + 1
        seating.append((1, f"1RV21CS0{i:02d}", "LH-101", i - 12, row_no, bench_no, pos))
    cur.executemany(
        "INSERT INTO Seating_Plan (Exam_ID, USN, Room_No, Seat_No, Row_No, Bench_No, Bench_Position) VALUES (?, ?, ?, ?, ?, ?, ?);",
        seating,
    )

    cur.executemany(
        "INSERT INTO Invigilation (Exam_ID, Room_No, Faculty_ID) VALUES (?, ?, ?);",
        [(1, "LH-103", "FAC001"), (1, "LH-101", "FAC002")],
    )

    conn.commit()
    conn.close()
    print(f"[DB] Initialized local SQLite preview database at {SQLITE_DB_PATH}")


class _SQLiteCursorWrapper:
    """Adapts PostgreSQL %s placeholders and minor syntax differences to SQLite."""

    def __init__(self, cursor: sqlite3.Cursor):
        self._cursor = cursor

    @staticmethod
    def _adapt_sql(sql: str) -> str:
        adapted = sql.replace("%s", "?")
        adapted = re.sub(r"::DECIMAL\b", "", adapted, flags=re.IGNORECASE)
        adapted = re.sub(r"\bSTRING_AGG\s*\(", "GROUP_CONCAT(", adapted, flags=re.IGNORECASE)
        return adapted

    def execute(self, sql: str, params=None):
        adapted = self._adapt_sql(sql)
        if params is not None:
            return self._cursor.execute(adapted, params)
        return self._cursor.execute(adapted)

    def executemany(self, sql: str, seq_of_params):
        return self._cursor.executemany(self._adapt_sql(sql), seq_of_params)

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()


def init_db_pool(retries: int = 2, delay: int = 1):
    """Initializes PostgreSQL pool if available, otherwise falls back to local SQLite."""
    global db_pool, active_engine
    if HAS_PSYCOPG2:
        conn_params = get_connection_kwargs()
        for attempt in range(1, retries + 1):
            try:
                db_pool = pool.ThreadedConnectionPool(minconn=1, maxconn=20, **conn_params)
                active_engine = "postgresql"
                print(f"[DB] Connected to PostgreSQL (Attempt {attempt})")
                return
            except Exception as e:
                print(f"[DB] PostgreSQL unavailable (Attempt {attempt}/{retries}): {e}")
                if attempt < retries:
                    time.sleep(delay)

    # Fallback to SQLite so the app and frontend work out of the box
    _init_sqlite_schema()
    active_engine = "sqlite"
    print("[DB] Running in SQLite Preview Mode (Connect PostgreSQL anytime via .env)")


def get_db_engine() -> str:
    return active_engine


@contextmanager
def get_db_cursor(commit: bool = False):
    """Yields a database cursor (PostgreSQL or SQLite fallback) with automatic commit/rollback."""
    global db_pool, active_engine
    if active_engine == "uninitialized":
        init_db_pool(retries=1)

    if active_engine == "postgresql" and db_pool is not None:
        conn = db_pool.getconn()
        try:
            with conn.cursor() as cursor:
                yield cursor
            if commit:
                conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            db_pool.putconn(conn)
    else:
        conn = sqlite3.connect(SQLITE_DB_PATH)
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            cursor = _SQLiteCursorWrapper(conn.cursor())
            yield cursor
            if commit:
                conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
