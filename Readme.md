# 🎓 Smart Exam Allocation & Seating System
> **3rd-Year University Database Management Systems (DBMS) Project**  
> *An automated exam hall distribution, seating chart generation, and conflict-free invigilator scheduling system built with FastAPI, PostgreSQL (with automatic local SQLite preview fallback), and Tailwind CSS.*

---

## 📌 Project Overview
Manual exam hall seating arrangement and invigilation assignment in universities is prone to:
1. **Seat overlaps and over-allocation** exceeding physical room capacity.
2. **Double-booking faculty** to multiple exam halls on the same date and time slot.
3. **Missing eligible students** due to human oversight in manual roster entry.

The **Smart Exam Allocation & Seating System** solves these challenges using **strict relational database constraints** combined with **greedy capacity-fill algorithms**, replacing printed paper noticeboards with real-time digital door displays and student lookup portals.

---

## 🛠️ Tech Stack
- **Database:** PostgreSQL 15 (Primary) + Automatic SQLite Preview Fallback (`exam_db.sqlite3`) when PostgreSQL is not yet configured
- **Backend:** Python 3, FastAPI, Uvicorn, `psycopg2-binary` (Threaded Connection Pool)
- **Frontend:** Responsive Single-Page Dashboard (HTML, Tailwind CSS, Vanilla JS served via Jinja2 templates)
- **DevOps:** Docker & Docker Compose

---

## 🗄️ Relational Database Architecture (Strictly 6 Entities)

The database schema ([database/init.sql](database/init.sql)) implements normalized relations satisfying 3NF:

```
+-------------+         +-----------------+         +-------------------+
|   Student   |         |  Exam_Session   |         |     Classroom     |
+-------------+         +-----------------+         +-------------------+
| USN (PK)    |         | Exam_ID (PK)    |         | Room_No (PK)      |
| Name        |         | Course_Code     |         | Exam_Capacity     |
| Branch      |         | Exam_Type       |         +-------------------+
| Semester    |         | Exam_Date       |                   |
+-------------+         | Time_Slot       |                   |
       |                +-----------------+                   |
       |                        |                             |
       |          +-------------+-------------+               |
       |          |                           |               |
       v          v                           v               v
+-----------------------------+         +-----------------------------+
|        Seating_Plan         |         |        Invigilation         |
+-----------------------------+         +-----------------------------+
| Allocation_ID (PK, Auto)    |         | Duty_ID (PK, Auto)          |
| Exam_ID (FK)                |         | Exam_ID (FK)                |
| USN (FK)                    |         | Room_No (FK)                |
| Room_No (FK)                |         | Faculty_ID (FK)             |
| Seat_No (Integer)           |         +-----------------------------+
+-----------------------------+                        |
Constraint: UNIQUE(Exam_ID, USN)                       v
                                                +----------------+
                                                |    Faculty     |
                                                +----------------+
                                                | Faculty_ID(PK) |
                                                | Name           |
                                                | Department     |
                                                +----------------+
```

### Table Definitions & Integrity Constraints

| # | Entity | Primary Key | Foreign Keys | Key Constraints & Invariants |
|---|---|---|---|---|
| 1 | `Student` | `USN` | None | `Semester BETWEEN 1 AND 8` |
| 2 | `Faculty` | `Faculty_ID` | None | `Name NOT NULL`, `Department NOT NULL` |
| 3 | `Classroom` | `Room_No` | None | `Exam_Capacity > 0` (Strict physical limit) |
| 4 | `Exam_Session` | `Exam_ID` (Auto) | None | Composite indexed on `(Exam_Date, Time_Slot)` |
| 5 | `Seating_Plan` | `Allocation_ID` (Auto) | `Exam_ID`, `USN`, `Room_No` | **`UNIQUE(Exam_ID, USN)`**: Student cannot hold >1 seat in the same exam session. |
| 6 | `Invigilation` | `Duty_ID` (Auto) | `Exam_ID`, `Room_No`, `Faculty_ID` | **`UNIQUE(Exam_ID, Faculty_ID)`**: Teacher cannot be double-booked.<br>**`UNIQUE(Exam_ID, Room_No)`**: Exactly 1 teacher per room. |

---

## ⚡ Core Backend Algorithms (`app/main.py`)

### 1. Sequential Room Capacity Seating Allocation
`POST /api/allocate-seating/{exam_id}/{semester}/{branch}`
1. Verifies the existence of `Exam_Session`.
2. Queries all eligible students in `Student` where `Semester = :sem` and `Branch = :branch` sorted deterministically by `USN ASC`.
3. Queries `Classroom` ordered by `Exam_Capacity ASC, Room_No ASC`.
4. Verifies total physical capacity is greater than or equal to total students.
5. Allocates students sequentially from `Seat_No = 1` up to `Exam_Capacity`. When room capacity is exhausted, advances to the next room.
6. Executes atomic bulk `INSERT` into `Seating_Plan` inside a database transaction.

### 2. Conflict-Free Invigilator Assignment
`POST /api/allocate-invigilators/{exam_id}`
1. Queries distinct `Room_No` currently occupied in `Seating_Plan` for this `exam_id`.
2. Identifies the `Exam_Date` and `Time_Slot` of the target exam.
3. Queries `Faculty` who are **not currently assigned** to any room during that exact date and time window (`NOT IN` subquery).
4. Assigns one faculty member to each room and commits to `Invigilation`.

### 3. Lookup & Display Endpoints
- `GET /api/student-seat/{usn}/{exam_date}` — Returns exact `Room_No`, `Seat_No`, exam details, and invigilator.
- `GET /api/door-display/{room_no}/{exam_date}/{time_slot}` — Returns room metadata, invigilator, and sorted student seating chart.
- `GET /api/health` — Reports server status and active database engine (`postgresql` or `sqlite`).

---

## 📊 The 5 Required Demonstration Queries (For Project Evaluation)

These 5 queries are included in `database/init.sql` and can be executed live from the dashboard UI or API endpoints:

1. **Multi-Table JOIN** (`GET /api/query/1-student-location?usn=1RV21CS001`) — Student's exact seating location, course, and invigilator for today's exam.
2. **Smart Door Display** (`GET /api/query/2-smart-door?room_no=LH-101`) — Current exam, capacity, invigilator, and total allocated students for a room.
3. **Aggregation** (`GET /api/query/3-capacity-aggregation/1`) — Total allocated students vs. empty seats left per classroom using `COUNT` and `GROUP BY`.
4. **Subquery (`NOT IN`)** (`GET /api/query/4-unallocated-students/1/5/CSE`) — Eligible students in a semester/branch missed by seating allocation.
5. **Data Integrity Audit** (`GET /api/query/5-integrity-check`) — Uses `GROUP BY` and `HAVING COUNT(*) > 1` to prove no faculty member is double-booked on the same date and time slot (0 rows = 100% integrity).

---

## 🚀 How to Run

### Option 1: Instant Local Run (Zero PostgreSQL Setup Required)
`app/database.py` automatically creates and seeds a local SQLite database (`exam_db.sqlite3`) if PostgreSQL is not running yet, so you can test the full frontend and backend immediately:

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Then open in your browser:
- **Frontend Dashboard:** [http://localhost:8000](http://localhost:8000)
- **Swagger API Docs:** [http://localhost:8000/docs](http://localhost:8000/docs)

---

### Option 2: Connect to Your PostgreSQL Database (For DBMS Demo)

1. **Create the Database & Load Schema:**
   - Create a database named `exam_db` in **pgAdmin 4** or `psql`.
   - Execute `database/init.sql` against `exam_db`:
     ```bash
     psql -U postgres -d exam_db -f database/init.sql
     ```
2. **Install PostgreSQL Driver & Configure `.env`:**
   ```powershell
   pip install psycopg2-binary
   ```
   Update `.env` in the project root with your PostgreSQL credentials:
   ```env
   DB_HOST=localhost
   DB_PORT=5432
   DB_NAME=exam_db
   DB_USER=postgres
   DB_PASSWORD=your_actual_postgres_password
   ```
3. **Start the Server:**
   ```powershell
   python -m uvicorn app.main:app --reload --port 8000
   ```
   `app/database.py` will automatically detect PostgreSQL and switch from SQLite to PostgreSQL.

---

### Option 3: Docker Compose (All-in-One Container Setup)
If Docker Desktop is installed:
```bash
docker-compose up --build
```
- **Frontend Dashboard:** [http://localhost:8000](http://localhost:8000)
- **PostgreSQL:** `localhost:5432` (auto-initialized from `database/init.sql`)

---

## 📂 Project Directory Structure

```
d:\dbms project\
├── database/
│   └── init.sql                 # PostgreSQL DDL: 6 Tables, Constraints, Mock Data & 5 Queries
├── app/
│   ├── templates/
│   │   └── index.html           # Tailwind UI Dashboard, Student Lookup & Door Display
│   ├── database.py              # PostgreSQL connection pool + automatic SQLite fallback
│   └── main.py                  # Core allocation algorithms & FastAPI REST endpoints
├── .env.example                 # Environment variables template
├── .env                         # Active DB connection configuration
├── requirements.txt             # Python dependencies
├── Dockerfile                   # Container build definition for FastAPI
├── docker-compose.yml           # Multi-container orchestration (PostgreSQL + Backend)
└── README.md                    # Project documentation and run guide
```

---

## 🎯 Quick Verification Checklist for Evaluation
1. Open [http://localhost:8000](http://localhost:8000).
2. In **Seating Allocation Engine**, click **Run Seating Allocation** for Exam ID `1` (Sem `5`, `CSE`).
3. In **Invigilator Allocation Engine**, click **Assign Invigilators (Zero Conflict)**.
4. In **Student Seating Lookup Portal**, search `1RV21CS001` to view room, seat number, and invigilator.
5. In **Digital Classroom Door Display**, select `LH-101` and click **Generate Door Chart** → **Open Printable Sheet**.
6. In the **5 Required Complex SQL Queries** section, switch through tabs `Query 1` to `Query 5` to execute and inspect live SQL results.
