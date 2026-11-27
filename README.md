<<<<<<< HEAD
# 🎓 Smart Exam Allocation & Seating System
> **3rd-Year University Database Management Systems (DBMS) Project**  
> *A high-integrity automated exam hall distribution, seating chart generation, and conflict-free invigilator scheduling system built on PostgreSQL and FastAPI.*

---

## 📌 Project Overview
Manual exam hall seating arrangement and invigilation assignment in universities is prone to:
1. **Seat overlaps and over-allocation** exceeding physical room capacity.
2. **Double-booking faculty** to multiple exam halls on the same date and time slot.
3. **Missing eligible students** due to human oversight in manual roster entry.

The **Smart Exam Allocation & Seating System** solves these challenges using **strict relational database constraints** combined with **greedy capacity-fill algorithms**, replacing printed paper noticeboards with real-time digital door displays and student lookup portals.

---

## 🛠️ Tech Stack
- **Database:** PostgreSQL 15 (Relational DDL, Foreign Keys, Compound Unique Constraints, Grouping & Set Operations)
- **Backend:** Python 3.11, FastAPI, Uvicorn, psycopg2-binary (Threaded Connection Pool)
- **Frontend:** Responsive Single-Page Application (SPA) with Tailwind CSS, Jinja2 Templates, Vanilla JavaScript
- **DevOps:** Docker & Docker Compose

---

## 🗄️ Relational Database Architecture (Strictly 6 Entities)

The database schema (`database/init.sql`) implements normalized relations satisfying 3NF:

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
3. Queries `Classroom` ordered by `Exam_Capacity ASC` (or Room_No).
4. Verifies total physical capacity $\sum \text{Capacity} \ge \text{Total Students}$.
5. Allocates students sequentially from `Seat_No = 1` up to `Exam_Capacity`. When room capacity is exhausted, advances to the next room.
6. Executes atomic bulk `INSERT` into `Seating_Plan` inside a database transaction.

### 2. Conflict-Free Invigilator Assignment
`POST /api/allocate-invigilators/{exam_id}`
1. Queries distinct `Room_No` currently occupied in `Seating_Plan` for this `exam_id`.
2. Identifies the `Exam_Date` and `Time_Slot` of the target exam.
3. Queries `Faculty` who are **not currently assigned** to any room during that exact date and time window:
   ```sql
   WHERE Faculty_ID NOT IN (
       SELECT Faculty_ID FROM Invigilation inv 
       JOIN Exam_Session es ON inv.Exam_ID = es.Exam_ID
       WHERE es.Exam_Date = :exam_date AND es.Time_Slot = :time_slot
   )
   ```
4. Assigns one faculty member to each room and commits to `Invigilation`.

---

## 📊 The 5 Required Demonstration Queries (For Project Evaluation)

These 5 queries are included in `database/init.sql` and can be tested live from the dashboard or through API endpoints:

### Query 1: Multi-Table JOIN (Student Seating Location)
*Endpoint:* `GET /api/query/1-student-location?usn=1RV21CS001`
```sql
SELECT 
    s.USN,
    s.Name AS Student_Name,
    s.Branch,
    s.Semester,
    e.Course_Code,
    e.Exam_Type,
    e.Exam_Date,
    e.Time_Slot,
    sp.Room_No,
    sp.Seat_No,
    COALESCE(f.Name, 'Not Assigned Yet') AS Invigilator_Name,
    COALESCE(f.Department, 'N/A') AS Invigilator_Department
FROM Seating_Plan sp
JOIN Student s ON sp.USN = s.USN
JOIN Exam_Session e ON sp.Exam_ID = e.Exam_ID
LEFT JOIN Invigilation inv ON inv.Exam_ID = sp.Exam_ID AND inv.Room_No = sp.Room_No
LEFT JOIN Faculty f ON inv.Faculty_ID = f.Faculty_ID
WHERE s.USN = '1RV21CS001' AND e.Exam_Date = CURRENT_DATE;
```

### Query 2: Smart Door Display Query
*Endpoint:* `GET /api/query/2-smart-door?room_no=LH-101`
```sql
SELECT 
    c.Room_No,
    c.Exam_Capacity,
    e.Exam_ID,
    e.Course_Code,
    e.Exam_Type,
    e.Exam_Date,
    e.Time_Slot,
    COALESCE(f.Name, 'No Invigilator Assigned') AS Invigilator_Name,
    COALESCE(f.Department, 'N/A') AS Invigilator_Dept,
    COUNT(sp.USN) AS Total_Allocated_Students
FROM Classroom c
JOIN Exam_Session e ON e.Exam_Date = CURRENT_DATE AND e.Time_Slot = '09:30 AM - 11:00 AM'
LEFT JOIN Invigilation inv ON inv.Exam_ID = e.Exam_ID AND inv.Room_No = c.Room_No
LEFT JOIN Faculty f ON inv.Faculty_ID = f.Faculty_ID
LEFT JOIN Seating_Plan sp ON sp.Exam_ID = e.Exam_ID AND sp.Room_No = c.Room_No
WHERE c.Room_No = 'LH-101'
GROUP BY c.Room_No, c.Exam_Capacity, e.Exam_ID, e.Course_Code, e.Exam_Type, e.Exam_Date, e.Time_Slot, f.Name, f.Department;
```

### Query 3: Aggregation (Allocated vs. Empty Seats Left)
*Endpoint:* `GET /api/query/3-capacity-aggregation/1`
```sql
SELECT 
    c.Room_No,
    c.Exam_Capacity,
    COUNT(sp.USN) AS Allocated_Students,
    (c.Exam_Capacity - COUNT(sp.USN)) AS Empty_Seats_Left,
    ROUND((COUNT(sp.USN)::DECIMAL / c.Exam_Capacity::DECIMAL) * 100, 2) AS Occupancy_Percentage
FROM Classroom c
LEFT JOIN Seating_Plan sp ON c.Room_No = sp.Room_No AND sp.Exam_ID = 1
GROUP BY c.Room_No, c.Exam_Capacity
ORDER BY c.Room_No ASC;
```

### Query 4: Subquery with NOT IN (Missed Eligible Students)
*Endpoint:* `GET /api/query/4-unallocated-students/1/5/CSE`
```sql
SELECT 
    s.USN,
    s.Name,
    s.Branch,
    s.Semester
FROM Student s
WHERE s.Semester = 5 
  AND s.Branch = 'CSE'
  AND s.USN NOT IN (
      SELECT sp.USN 
      FROM Seating_Plan sp 
      WHERE sp.Exam_ID = 1
  )
ORDER BY s.USN ASC;
```

### Query 5: Data Integrity Audit (GROUP BY and HAVING)
*Endpoint:* `GET /api/query/5-integrity-check`
```sql
SELECT 
    f.Faculty_ID,
    f.Name AS Faculty_Name,
    e.Exam_Date,
    e.Time_Slot,
    COUNT(*) AS Duplicate_Assignments,
    STRING_AGG(inv.Room_No, ', ') AS Assigned_Rooms
FROM Invigilation inv
JOIN Exam_Session e ON inv.Exam_ID = e.Exam_ID
JOIN Faculty f ON inv.Faculty_ID = f.Faculty_ID
GROUP BY f.Faculty_ID, f.Name, e.Exam_Date, e.Time_Slot
HAVING COUNT(*) > 1;
```
*(If this query returns 0 rows, system scheduling integrity is mathematically proven).*

---

## 🚀 Running the Project

### Option A: Using Docker Compose (One-Click Setup)
Make sure Docker Desktop is installed and running.

1. Open a terminal in the project root:
   ```bash
   docker-compose up --build
   ```
2. Once started:
   - **Interactive Web Dashboard:** [http://localhost:8000](http://localhost:8000)
   - **FastAPI Interactive Docs (Swagger):** [http://localhost:8000/docs](http://localhost:8000/docs)
   - **PostgreSQL Database:** `localhost:5432` (User: `postgres`, Pass: `postgrespassword`, DB: `exam_db`)

---

### Option B: Connecting to an External / Local PostgreSQL Later

If you want to connect this backend to your existing local PostgreSQL installation (e.g. pgAdmin 4 or Windows PostgreSQL service) or a cloud instance (Supabase/Neon/Render):

#### Step 1: Initialize Database Schema in your PostgreSQL
Run the SQL script `database/init.sql` using `psql` or pgAdmin:
```bash
# In psql:
psql -U postgres -d your_database_name -f database/init.sql
```
*Or open `database/init.sql` in pgAdmin Query Tool and click Execute (F5).*

#### Step 2: Configure Environment Variables
Open or edit the `.env` file in the project root:
```env
DB_HOST=localhost
DB_PORT=5432
DB_NAME=exam_db
DB_USER=postgres
DB_PASSWORD=your_actual_postgres_password

# Or provide a single connection string:
# DATABASE_URL=postgresql://postgres:your_actual_postgres_password@localhost:5432/exam_db
```

#### Step 3: Run the FastAPI App Locally (Python Virtual Environment)
```bash
# 1. Create and activate virtual environment
python -m venv venv
# On Windows PowerShell:
.\venv\Scripts\Activate.ps1
# On Mac/Linux:
source venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Start the application
uvicorn app.main:app --reload --port 8000
```
Visit [http://localhost:8000](http://localhost:8000) to view the application.

---

## 📂 Project Directory Structure

```
d:\dbms project\
├── database/
│   └── init.sql                 # DDL: 6 Tables, Foreign Keys, Constraints, Mock Data & 5 Queries
├── app/
│   ├── templates/
│   │   └── index.html           # Tailwind UI Dashboard, Student Lookup & Door Display
│   ├── database.py              # psycopg2 Threaded Connection Pool with auto-retry
│   └── main.py                  # Core allocation algorithms & REST APIs
├── .env.example                 # Template for environment variables
├── .env                         # Active configuration for DB connection
├── requirements.txt             # Python libraries
├── Dockerfile                   # Container build definition for FastAPI
├── docker-compose.yml           # Multi-container orchestration (Postgres + Backend)
└── README.md                    # Project report and documentation
```

---

## 🎯 Quick Verification / Demo Checklist for Professor & Evaluator
1. Open [http://localhost:8000](http://localhost:8000)
2. In the **Seating Allocation** card, click **Run Seating Allocation** for Exam ID 1 (Sem 5, CSE).
3. In the **Invigilator Allocation** card, click **Assign Invigilators**.
4. In the **Student Lookup**, search `1RV21CS001` to view their room (`LH-103`), seat number, and assigned invigilator.
5. In the **Door Display**, select `LH-101` and click **Generate Door Chart** -> Click **Open Printable Sheet**.
6. In the **DBMS Project Evaluation Lab**, click each of the 5 query tabs and hit **Execute SQL Live** to demonstrate the set-based operations and constraint checks.
=======
# Smart-exam-allocation-and-management-
>>>>>>> 5d4bdeb784e425ecd501807f331014472bbd3e0b
