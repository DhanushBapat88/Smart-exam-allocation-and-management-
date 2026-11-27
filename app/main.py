import os
from datetime import date
from typing import List, Optional
from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from .database import get_db_cursor, init_db_pool, get_db_engine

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

        # Step 2: Fetch all classrooms ordered by capacity
        cursor.execute("SELECT Room_No, Exam_Capacity FROM Classroom ORDER BY Exam_Capacity ASC, Room_No ASC;")
        classrooms = cursor.fetchall()
        if not classrooms:
            raise HTTPException(status_code=400, detail="No classrooms found in the database.")

        total_capacity = sum(c[1] for c in classrooms)
        total_students = len(students)
        if total_students > total_capacity:
            raise HTTPException(
                status_code=400, 
                detail=f"Insufficient exam capacity! Required: {total_students} seats, Total Available: {total_capacity} seats."
            )

        # Clear existing seating plan for this exam to allow re-allocation without unique constraint collision
        cursor.execute("DELETE FROM Seating_Plan WHERE Exam_ID = %s;", (exam_id,))

        # Step 3: Sequential allocation loop
        allocations = []  # list of tuples: (exam_id, usn, room_no, seat_no)
        student_idx = 0
        rooms_used_summary = []

        for room_no, capacity in classrooms:
            if student_idx >= total_students:
                break

            seats_assigned_in_room = 0
            for seat_no in range(1, capacity + 1):
                if student_idx >= total_students:
                    break
                usn = students[student_idx][0]
                allocations.append((exam_id, usn, room_no, seat_no))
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
            INSERT INTO Seating_Plan (Exam_ID, USN, Room_No, Seat_No)
            VALUES (%s, %s, %s, %s);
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
                "invigilator_name": r[11]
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
def get_door_display(room_no: str, exam_date: str, time_slot: str):
    """
    Returns the current Exam, Course Code, Invigilator Name, and a full sorted list
    of all assigned USNs and Seat Numbers for that room. Ideal for digital door boards.
    """
    clean_room = room_no.strip().upper()

    with get_db_cursor() as cursor:
        # 1. Fetch Exam & Invigilator header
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
                COALESCE(f.Name, 'Not Assigned Yet') AS Invigilator_Name,
                COALESCE(f.Department, 'N/A') AS Invigilator_Department
            FROM Classroom c
            JOIN Exam_Session e ON e.Exam_Date = %s AND e.Time_Slot = %s
            LEFT JOIN Invigilation inv ON inv.Exam_ID = e.Exam_ID AND inv.Room_No = c.Room_No
            LEFT JOIN Faculty f ON inv.Faculty_ID = f.Faculty_ID
            WHERE UPPER(c.Room_No) = %s;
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
                s.Semester
            FROM Seating_Plan sp
            JOIN Student s ON sp.USN = s.USN
            WHERE sp.Exam_ID = %s AND UPPER(sp.Room_No) = %s
            ORDER BY sp.Seat_No ASC;
            """,
            (exam_id, clean_room)
        )
        students = [
            {
                "seat_no": row[0],
                "usn": row[1],
                "name": row[2],
                "branch": row[3],
                "semester": row[4]
            }
            for row in cursor.fetchall()
        ]

        return {
            "room_no": header[5],
            "exam_capacity": header[6],
            "exam_id": header[0],
            "course_code": header[1],
            "exam_type": header[2],
            "exam_date": str(header[3]),
            "time_slot": header[4],
            "invigilator_name": header[7],
            "invigilator_department": header[8],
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

@app.get("/api/classrooms")
def list_classrooms():
    with get_db_cursor() as cursor:
        cursor.execute("SELECT Room_No, Exam_Capacity FROM Classroom ORDER BY Room_No ASC;")
        return [{"room_no": r[0], "exam_capacity": r[1]} for r in cursor.fetchall()]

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
