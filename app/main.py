import os
import json
from datetime import date
from typing import Dict, List, Optional
from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .database import get_db_cursor, init_db_pool, get_db_engine


class ClassroomLayoutUpdate(BaseModel):
    num_rows: int = Field(..., ge=1, le=30)
    benches_per_row: int = Field(..., ge=1, le=20)
    bench_capacity: int = Field(..., ge=2, le=3)
    column_benches: Optional[List[int]] = None


class ClassroomCreate(BaseModel):
    room_no: str
    num_rows: int = Field(..., ge=1, le=30)
    benches_per_row: int = Field(..., ge=1, le=20)
    bench_capacity: int = Field(..., ge=2, le=3)
    column_benches: Optional[List[int]] = None


class BenchAllocationRequest(BaseModel):
    exam_id: int
    semester: int = Field(..., ge=1, le=8)
    branch_a: str
    branch_b: Optional[str] = None
    bench_capacity: Optional[int] = Field(default=None, ge=2, le=3)
    rows_to_seat: Optional[int] = Field(default=None, ge=1, le=30)
    room_nos: Optional[List[str]] = None


class SeatTemplateSlot(BaseModel):
    row_no: int = Field(..., ge=1, le=30)
    bench_no: int = Field(..., ge=1, le=20)
    bench_position: int = Field(..., ge=1, le=3)
    assigned_branch: Optional[str] = None


class RoomTemplateUpdate(BaseModel):
    slots: List[SeatTemplateSlot]


class CustomBenchAllocationRequest(BaseModel):
    exam_id: int
    semester: int = Field(..., ge=1, le=8)
    room_no: str
    slots: Optional[List[SeatTemplateSlot]] = None


class SmartPlanRequest(BaseModel):
    course_code: str
    exam_type: str = "CIE-1"
    exam_date: str
    time_slot: str
    semester: int = Field(..., ge=1, le=8)
    branch_a: str = "CSE"
    branch_b: Optional[str] = None
    department_counts: Optional[Dict[str, int]] = None
    student_limit: Optional[int] = Field(default=None, ge=1, le=500)
    num_classrooms: int = Field(..., ge=1, le=20)
    room_nos: Optional[List[str]] = None
    benches_per_room: Optional[int] = Field(default=None, ge=1, le=100)
    prefer_anti_cheating: bool = True


class SeatCoord(BaseModel):
    row_no: int = Field(..., ge=1, le=30)
    bench_no: int = Field(..., ge=1, le=20)
    bench_position: int = Field(..., ge=1, le=3)


class SeatSwapRequest(BaseModel):
    exam_id: int
    room_no: str
    seat_a: SeatCoord
    seat_b: SeatCoord

# Initialize FastAPI App
app = FastAPI(
    title="Smart Exam Allocation & Seating System",
    description="Automated university exam hall allocation and invigilator assignment backend",
    version="1.0.0"
)

# CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Template Engine Setup
templates_dir = os.path.join(os.path.dirname(__file__), "templates")
templates = Jinja2Templates(directory=templates_dir)

@app.on_event("startup")
def startup_event():
    init_db_pool()


# ==============================================================================
# FRONTEND ROUTE
# ==============================================================================

@app.get("/", response_class=HTMLResponse)
async def read_dashboard(request: Request):
    """Renders the comprehensive single-page university exam management dashboard."""
    return templates.TemplateResponse(request=request, name="index.html")


@app.get("/student", response_class=HTMLResponse)
async def read_student_portal(request: Request):
    """Renders the standalone Student Exam Seat Lookup Portal."""
    return templates.TemplateResponse(request=request, name="student.html")


@app.get("/designer", response_class=HTMLResponse)
async def read_classroom_designer(request: Request):
    """Renders the dedicated Admin Classroom & Bench Designer window."""
    return templates.TemplateResponse(request=request, name="designer.html")


# ==============================================================================
# 1. CORE ALLOCATION ALGORITHMS (AS REQUIRED)
# ==============================================================================

@app.post("/api/allocate-seating/{exam_id}/{semester}/{branch}")
def allocate_seating(exam_id: int, semester: int, branch: str):
    """
    Automated Seating Allocation Algorithm:
    1. Verify exam session exists.
    2. Fetch all students matching (semester, branch) ordered by USN.
    3. Fetch all classrooms ordered by capacity (or room_no).
    4. Loop through students and assign them to rooms sequentially (Seat 1 to capacity).
       Once a room hits Exam_Capacity, move to next room.
    5. Execute bulk INSERT into Seating_Plan.
    """
    clean_branch = branch.strip().upper()

    with get_db_cursor(commit=True) as cursor:
        # Step 0: Verify Exam Session
        cursor.execute("SELECT Exam_ID, Course_Code, Exam_Type, Exam_Date, Time_Slot FROM Exam_Session WHERE Exam_ID = %s;", (exam_id,))
        exam = cursor.fetchone()
        if not exam:
            raise HTTPException(status_code=404, detail=f"Exam with ID {exam_id} not found.")

        # Step 1: Fetch students matching semester and branch
        cursor.execute(
            """
            SELECT USN, Name FROM Student 
            WHERE Semester = %s AND UPPER(Branch) = %s 
            ORDER BY USN ASC;
            """,
            (semester, clean_branch)
        )
        students = cursor.fetchall()
        if not students:
            raise HTTPException(status_code=404, detail=f"No students found for Semester {semester} and Branch '{clean_branch}'.")

        # Step 2: Fetch available classrooms (excluding rooms booked by concurrent exams on same date & slot)
        cursor.execute(
            """
            SELECT c.Room_No, c.Exam_Capacity, c.Num_Rows, c.Benches_Per_Row, c.Bench_Capacity
            FROM Classroom c
            WHERE c.Room_No NOT IN (
                SELECT DISTINCT sp.Room_No
                FROM Seating_Plan sp
                JOIN Exam_Session es ON sp.Exam_ID = es.Exam_ID
                WHERE es.Exam_Date = %s AND es.Time_Slot = %s AND sp.Exam_ID <> %s
            )
            ORDER BY c.Exam_Capacity ASC, c.Room_No ASC;
            """,
            (exam[3], exam[4], exam_id)
        )
        classrooms = cursor.fetchall()
        if not classrooms:
            raise HTTPException(status_code=400, detail="No available classrooms found for this exam date and time slot.")

        total_capacity = sum(c[1] for c in classrooms)
        total_students = len(students)
        if total_students > total_capacity:
            raise HTTPException(
                status_code=400, 
                detail=f"Insufficient exam capacity! Required: {total_students} seats, Total Available: {total_capacity} seats."
            )

        # Clear existing seating plan for this exam to allow re-allocation without unique constraint collision
        cursor.execute("DELETE FROM Seating_Plan WHERE Exam_ID = %s;", (exam_id,))

        # Step 3: Sequential allocation loop with bench coordinates
        allocations = []  # list of tuples: (exam_id, usn, room_no, seat_no, row_no, bench_no, bench_position)
        student_idx = 0
        rooms_used_summary = []

        for room_no, capacity, num_rows, benches_per_row, bench_cap in classrooms:
            if student_idx >= total_students:
                break

            seats_assigned_in_room = 0
            for seat_no in range(1, capacity + 1):
                if student_idx >= total_students:
                    break
                usn = students[student_idx][0]
                zero_idx = seat_no - 1
                seats_per_row = benches_per_row * bench_cap
                row_no = min(num_rows, (zero_idx // seats_per_row) + 1)
                rem = zero_idx % seats_per_row
                bench_no = min(benches_per_row, (rem // bench_cap) + 1)
                bench_pos = (rem % bench_cap) + 1
                allocations.append((exam_id, usn, room_no, seat_no, row_no, bench_no, bench_pos))
                student_idx += 1
                seats_assigned_in_room += 1

            rooms_used_summary.append({
                "room_no": room_no,
                "capacity": capacity,
                "assigned_seats": seats_assigned_in_room,
                "empty_seats": capacity - seats_assigned_in_room
            })

        # Step 4: Bulk INSERT into Seating_Plan
        cursor.executemany(
            """
            INSERT INTO Seating_Plan (Exam_ID, USN, Room_No, Seat_No, Row_No, Bench_No, Bench_Position)
            VALUES (%s, %s, %s, %s, %s, %s, %s);
            """,
            allocations
        )

    return {
        "status": "success",
        "message": f"Successfully allocated {len(allocations)} students across {len(rooms_used_summary)} classrooms.",
        "exam_id": exam_id,
        "course_code": exam[1],
        "semester": semester,
        "branch": clean_branch,
        "total_students_allocated": len(allocations),
        "rooms_used": rooms_used_summary
    }


@app.post("/api/allocate-bench-seating")
def allocate_bench_seating(req: BenchAllocationRequest):
    """
    Row-Wise Dual-Branch Bench Seating Allocation Algorithm:
    - Supports 2-seater (Left: Branch A, Right: Branch B) or 3-seater (Left: Branch A, Middle: Empty Buffer, Right: Branch B).
    - Fills row-by-row, bench-by-bench up to teacher-selected `rows_to_seat` per room.
    - Excludes classrooms already booked by concurrent exams on the same Exam_Date & Time_Slot.
    """
    branch_a = req.branch_a.strip().upper()
    branch_b = req.branch_b.strip().upper() if req.branch_b and req.branch_b.strip() else None
    if branch_b == branch_a:
        branch_b = None

    with get_db_cursor(commit=True) as cursor:
        cursor.execute(
            "SELECT Exam_ID, Course_Code, Exam_Type, Exam_Date, Time_Slot FROM Exam_Session WHERE Exam_ID = %s;",
            (req.exam_id,)
        )
        exam = cursor.fetchone()
        if not exam:
            raise HTTPException(status_code=404, detail=f"Exam with ID {req.exam_id} not found.")

        cursor.execute(
            "SELECT USN, Name FROM Student WHERE Semester = %s AND UPPER(Branch) = %s ORDER BY USN ASC;",
            (req.semester, branch_a)
        )
        students_a = cursor.fetchall()
        if not students_a:
            raise HTTPException(status_code=404, detail=f"No students found for Semester {req.semester} and Branch '{branch_a}'.")

        students_b = []
        if branch_b:
            cursor.execute(
                "SELECT USN, Name FROM Student WHERE Semester = %s AND UPPER(Branch) = %s ORDER BY USN ASC;",
                (req.semester, branch_b)
            )
            students_b = cursor.fetchall()
            if not students_b:
                raise HTTPException(status_code=404, detail=f"No students found for Semester {req.semester} and Branch '{branch_b}'.")

        cursor.execute(
            """
            SELECT c.Room_No, c.Num_Rows, c.Benches_Per_Row, c.Bench_Capacity, c.Exam_Capacity
            FROM Classroom c
            WHERE c.Room_No NOT IN (
                SELECT DISTINCT sp.Room_No
                FROM Seating_Plan sp
                JOIN Exam_Session es ON sp.Exam_ID = es.Exam_ID
                WHERE es.Exam_Date = %s AND es.Time_Slot = %s AND sp.Exam_ID <> %s
            )
            ORDER BY c.Exam_Capacity ASC, c.Room_No ASC;
            """,
            (exam[3], exam[4], req.exam_id)
        )
        all_rooms = cursor.fetchall()
        if req.room_nos:
            allowed = {r.strip().upper() for r in req.room_nos if r.strip()}
            classrooms = [c for c in all_rooms if c[0].upper() in allowed]
        else:
            classrooms = all_rooms

        if not classrooms:
            raise HTTPException(status_code=400, detail="No available classrooms found for this exam date and time slot.")

        # Clear existing seating plan for this exam
        cursor.execute("DELETE FROM Seating_Plan WHERE Exam_ID = %s;", (req.exam_id,))

        allocations = []
        idx_a = 0
        idx_b = 0
        rooms_used_summary = []

        for room_no, num_rows, benches_per_row, room_bench_cap, _ in classrooms:
            if idx_a >= len(students_a) and idx_b >= len(students_b):
                break

            active_rows = min(num_rows, req.rows_to_seat) if req.rows_to_seat else num_rows
            bench_cap = req.bench_capacity if req.bench_capacity in (2, 3) else room_bench_cap

            seat_counter = 1
            count_a_room = 0
            count_b_room = 0

            for r in range(1, active_rows + 1):
                for b in range(1, benches_per_row + 1):
                    if idx_a >= len(students_a) and idx_b >= len(students_b):
                        break

                    if branch_b:
                        # Dual-branch row-wise mode: Left = Branch A, Right = Branch B
                        right_pos = 3 if bench_cap == 3 else 2
                        if idx_a < len(students_a):
                            allocations.append((req.exam_id, students_a[idx_a][0], room_no, seat_counter, r, b, 1))
                            idx_a += 1
                            seat_counter += 1
                            count_a_room += 1
                        if idx_b < len(students_b):
                            allocations.append((req.exam_id, students_b[idx_b][0], room_no, seat_counter, r, b, right_pos))
                            idx_b += 1
                            seat_counter += 1
                            count_b_room += 1
                    else:
                        # Single-branch mode: fill all bench positions sequentially
                        for pos in range(1, bench_cap + 1):
                            if idx_a >= len(students_a):
                                break
                            allocations.append((req.exam_id, students_a[idx_a][0], room_no, seat_counter, r, b, pos))
                            idx_a += 1
                            seat_counter += 1
                            count_a_room += 1

            assigned_total = count_a_room + count_b_room
            if assigned_total > 0:
                usable_capacity = active_rows * benches_per_row * (2 if (branch_b and bench_cap == 3) else bench_cap)
                rooms_used_summary.append({
                    "room_no": room_no,
                    "active_rows": active_rows,
                    "total_rows": num_rows,
                    "benches_per_row": benches_per_row,
                    "bench_capacity": bench_cap,
                    "branch_a_count": count_a_room,
                    "branch_b_count": count_b_room,
                    "assigned_seats": assigned_total,
                    "usable_capacity": usable_capacity,
                })

        unplaced_a = len(students_a) - idx_a
        unplaced_b = len(students_b) - idx_b
        if unplaced_a > 0 or unplaced_b > 0:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Insufficient bench capacity with the selected rows/rooms! "
                    f"Unplaced students -> {branch_a}: {unplaced_a}"
                    + (f", {branch_b}: {unplaced_b}" if branch_b else "")
                    + ". Increase 'Rows to Seat' or add more rooms."
                )
            )

        cursor.executemany(
            """
            INSERT INTO Seating_Plan (Exam_ID, USN, Room_No, Seat_No, Row_No, Bench_No, Bench_Position)
            VALUES (%s, %s, %s, %s, %s, %s, %s);
            """,
            allocations
        )

    return {
        "status": "success",
        "message": (
            f"Allocated {len(allocations)} students across {len(rooms_used_summary)} classrooms "
            f"({branch_a}" + (f" + {branch_b}" if branch_b else "") + ")."
        ),
        "exam_id": req.exam_id,
        "course_code": exam[1],
        "semester": req.semester,
        "branch_a": branch_a,
        "branch_b": branch_b,
        "total_students_allocated": len(allocations),
        "rooms_used": rooms_used_summary
    }


@app.post("/api/allocate-invigilators/{exam_id}")
def allocate_invigilators(exam_id: int):
    """
    Automated Invigilation Allocation Algorithm:
    1. Fetch all distinct rooms currently used in Seating_Plan for this exam_id.
    2. Fetch available faculty who are NOT assigned to this exam or any concurrent exam
       (same Exam_Date and Time_Slot) to prevent scheduling conflicts.
    3. Assign one faculty member to each room and execute INSERT into Invigilation table.
    """
    with get_db_cursor(commit=True) as cursor:
        # Step 0: Check exam details
        cursor.execute("SELECT Exam_ID, Exam_Date, Time_Slot, Course_Code FROM Exam_Session WHERE Exam_ID = %s;", (exam_id,))
        exam = cursor.fetchone()
        if not exam:
            raise HTTPException(status_code=404, detail=f"Exam with ID {exam_id} not found.")
        exam_date = exam[1]
        time_slot = exam[2]

        # Step 1: Fetch distinct rooms used in Seating_Plan for this exam
        cursor.execute(
            """
            SELECT DISTINCT Room_No 
            FROM Seating_Plan 
            WHERE Exam_ID = %s 
            ORDER BY Room_No ASC;
            """,
            (exam_id,)
        )
        rooms = [row[0] for row in cursor.fetchall()]
        if not rooms:
            raise HTTPException(
                status_code=400, 
                detail="No seating plan exists for this exam yet. Please run seating allocation first!"
            )

        # Clear existing invigilation duties for this exam to allow re-assignment
        cursor.execute("DELETE FROM Invigilation WHERE Exam_ID = %s;", (exam_id,))

        # Step 2: Fetch available faculty members
        # Excludes faculty already scheduled for ANY exam on the exact same date & time slot
        cursor.execute(
            """
            SELECT f.Faculty_ID, f.Name, f.Department
            FROM Faculty f
            WHERE f.Faculty_ID NOT IN (
                SELECT inv.Faculty_ID 
                FROM Invigilation inv
                JOIN Exam_Session es ON inv.Exam_ID = es.Exam_ID
                WHERE es.Exam_Date = %s AND es.Time_Slot = %s
            )
            ORDER BY f.Faculty_ID ASC;
            """,
            (exam_date, time_slot)
        )
        available_faculty = cursor.fetchall()

        if len(available_faculty) < len(rooms):
            raise HTTPException(
                status_code=400,
                detail=f"Not enough available faculty! Rooms to invigilate: {len(rooms)}, Available Faculty: {len(available_faculty)}."
            )

        # Step 3: Assign one faculty member per room
        assignments = []
        assignment_response = []
        for i, room_no in enumerate(rooms):
            faculty_id = available_faculty[i][0]
            faculty_name = available_faculty[i][1]
            faculty_dept = available_faculty[i][2]

            assignments.append((exam_id, room_no, faculty_id))
            assignment_response.append({
                "room_no": room_no,
                "faculty_id": faculty_id,
                "faculty_name": faculty_name,
                "department": faculty_dept
            })

        cursor.executemany(
            """
            INSERT INTO Invigilation (Exam_ID, Room_No, Faculty_ID)
            VALUES (%s, %s, %s);
            """,
            assignments
        )

    return {
        "status": "success",
        "message": f"Successfully assigned {len(assignments)} invigilators with zero scheduling conflicts.",
        "exam_id": exam_id,
        "course_code": exam[3],
        "exam_date": str(exam_date),
        "time_slot": time_slot,
        "assignments": assignment_response
    }


@app.get("/api/student-seat/{usn}/{exam_date}")
def get_student_seat(usn: str, exam_date: str):
    """
    Returns the exact Room_No and Seat_No for a student on a specific exam date,
    along with session details and assigned invigilator.
    """
    clean_usn = usn.strip().upper()

    with get_db_cursor() as cursor:
        cursor.execute(
            """
            SELECT 
                s.USN,
                s.Name AS Student_Name,
                s.Branch,
                s.Semester,
                e.Exam_ID,
                e.Course_Code,
                e.Exam_Type,
                e.Exam_Date,
                e.Time_Slot,
                sp.Room_No,
                sp.Seat_No,
                sp.Row_No,
                sp.Bench_No,
                sp.Bench_Position,
                COALESCE(f.Name, 'Not Assigned Yet') AS Invigilator_Name
            FROM Seating_Plan sp
            JOIN Student s ON sp.USN = s.USN
            JOIN Exam_Session e ON sp.Exam_ID = e.Exam_ID
            LEFT JOIN Invigilation inv ON inv.Exam_ID = sp.Exam_ID AND inv.Room_No = sp.Room_No
            LEFT JOIN Faculty f ON inv.Faculty_ID = f.Faculty_ID
            WHERE UPPER(s.USN) = %s AND e.Exam_Date = %s
            ORDER BY e.Time_Slot ASC;
            """,
            (clean_usn, exam_date)
        )
        rows = cursor.fetchall()

        if not rows:
            # Check if student exists
            cursor.execute("SELECT Name FROM Student WHERE UPPER(USN) = %s;", (clean_usn,))
            student_check = cursor.fetchone()
            if not student_check:
                raise HTTPException(status_code=404, detail=f"Student with USN '{clean_usn}' does not exist.")
            raise HTTPException(
                status_code=404, 
                detail=f"No exam seating found for student {clean_usn} ({student_check[0]}) on {exam_date}."
            )

        exams_data = []
        for r in rows:
            exams_data.append({
                "exam_id": r[4],
                "course_code": r[5],
                "exam_type": r[6],
                "exam_date": str(r[7]),
                "time_slot": r[8],
                "room_no": r[9],
                "seat_no": r[10],
                "row_no": r[11],
                "bench_no": r[12],
                "bench_position": r[13],
                "invigilator_name": r[14]
            })

        return {
            "usn": rows[0][0],
            "student_name": rows[0][1],
            "branch": rows[0][2],
            "semester": rows[0][3],
            "exam_date": exam_date,
            "exams": exams_data
        }


@app.get("/api/door-display/{room_no}/{exam_date}/{time_slot}")
def get_door_display(room_no: str, exam_date: str, time_slot: str, exam_id: Optional[int] = Query(default=None)):
    """
    Returns the current Exam, Course Code, Invigilator Name, and a full sorted list
    of all assigned USNs and Seat Numbers for that room. Ideal for digital door boards.
    """
    clean_room = room_no.strip().upper()

    with get_db_cursor() as cursor:
        # 1. Fetch Exam & Invigilator header
        if exam_id is not None:
            cursor.execute(
                """
                SELECT 
                    e.Exam_ID,
                    e.Course_Code,
                    e.Exam_Type,
                    e.Exam_Date,
                    e.Time_Slot,
                    c.Room_No,
                    c.Exam_Capacity,
                    c.Num_Rows,
                    c.Benches_Per_Row,
                    c.Bench_Capacity,
                    c.Column_Benches_Json,
                    COALESCE(f.Name, 'Not Assigned Yet') AS Invigilator_Name,
                    COALESCE(f.Department, 'N/A') AS Invigilator_Department
                FROM Classroom c
                JOIN Exam_Session e ON e.Exam_ID = %s
                LEFT JOIN Invigilation inv ON inv.Exam_ID = e.Exam_ID AND inv.Room_No = c.Room_No
                LEFT JOIN Faculty f ON inv.Faculty_ID = f.Faculty_ID
                WHERE UPPER(c.Room_No) = %s;
                """,
                (exam_id, clean_room)
            )
        else:
            cursor.execute(
                """
                SELECT 
                    e.Exam_ID,
                    e.Course_Code,
                    e.Exam_Type,
                    e.Exam_Date,
                    e.Time_Slot,
                    c.Room_No,
                    c.Exam_Capacity,
                    c.Num_Rows,
                    c.Benches_Per_Row,
                    c.Bench_Capacity,
                    c.Column_Benches_Json,
                    COALESCE(f.Name, 'Not Assigned Yet') AS Invigilator_Name,
                    COALESCE(f.Department, 'N/A') AS Invigilator_Department
                FROM Classroom c
                JOIN Exam_Session e ON e.Exam_Date = %s AND e.Time_Slot = %s
                LEFT JOIN Invigilation inv ON inv.Exam_ID = e.Exam_ID AND inv.Room_No = c.Room_No
                LEFT JOIN Faculty f ON inv.Faculty_ID = f.Faculty_ID
                WHERE UPPER(c.Room_No) = %s
                ORDER BY (SELECT COUNT(*) FROM Seating_Plan sp2 WHERE sp2.Exam_ID = e.Exam_ID AND UPPER(sp2.Room_No) = UPPER(c.Room_No)) DESC
                LIMIT 1;
                """,
                (exam_date, time_slot, clean_room)
            )
        header = cursor.fetchone()

        if not header:
            # Check if classroom exists
            cursor.execute("SELECT Room_No FROM Classroom WHERE UPPER(Room_No) = %s;", (clean_room,))
            if not cursor.fetchone():
                raise HTTPException(status_code=404, detail=f"Classroom '{clean_room}' does not exist.")
            raise HTTPException(
                status_code=404, 
                detail=f"No exam scheduled in room {clean_room} on {exam_date} during slot '{time_slot}'."
            )

        exam_id = header[0]

        # 2. Fetch all seated students in this room for this exam
        cursor.execute(
            """
            SELECT 
                sp.Seat_No,
                s.USN,
                s.Name,
                s.Branch,
                s.Semester,
                sp.Row_No,
                sp.Bench_No,
                sp.Bench_Position
            FROM Seating_Plan sp
            JOIN Student s ON sp.USN = s.USN
            WHERE sp.Exam_ID = %s AND UPPER(sp.Room_No) = %s
            ORDER BY sp.Row_No ASC, sp.Bench_No ASC, sp.Bench_Position ASC, sp.Seat_No ASC;
            """,
            (exam_id, clean_room)
        )
        students = [
            {
                "seat_no": row[0],
                "usn": row[1],
                "name": row[2],
                "branch": row[3],
                "semester": row[4],
                "row_no": row[5],
                "bench_no": row[6],
                "bench_position": row[7]
            }
            for row in cursor.fetchall()
        ]

        col_benches = _parse_column_benches(header[7], header[8], header[10])
        return {
            "room_no": header[5],
            "exam_capacity": header[6],
            "num_rows": header[7],
            "benches_per_row": header[8],
            "num_columns": header[8],
            "column_benches": col_benches,
            "bench_capacity": header[9],
            "exam_id": header[0],
            "course_code": header[1],
            "exam_type": header[2],
            "exam_date": str(header[3]),
            "time_slot": header[4],
            "invigilator_name": header[11],
            "invigilator_department": header[12],
            "allocated_students_count": len(students),
            "empty_seats": header[6] - len(students),
            "seating_chart": students
        }


# ==============================================================================
# 2. DEMONSTRATION & PROJECT GRADING QUERY ENDPOINTS (QUERIES 1 TO 5)
# ==============================================================================

@app.get("/api/query/1-student-location")
def query_1_student_location(usn: str = "1RV21CS001", exam_date: Optional[str] = None):
    """Query 1: Multi-Table JOIN Demonstration"""
    if not exam_date:
        exam_date = date.today().isoformat()
    return get_student_seat(usn, exam_date)


@app.get("/api/query/2-smart-door")
def query_2_smart_door(room_no: str = "LH-101", exam_date: Optional[str] = None, time_slot: str = "09:30 AM - 11:00 AM"):
    """Query 2: Smart Door Display Demonstration"""
    if not exam_date:
        exam_date = date.today().isoformat()
    return get_door_display(room_no, exam_date, time_slot)


@app.get("/api/query/3-capacity-aggregation/{exam_id}")
def query_3_capacity_aggregation(exam_id: int):
    """
    Query 3: Aggregation with COUNT and GROUP BY.
    Calculates total allocated students vs empty seats left for every classroom.
    """
    with get_db_cursor() as cursor:
        cursor.execute(
            """
            SELECT 
                c.Room_No,
                c.Exam_Capacity,
                COUNT(sp.USN) AS Allocated_Students,
                (c.Exam_Capacity - COUNT(sp.USN)) AS Empty_Seats_Left,
                ROUND(CAST((COUNT(sp.USN) * 100.0) / c.Exam_Capacity AS NUMERIC), 2) AS Occupancy_Percentage
            FROM Classroom c
            LEFT JOIN Seating_Plan sp ON c.Room_No = sp.Room_No AND sp.Exam_ID = %s
            GROUP BY c.Room_No, c.Exam_Capacity
            ORDER BY c.Room_No ASC;
            """,
            (exam_id,)
        )
        rows = cursor.fetchall()
        result = [
            {
                "room_no": r[0],
                "exam_capacity": r[1],
                "allocated_students": r[2],
                "empty_seats_left": r[3],
                "occupancy_percentage": float(r[4]) if r[4] is not None else 0.0
            }
            for r in rows
        ]
        return {
            "exam_id": exam_id,
            "classrooms_stat": result
        }


@app.get("/api/query/4-unallocated-students/{exam_id}/{semester}/{branch}")
def query_4_unallocated_students(exam_id: int, semester: int, branch: str):
    """
    Query 4: Subquery with NOT IN.
    Finds all eligible students in a specific semester who were missed by the seating allocation.
    """
    clean_branch = branch.strip().upper()
    with get_db_cursor() as cursor:
        cursor.execute(
            """
            SELECT 
                s.USN,
                s.Name,
                s.Branch,
                s.Semester
            FROM Student s
            WHERE s.Semester = %s 
              AND UPPER(s.Branch) = %s
              AND s.USN NOT IN (
                  SELECT sp.USN 
                  FROM Seating_Plan sp 
                  WHERE sp.Exam_ID = %s
              )
            ORDER BY s.USN ASC;
            """,
            (semester, clean_branch, exam_id)
        )
        rows = cursor.fetchall()
        missed = [
            {"usn": r[0], "name": r[1], "branch": r[2], "semester": r[3]}
            for r in rows
        ]
        return {
            "exam_id": exam_id,
            "semester": semester,
            "branch": clean_branch,
            "unallocated_count": len(missed),
            "unallocated_students": missed
        }


@app.get("/api/query/5-integrity-check")
def query_5_integrity_check():
    """
    Query 5: Data Integrity Check using GROUP BY and HAVING.
    Proves mathematically that no faculty member has been double-booked for the same Date and Time_Slot.
    """
    with get_db_cursor() as cursor:
        cursor.execute(
            """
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
            """
        )
        conflicts = cursor.fetchall()
        is_safe = len(conflicts) == 0
        return {
            "integrity_verified": is_safe,
            "conflict_count": len(conflicts),
            "status": "PASS: No double-booking detected! All faculty assignments satisfy time-space constraints." if is_safe else "FAIL: Conflicts detected!",
            "conflicts": [
                {
                    "faculty_id": c[0],
                    "faculty_name": c[1],
                    "exam_date": str(c[2]),
                    "time_slot": c[3],
                    "count": c[4],
                    "rooms": c[5]
                }
                for c in conflicts
            ]
        }


# ==============================================================================
# 3. HELPER LOOKUP APIS FOR UI DROPDOWNS & METRICS
# ==============================================================================

@app.get("/api/health")
def health_check():
    return {"status": "ok", "engine": get_db_engine()}

@app.get("/api/exams")
def list_exams():
    with get_db_cursor() as cursor:
        cursor.execute("SELECT Exam_ID, Course_Code, Exam_Type, Exam_Date, Time_Slot FROM Exam_Session ORDER BY Exam_ID ASC;")
        return [
            {
                "exam_id": r[0],
                "course_code": r[1],
                "exam_type": r[2],
                "exam_date": str(r[3]),
                "time_slot": r[4]
            }
            for r in cursor.fetchall()
        ]


@app.get("/api/branches")
def list_branches():
    """Returns distinct semesters and branches with student counts for UI dropdowns."""
    with get_db_cursor() as cursor:
        cursor.execute(
            """
            SELECT Semester, UPPER(Branch) AS Branch, COUNT(*) AS Student_Count
            FROM Student
            GROUP BY Semester, UPPER(Branch)
            ORDER BY Semester ASC, Branch ASC;
            """
        )
        return [
            {"semester": r[0], "branch": r[1], "student_count": r[2]}
            for r in cursor.fetchall()
        ]

def _parse_column_benches(num_rows: int, num_cols: int, raw_json: Optional[str]) -> List[int]:
    if raw_json:
        try:
            parsed = json.loads(raw_json)
            if isinstance(parsed, list) and len(parsed) == num_cols:
                return [max(1, min(30, int(x))) for x in parsed]
        except Exception:
            pass
    return [num_rows] * num_cols


@app.get("/api/classrooms")
def list_classrooms():
    with get_db_cursor() as cursor:
        cursor.execute(
            "SELECT Room_No, Num_Rows, Benches_Per_Row, Bench_Capacity, Exam_Capacity, Column_Benches_Json FROM Classroom ORDER BY Room_No ASC;"
        )
        result = []
        for r in cursor.fetchall():
            col_benches = _parse_column_benches(r[1], r[2], r[5])
            result.append({
                "room_no": r[0],
                "num_rows": r[1],
                "benches_per_row": r[2],
                "num_columns": r[2],
                "benches_per_column": r[1],
                "bench_capacity": r[3],
                "column_benches": col_benches,
                "total_benches": sum(col_benches),
                "exam_capacity": r[4],
            })
        return result


@app.put("/api/classrooms/{room_no}/layout")
def update_classroom_layout(room_no: str, layout: ClassroomLayoutUpdate):
    """Updates a classroom's column count, per-column bench counts (supporting extra benches), and bench capacity."""
    clean_room = room_no.strip().upper()
    col_benches = (
        [max(1, min(30, int(x))) for x in layout.column_benches[: layout.benches_per_row]]
        if layout.column_benches
        else [layout.num_rows] * layout.benches_per_row
    )
    while len(col_benches) < layout.benches_per_row:
        col_benches.append(layout.num_rows)
    max_benches_in_col = max(col_benches)
    new_capacity = sum(col_benches) * layout.bench_capacity
    col_json = json.dumps(col_benches)

    with get_db_cursor(commit=True) as cursor:
        cursor.execute("SELECT Room_No FROM Classroom WHERE UPPER(Room_No) = %s;", (clean_room,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail=f"Classroom '{clean_room}' not found.")
        cursor.execute(
            """
            UPDATE Classroom
            SET Num_Rows = %s, Benches_Per_Row = %s, Bench_Capacity = %s, Column_Benches_Json = %s, Exam_Capacity = %s
            WHERE UPPER(Room_No) = %s;
            """,
            (max_benches_in_col, layout.benches_per_row, layout.bench_capacity, col_json, new_capacity, clean_room)
        )
    return {
        "status": "success",
        "room_no": clean_room,
        "num_rows": max_benches_in_col,
        "benches_per_row": layout.benches_per_row,
        "num_columns": layout.benches_per_row,
        "benches_per_column": layout.num_rows,
        "bench_capacity": layout.bench_capacity,
        "column_benches": col_benches,
        "total_benches": sum(col_benches),
        "exam_capacity": new_capacity,
    }


@app.post("/api/classrooms")
def create_classroom(room: ClassroomCreate):
    """Creates a new classroom with column-wise bench geometry."""
    clean_room = room.room_no.strip().upper()
    if not clean_room:
        raise HTTPException(status_code=400, detail="Room_No cannot be empty.")
    col_benches = (
        [max(1, min(30, int(x))) for x in room.column_benches[: room.benches_per_row]]
        if room.column_benches
        else [room.num_rows] * room.benches_per_row
    )
    while len(col_benches) < room.benches_per_row:
        col_benches.append(room.num_rows)
    max_benches_in_col = max(col_benches)
    new_capacity = sum(col_benches) * room.bench_capacity
    col_json = json.dumps(col_benches)

    with get_db_cursor(commit=True) as cursor:
        cursor.execute("SELECT Room_No FROM Classroom WHERE UPPER(Room_No) = %s;", (clean_room,))
        if cursor.fetchone():
            raise HTTPException(status_code=409, detail=f"Classroom '{clean_room}' already exists.")
        cursor.execute(
            """
            INSERT INTO Classroom (Room_No, Num_Rows, Benches_Per_Row, Bench_Capacity, Column_Benches_Json, Exam_Capacity)
            VALUES (%s, %s, %s, %s, %s, %s);
            """,
            (clean_room, max_benches_in_col, room.benches_per_row, room.bench_capacity, col_json, new_capacity)
        )
    return {
        "status": "success",
        "room_no": clean_room,
        "num_rows": max_benches_in_col,
        "benches_per_row": room.benches_per_row,
        "num_columns": room.benches_per_row,
        "bench_capacity": room.bench_capacity,
        "column_benches": col_benches,
        "total_benches": sum(col_benches),
        "exam_capacity": new_capacity,
    }


@app.delete("/api/classrooms/{room_no}")
def delete_classroom(room_no: str):
    """Deletes a classroom and its cascading records."""
    clean_room = room_no.strip().upper()
    with get_db_cursor(commit=True) as cursor:
        cursor.execute("SELECT Room_No FROM Classroom WHERE UPPER(Room_No) = %s;", (clean_room,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail=f"Classroom '{clean_room}' not found.")
        cursor.execute("DELETE FROM Classroom WHERE UPPER(Room_No) = %s;", (clean_room,))
    return {"status": "success", "message": f"Deleted classroom {clean_room}."}


@app.get("/api/classrooms/{room_no}/template")
def get_room_template(room_no: str):
    """Returns the saved custom seat-level branch template for a classroom."""
    clean_room = room_no.strip().upper()
    with get_db_cursor() as cursor:
        cursor.execute("SELECT Room_No FROM Classroom WHERE UPPER(Room_No) = %s;", (clean_room,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail=f"Classroom '{clean_room}' not found.")
        cursor.execute(
            """
            SELECT Row_No, Bench_No, Bench_Position, Assigned_Branch
            FROM Room_Seat_Template
            WHERE UPPER(Room_No) = %s
            ORDER BY Row_No ASC, Bench_No ASC, Bench_Position ASC;
            """,
            (clean_room,)
        )
        slots = [
            {
                "row_no": r[0],
                "bench_no": r[1],
                "bench_position": r[2],
                "assigned_branch": r[3],
            }
            for r in cursor.fetchall()
        ]
    return {"room_no": clean_room, "slots": slots}


@app.put("/api/classrooms/{room_no}/template")
def save_room_template(room_no: str, payload: RoomTemplateUpdate):
    """Persists the admin's custom drag-and-drop branch arrangement for a classroom."""
    clean_room = room_no.strip().upper()
    with get_db_cursor(commit=True) as cursor:
        cursor.execute(
            "SELECT Room_No, Num_Rows, Benches_Per_Row, Bench_Capacity FROM Classroom WHERE UPPER(Room_No) = %s;",
            (clean_room,)
        )
        room = cursor.fetchone()
        if not room:
            raise HTTPException(status_code=404, detail=f"Classroom '{clean_room}' not found.")
        actual_room_no, max_rows, max_benches, max_cap = room

        cursor.execute("DELETE FROM Room_Seat_Template WHERE UPPER(Room_No) = %s;", (clean_room,))
        rows_to_insert = []
        for s in payload.slots:
            if s.row_no > max_rows or s.bench_no > max_benches or s.bench_position > max_cap:
                continue
            branch = s.assigned_branch.strip().upper() if s.assigned_branch and s.assigned_branch.strip() else None
            if branch:
                rows_to_insert.append((actual_room_no, s.row_no, s.bench_no, s.bench_position, branch))

        if rows_to_insert:
            cursor.executemany(
                """
                INSERT INTO Room_Seat_Template (Room_No, Row_No, Bench_No, Bench_Position, Assigned_Branch)
                VALUES (%s, %s, %s, %s, %s);
                """,
                rows_to_insert
            )

    return {
        "status": "success",
        "room_no": actual_room_no,
        "saved_slots_count": len(rows_to_insert),
    }


@app.post("/api/allocate-custom-bench-seating")
def allocate_custom_bench_seating(req: CustomBenchAllocationRequest):
    """
    Allocates students into Seating_Plan for a specific classroom using the admin's
    custom seat-by-seat branch arrangement (either passed in `slots` or loaded from Room_Seat_Template).
    """
    clean_room = req.room_no.strip().upper()
    with get_db_cursor(commit=True) as cursor:
        cursor.execute(
            "SELECT Exam_ID, Course_Code, Exam_Date, Time_Slot FROM Exam_Session WHERE Exam_ID = %s;",
            (req.exam_id,)
        )
        exam = cursor.fetchone()
        if not exam:
            raise HTTPException(status_code=404, detail=f"Exam with ID {req.exam_id} not found.")

        cursor.execute(
            "SELECT Room_No, Num_Rows, Benches_Per_Row, Bench_Capacity FROM Classroom WHERE UPPER(Room_No) = %s;",
            (clean_room,)
        )
        room = cursor.fetchone()
        if not room:
            raise HTTPException(status_code=404, detail=f"Classroom '{clean_room}' not found.")
        actual_room_no, max_rows, max_benches, max_cap = room

        # Check concurrent exam room conflict
        cursor.execute(
            """
            SELECT DISTINCT sp.Exam_ID
            FROM Seating_Plan sp
            JOIN Exam_Session es ON sp.Exam_ID = es.Exam_ID
            WHERE UPPER(sp.Room_No) = %s AND es.Exam_Date = %s AND es.Time_Slot = %s AND sp.Exam_ID <> %s
            LIMIT 1;
            """,
            (clean_room, exam[2], exam[3], req.exam_id)
        )
        conflict = cursor.fetchone()
        if conflict:
            raise HTTPException(
                status_code=400,
                detail=f"Room {actual_room_no} is already booked by Exam ID {conflict[0]} on {exam[2]} ({exam[3]})."
            )

        if req.slots is not None:
            raw_slots = [
                (s.row_no, s.bench_no, s.bench_position, s.assigned_branch.strip().upper() if s.assigned_branch and s.assigned_branch.strip() else None)
                for s in req.slots
                if s.row_no <= max_rows and s.bench_no <= max_benches and s.bench_position <= max_cap
            ]
        else:
            cursor.execute(
                """
                SELECT Row_No, Bench_No, Bench_Position, Assigned_Branch
                FROM Room_Seat_Template
                WHERE UPPER(Room_No) = %s
                ORDER BY Row_No ASC, Bench_No ASC, Bench_Position ASC;
                """,
                (clean_room,)
            )
            raw_slots = cursor.fetchall()

        active_slots = [s for s in raw_slots if s[3]]
        active_slots.sort(key=lambda x: (x[0], x[1], x[2]))
        if not active_slots:
            raise HTTPException(status_code=400, detail="No branch seats assigned in this custom layout.")

        # Clear only this room's existing seating for this exam so other rooms stay intact
        cursor.execute(
            "DELETE FROM Seating_Plan WHERE Exam_ID = %s AND UPPER(Room_No) = %s;",
            (req.exam_id, clean_room)
        )

        # Fetch unallocated students in this semester grouped by branch
        branches_needed = sorted({s[3] for s in active_slots})
        students_by_branch = {}
        for br in branches_needed:
            cursor.execute(
                """
                SELECT USN, Name FROM Student
                WHERE Semester = %s AND UPPER(Branch) = %s
                  AND USN NOT IN (SELECT USN FROM Seating_Plan WHERE Exam_ID = %s)
                ORDER BY USN ASC;
                """,
                (req.semester, br, req.exam_id)
            )
            students_by_branch[br] = cursor.fetchall()

        branch_idx = {br: 0 for br in branches_needed}
        allocations = []
        seat_counter = 1
        assigned_counts = {br: 0 for br in branches_needed}

        for row_no, bench_no, bench_pos, br in active_slots:
            idx = branch_idx[br]
            if idx < len(students_by_branch[br]):
                usn = students_by_branch[br][idx][0]
                allocations.append((req.exam_id, usn, actual_room_no, seat_counter, row_no, bench_no, bench_pos))
                branch_idx[br] += 1
                assigned_counts[br] += 1
                seat_counter += 1

        if not allocations:
            raise HTTPException(
                status_code=400,
                detail=f"No unallocated Semester {req.semester} students available for branches: {', '.join(branches_needed)}."
            )

        cursor.executemany(
            """
            INSERT INTO Seating_Plan (Exam_ID, USN, Room_No, Seat_No, Row_No, Bench_No, Bench_Position)
            VALUES (%s, %s, %s, %s, %s, %s, %s);
            """,
            allocations
        )

    return {
        "status": "success",
        "message": f"Allocated {len(allocations)} students in {actual_room_no} using custom bench plan.",
        "exam_id": req.exam_id,
        "room_no": actual_room_no,
        "course_code": exam[1],
        "total_students_allocated": len(allocations),
        "branch_counts": assigned_counts,
    }


@app.post("/api/smart-plan")
def smart_ai_seat_plan(req: SmartPlanRequest):
    """
    Smart Constraint-Based AI Seat Planner:
    1. Finds or creates Exam_Session for (course_code, exam_type, exam_date, time_slot).
    2. Selects up to `num_classrooms` available rooms (no concurrent time-slot conflict).
    3. Optimizes bench size (3-seater with middle gap if anti-cheating fits, else 2-seater / 3-seater full)
       and computes minimum rows_to_seat per room.
    4. Allocates students into Seating_Plan & conflict-free invigilators into Invigilation.
    """
    course_code = req.course_code.strip().upper()
    exam_type = req.exam_type.strip()
    branch_a = req.branch_a.strip().upper()
    branch_b = req.branch_b.strip().upper() if req.branch_b and req.branch_b.strip() else None
    if branch_b == branch_a:
        branch_b = None

    with get_db_cursor(commit=True) as cursor:
        # 1. Find or create Exam_Session
        cursor.execute(
            """
            SELECT Exam_ID FROM Exam_Session
            WHERE UPPER(Course_Code) = %s AND Exam_Type = %s AND Exam_Date = %s AND Time_Slot = %s
            LIMIT 1;
            """,
            (course_code, exam_type, req.exam_date, req.time_slot)
        )
        existing_exam = cursor.fetchone()
        if existing_exam:
            exam_id = existing_exam[0]
            exam_created = False
        else:
            cursor.execute(
                """
                INSERT INTO Exam_Session (Course_Code, Exam_Type, Exam_Date, Time_Slot)
                VALUES (%s, %s, %s, %s);
                """,
                (course_code, exam_type, req.exam_date, req.time_slot)
            )
            cursor.execute(
                """
                SELECT Exam_ID FROM Exam_Session
                WHERE UPPER(Course_Code) = %s AND Exam_Type = %s AND Exam_Date = %s AND Time_Slot = %s
                ORDER BY Exam_ID DESC LIMIT 1;
                """,
                (course_code, exam_type, req.exam_date, req.time_slot)
            )
            exam_id = cursor.fetchone()[0]
            exam_created = True

        # 2. Fetch eligible students (supports department_counts or branch_a/branch_b)
        dept_queues = []  # list of (dept_name, list_of_usns)
        if req.department_counts:
            for dept, cnt in req.department_counts.items():
                if cnt and cnt > 0:
                    clean_dept = dept.strip().upper()
                    cursor.execute(
                        "SELECT USN, Name FROM Student WHERE Semester = %s AND UPPER(Branch) = %s ORDER BY USN ASC;",
                        (req.semester, clean_dept)
                    )
                    rows_d = [r[0] for r in cursor.fetchall()[:cnt]]
                    if rows_d:
                        dept_queues.append([clean_dept, rows_d, 0])
        else:
            cursor.execute(
                "SELECT USN, Name FROM Student WHERE Semester = %s AND UPPER(Branch) = %s ORDER BY USN ASC;",
                (req.semester, branch_a)
            )
            list_a = [r[0] for r in cursor.fetchall()]
            list_b = []
            if branch_b:
                cursor.execute(
                    "SELECT USN, Name FROM Student WHERE Semester = %s AND UPPER(Branch) = %s ORDER BY USN ASC;",
                    (req.semester, branch_b)
                )
                list_b = [r[0] for r in cursor.fetchall()]

            if req.student_limit:
                if branch_b:
                    half = (req.student_limit + 1) // 2
                    list_a = list_a[:half]
                    list_b = list_b[: max(0, req.student_limit - len(list_a))]
                else:
                    list_a = list_a[: req.student_limit]

            if list_a:
                dept_queues.append([branch_a, list_a, 0])
            if list_b:
                dept_queues.append([branch_b, list_b, 0])

        total_students = sum(len(q[1]) for q in dept_queues)
        if total_students == 0:
            raise HTTPException(status_code=404, detail=f"No eligible students found for Semester {req.semester}.")

        # 3. Fetch available classrooms (no concurrent exam conflict)
        cursor.execute(
            """
            SELECT c.Room_No, c.Num_Rows, c.Benches_Per_Row, c.Bench_Capacity, c.Exam_Capacity, c.Column_Benches_Json
            FROM Classroom c
            WHERE c.Room_No NOT IN (
                SELECT DISTINCT sp.Room_No
                FROM Seating_Plan sp
                JOIN Exam_Session es ON sp.Exam_ID = es.Exam_ID
                WHERE es.Exam_Date = %s AND es.Time_Slot = %s AND sp.Exam_ID <> %s
            )
            ORDER BY c.Exam_Capacity ASC, c.Room_No ASC;
            """,
            (req.exam_date, req.time_slot, exam_id)
        )
        available_rooms = cursor.fetchall()
        if not available_rooms:
            raise HTTPException(status_code=400, detail="No conflict-free classrooms available for that date and time slot.")

        if req.room_nos:
            wanted = [r.strip().upper() for r in req.room_nos if r.strip()]
            avail_map = {r[0].upper(): r for r in available_rooms}
            missing_or_busy = [r for r in wanted if r not in avail_map]
            if missing_or_busy:
                raise HTTPException(
                    status_code=400,
                    detail=f"Selected classroom(s) unavailable or already booked on {req.exam_date} ({req.time_slot}): {', '.join(missing_or_busy)}."
                )
            selected_rooms = [avail_map[r] for r in wanted]
        else:
            selected_rooms = available_rooms[: req.num_classrooms]

        def room_col_benches(r):
            cb = _parse_column_benches(r[1], r[2], r[5])
            if req.benches_per_room:
                # Cap total benches in this room to req.benches_per_room column-wise
                rem = req.benches_per_room
                capped = []
                for c_cnt in cb:
                    take = min(c_cnt, rem)
                    if take > 0:
                        capped.append(take)
                        rem -= take
                return capped if capped else [0]
            return cb

        total_benches = sum(sum(room_col_benches(r)) for r in selected_rooms)
        is_multi_dept = len(dept_queues) >= 2

        if is_multi_dept and len(dept_queues) == 2 and req.prefer_anti_cheating and total_benches * 2 >= total_students:
            chosen_bench_cap = 3
            strategy_note = "Column-Wise 3-Seater Anti-Cheating (Dept A Left, Middle Gap, Dept B Right)"
        elif total_benches * 2 >= total_students:
            chosen_bench_cap = 2
            strategy_note = "Column-Wise 2-Seater Balanced Mode"
        elif total_benches * 3 >= total_students:
            chosen_bench_cap = 3
            strategy_note = "Column-Wise 3-Seater Full-Capacity Mode"
        else:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Cannot fit {total_students} students into {len(selected_rooms)} classroom(s) "
                    f"({total_benches} benches, max {total_benches * 3} seats). Increase classrooms or benches."
                )
            )

        # Clear existing seating & invigilation for this exam
        cursor.execute("DELETE FROM Seating_Plan WHERE Exam_ID = %s;", (exam_id,))
        cursor.execute("DELETE FROM Invigilation WHERE Exam_ID = %s;", (exam_id,))

        allocations = []
        rooms_summary = []

        def remaining_students():
            return sum(len(q[1]) - q[2] for q in dept_queues)

        for r_row in selected_rooms:
            if remaining_students() == 0:
                break
            room_no = r_row[0]
            col_benches = room_col_benches(r_row)
            seat_counter = 1
            assigned_in_room = 0
            cols_used = 0

            # Pure COLUMN-WISE allocation: Col 1 (Bench 1..N1), then Col 2 (Bench 1..N2), etc.
            for col_no, num_benches_in_col in enumerate(col_benches, start=1):
                if remaining_students() == 0:
                    break
                if num_benches_in_col <= 0:
                    continue
                cols_used = col_no
                for bench_no in range(1, num_benches_in_col + 1):
                    if remaining_students() == 0:
                        break
                    if len(dept_queues) >= 2:
                        # Pair departments across bench positions
                        positions = [1, 3] if (len(dept_queues) == 2 and chosen_bench_cap == 3) else list(range(1, chosen_bench_cap + 1))
                        for p_idx, pos in enumerate(positions):
                            # Pick department at p_idx % len(dept_queues), or fallback to any dept with remaining students
                            q = dept_queues[p_idx % len(dept_queues)]
                            if q[2] >= len(q[1]):
                                avail_q = [x for x in dept_queues if x[2] < len(x[1])]
                                if not avail_q:
                                    break
                                q = avail_q[0]
                            usn = q[1][q[2]]
                            q[2] += 1
                            # Store bench_no in Row_No and col_no in Bench_No
                            allocations.append((exam_id, usn, room_no, seat_counter, bench_no, col_no, pos))
                            seat_counter += 1
                            assigned_in_room += 1
                    else:
                        q = dept_queues[0]
                        for pos in range(1, chosen_bench_cap + 1):
                            if q[2] >= len(q[1]):
                                break
                            usn = q[1][q[2]]
                            q[2] += 1
                            allocations.append((exam_id, usn, room_no, seat_counter, bench_no, col_no, pos))
                            seat_counter += 1
                            assigned_in_room += 1

            if assigned_in_room > 0:
                rooms_summary.append({
                    "room_no": room_no,
                    "cols_used": cols_used,
                    "num_columns": len(col_benches),
                    "column_benches": col_benches,
                    "bench_capacity": chosen_bench_cap,
                    "assigned_seats": assigned_in_room,
                })

        if remaining_students() > 0:
            raise HTTPException(
                status_code=400,
                detail="Insufficient capacity across selected rooms. Increase classrooms or benches."
            )

        cursor.executemany(
            """
            INSERT INTO Seating_Plan (Exam_ID, USN, Room_No, Seat_No, Row_No, Bench_No, Bench_Position)
            VALUES (%s, %s, %s, %s, %s, %s, %s);
            """,
            allocations
        )

        # 4. Auto-assign conflict-free invigilators
        cursor.execute(
            """
            SELECT f.Faculty_ID, f.Name, f.Department
            FROM Faculty f
            WHERE f.Faculty_ID NOT IN (
                SELECT inv.Faculty_ID
                FROM Invigilation inv
                JOIN Exam_Session es ON inv.Exam_ID = es.Exam_ID
                WHERE es.Exam_Date = %s AND es.Time_Slot = %s
            )
            ORDER BY f.Faculty_ID ASC;
            """,
            (req.exam_date, req.time_slot)
        )
        free_faculty = cursor.fetchall()
        invig_assigned = []
        if len(free_faculty) >= len(rooms_summary):
            invig_rows = []
            for i, rm in enumerate(rooms_summary):
                f_id, f_name, f_dept = free_faculty[i]
                invig_rows.append((exam_id, rm["room_no"], f_id))
                invig_assigned.append({"room_no": rm["room_no"], "faculty_id": f_id, "faculty_name": f_name})
            cursor.executemany(
                "INSERT INTO Invigilation (Exam_ID, Room_No, Faculty_ID) VALUES (%s, %s, %s);",
                invig_rows
            )

    return {
        "status": "success",
        "exam_id": exam_id,
        "exam_created": exam_created,
        "course_code": course_code,
        "exam_type": exam_type,
        "exam_date": req.exam_date,
        "time_slot": req.time_slot,
        "strategy": strategy_note,
        "bench_capacity_used": chosen_bench_cap,
        "total_students_allocated": len(allocations),
        "rooms_used": rooms_summary,
        "invigilators": invig_assigned,
    }


@app.post("/api/seating/swap")
def swap_student_seats(req: SeatSwapRequest):
    """
    Allows a teacher to edit an AI-generated (or any) seating plan by swapping two seats
    or moving a student to an empty bench position inside the same classroom.
    """
    clean_room = req.room_no.strip().upper()
    a = req.seat_a
    b = req.seat_b
    if (a.row_no, a.bench_no, a.bench_position) == (b.row_no, b.bench_no, b.bench_position):
        return {"status": "noop", "message": "Same seat selected."}

    with get_db_cursor(commit=True) as cursor:
        cursor.execute(
            """
            SELECT Allocation_ID, USN, Seat_No
            FROM Seating_Plan
            WHERE Exam_ID = %s AND UPPER(Room_No) = %s AND Row_No = %s AND Bench_No = %s AND Bench_Position = %s;
            """,
            (req.exam_id, clean_room, a.row_no, a.bench_no, a.bench_position)
        )
        row_a = cursor.fetchone()

        cursor.execute(
            """
            SELECT Allocation_ID, USN, Seat_No
            FROM Seating_Plan
            WHERE Exam_ID = %s AND UPPER(Room_No) = %s AND Row_No = %s AND Bench_No = %s AND Bench_Position = %s;
            """,
            (req.exam_id, clean_room, b.row_no, b.bench_no, b.bench_position)
        )
        row_b = cursor.fetchone()

        if not row_a and not row_b:
            raise HTTPException(status_code=400, detail="Both selected seats are empty.")

        if row_a and row_b:
            # Swap USNs via temporary delete + re-insert inside transaction to satisfy unique constraints
            cursor.execute("DELETE FROM Seating_Plan WHERE Allocation_ID IN (%s, %s);", (row_a[0], row_b[0]))
            cursor.executemany(
                """
                INSERT INTO Seating_Plan (Exam_ID, USN, Room_No, Seat_No, Row_No, Bench_No, Bench_Position)
                VALUES (%s, %s, %s, %s, %s, %s, %s);
                """,
                [
                    (req.exam_id, row_b[1], clean_room, row_a[2], a.row_no, a.bench_no, a.bench_position),
                    (req.exam_id, row_a[1], clean_room, row_b[2], b.row_no, b.bench_no, b.bench_position),
                ]
            )
            msg = f"Swapped {row_a[1]} and {row_b[1]} in {clean_room}."
        elif row_a:
            cursor.execute(
                """
                UPDATE Seating_Plan
                SET Row_No = %s, Bench_No = %s, Bench_Position = %s
                WHERE Allocation_ID = %s;
                """,
                (b.row_no, b.bench_no, b.bench_position, row_a[0])
            )
            msg = f"Moved {row_a[1]} to Row {b.row_no}, Bench {b.bench_no}, Pos {b.bench_position}."
        else:
            cursor.execute(
                """
                UPDATE Seating_Plan
                SET Row_No = %s, Bench_No = %s, Bench_Position = %s
                WHERE Allocation_ID = %s;
                """,
                (a.row_no, a.bench_no, a.bench_position, row_b[0])
            )
            msg = f"Moved {row_b[1]} to Row {a.row_no}, Bench {a.bench_no}, Pos {a.bench_position}."

    return {"status": "success", "message": msg}

@app.get("/api/faculty")
def list_faculty():
    with get_db_cursor() as cursor:
        cursor.execute("SELECT Faculty_ID, Name, Department FROM Faculty ORDER BY Faculty_ID ASC;")
        return [{"faculty_id": r[0], "name": r[1], "department": r[2]} for r in cursor.fetchall()]

@app.post("/api/reset-exam/{exam_id}")
def reset_exam_allocations(exam_id: int):
    """Clears both seating allocations and invigilator duties for a specific exam for demo testing."""
    with get_db_cursor(commit=True) as cursor:
        cursor.execute("DELETE FROM Seating_Plan WHERE Exam_ID = %s;", (exam_id,))
        cursor.execute("DELETE FROM Invigilation WHERE Exam_ID = %s;", (exam_id,))
    return {"status": "success", "message": f"Cleared all allocations for Exam ID {exam_id}."}
