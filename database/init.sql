-- ==============================================================================
-- SMART EXAM ALLOCATION & SEATING SYSTEM
-- Database Initialization Script (PostgreSQL DDL)
-- 6 Core Entities + Constraints + Mock Data + 5 Demonstration Queries
-- ==============================================================================

-- Drop tables if they already exist (in reverse dependency order)
DROP TABLE IF EXISTS Room_Seat_Template CASCADE;
DROP TABLE IF EXISTS Invigilation CASCADE;
DROP TABLE IF EXISTS Seating_Plan CASCADE;
DROP TABLE IF EXISTS Exam_Session CASCADE;
DROP TABLE IF EXISTS Classroom CASCADE;
DROP TABLE IF EXISTS Faculty CASCADE;
DROP TABLE IF EXISTS Student CASCADE;

-- ==============================================================================
-- 1. DDL: CORE ENTITIES & CONSTRAINTS (STRICTLY 6 TABLES)
-- ==============================================================================

-- 1. Student Table
CREATE TABLE Student (
    USN VARCHAR(20) PRIMARY KEY,
    Name VARCHAR(100) NOT NULL,
    Branch VARCHAR(50) NOT NULL,
    Semester INT NOT NULL CHECK (Semester >= 1 AND Semester <= 8)
);

-- 2. Faculty Table
CREATE TABLE Faculty (
    Faculty_ID VARCHAR(20) PRIMARY KEY,
    Name VARCHAR(100) NOT NULL,
    Department VARCHAR(50) NOT NULL
);

-- 3. Classroom Table (Includes physical column-wise bench layout geometry)
CREATE TABLE Classroom (
    Room_No VARCHAR(20) PRIMARY KEY,
    Num_Rows INT NOT NULL DEFAULT 5 CHECK (Num_Rows > 0),
    Benches_Per_Row INT NOT NULL DEFAULT 3 CHECK (Benches_Per_Row > 0),
    Bench_Capacity INT NOT NULL DEFAULT 2 CHECK (Bench_Capacity IN (2, 3)),
    Column_Benches_Json TEXT,
    Exam_Capacity INT NOT NULL CHECK (Exam_Capacity > 0)
);

-- 4. Exam_Session Table
CREATE TABLE Exam_Session (
    Exam_ID SERIAL PRIMARY KEY,
    Course_Code VARCHAR(20) NOT NULL,
    Exam_Type VARCHAR(50) NOT NULL,
    Exam_Date DATE NOT NULL,
    Time_Slot VARCHAR(50) NOT NULL
);

-- 5. Seating_Plan Table (Includes physical Row, Bench, and Position coordinates)
CREATE TABLE Seating_Plan (
    Allocation_ID SERIAL PRIMARY KEY,
    Exam_ID INT NOT NULL REFERENCES Exam_Session(Exam_ID) ON DELETE CASCADE,
    USN VARCHAR(20) NOT NULL REFERENCES Student(USN) ON DELETE CASCADE,
    Room_No VARCHAR(20) NOT NULL REFERENCES Classroom(Room_No) ON DELETE CASCADE,
    Seat_No INT NOT NULL CHECK (Seat_No > 0),
    Row_No INT NOT NULL DEFAULT 1 CHECK (Row_No > 0),
    Bench_No INT NOT NULL DEFAULT 1 CHECK (Bench_No > 0),
    Bench_Position INT NOT NULL DEFAULT 1 CHECK (Bench_Position BETWEEN 1 AND 3),
    -- Constraint: A student can only have one seat per exam
    CONSTRAINT uq_exam_student UNIQUE (Exam_ID, USN),
    -- Constraint: Two students cannot occupy the same physical spot on a bench
    CONSTRAINT uq_exam_room_bench_pos UNIQUE (Exam_ID, Room_No, Row_No, Bench_No, Bench_Position)
);

-- 6. Invigilation Table
CREATE TABLE Invigilation (
    Duty_ID SERIAL PRIMARY KEY,
    Exam_ID INT NOT NULL REFERENCES Exam_Session(Exam_ID) ON DELETE CASCADE,
    Room_No VARCHAR(20) NOT NULL REFERENCES Classroom(Room_No) ON DELETE CASCADE,
    Faculty_ID VARCHAR(20) NOT NULL REFERENCES Faculty(Faculty_ID) ON DELETE CASCADE,
    -- Constraint: Prevents double-booking a teacher for the same exam
    CONSTRAINT uq_exam_faculty UNIQUE (Exam_ID, Faculty_ID),
    -- Constraint: Only one teacher per room per exam
    CONSTRAINT uq_exam_room UNIQUE (Exam_ID, Room_No)
);

-- 7. Room_Seat_Template Table (Stores admin's custom drag-and-drop branch arrangement per room)
CREATE TABLE Room_Seat_Template (
    Template_ID SERIAL PRIMARY KEY,
    Room_No VARCHAR(20) NOT NULL REFERENCES Classroom(Room_No) ON DELETE CASCADE,
    Row_No INT NOT NULL CHECK (Row_No > 0),
    Bench_No INT NOT NULL CHECK (Bench_No > 0),
    Bench_Position INT NOT NULL CHECK (Bench_Position BETWEEN 1 AND 3),
    Assigned_Branch VARCHAR(50),
    CONSTRAINT uq_room_template_seat UNIQUE (Room_No, Row_No, Bench_No, Bench_Position)
);

-- Indices for rapid querying and foreign key joins
CREATE INDEX idx_seating_exam ON Seating_Plan(Exam_ID);
CREATE INDEX idx_seating_room ON Seating_Plan(Room_No);
CREATE INDEX idx_invigilation_exam ON Invigilation(Exam_ID);
CREATE INDEX idx_exam_date_slot ON Exam_Session(Exam_Date, Time_Slot);

-- ==============================================================================
-- 1B. DATABASE TRIGGER: PHYSICAL BENCH BOUNDS & CONCURRENT ROOM CONFLICT CHECK
-- ==============================================================================
CREATE OR REPLACE FUNCTION validate_seating_bench_bounds()
RETURNS TRIGGER AS $$
DECLARE
    v_rows INT;
    v_benches INT;
    v_cap INT;
    v_date DATE;
    v_slot VARCHAR(50);
    v_conflict_exam INT;
BEGIN
    SELECT Num_Rows, Benches_Per_Row, Bench_Capacity
    INTO v_rows, v_benches, v_cap
    FROM Classroom
    WHERE Room_No = NEW.Room_No;

    IF NEW.Row_No > v_rows THEN
        RAISE EXCEPTION 'Row_No (%) exceeds room % max rows (%)', NEW.Row_No, NEW.Room_No, v_rows;
    END IF;
    IF NEW.Bench_No > v_benches THEN
        RAISE EXCEPTION 'Bench_No (%) exceeds room % benches per row (%)', NEW.Bench_No, NEW.Room_No, v_benches;
    END IF;
    IF NEW.Bench_Position > v_cap THEN
        RAISE EXCEPTION 'Bench_Position (%) exceeds room % bench capacity (%)', NEW.Bench_Position, NEW.Room_No, v_cap;
    END IF;

    SELECT Exam_Date, Time_Slot INTO v_date, v_slot
    FROM Exam_Session WHERE Exam_ID = NEW.Exam_ID;

    SELECT sp.Exam_ID INTO v_conflict_exam
    FROM Seating_Plan sp
    JOIN Exam_Session es ON sp.Exam_ID = es.Exam_ID
    WHERE sp.Room_No = NEW.Room_No
      AND sp.Exam_ID <> NEW.Exam_ID
      AND es.Exam_Date = v_date
      AND es.Time_Slot = v_slot
    LIMIT 1;

    IF v_conflict_exam IS NOT NULL THEN
        RAISE EXCEPTION 'Room % is already booked by Exam_ID % on % (%)', NEW.Room_No, v_conflict_exam, v_date, v_slot;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_validate_seating_bench
BEFORE INSERT OR UPDATE ON Seating_Plan
FOR EACH ROW
EXECUTE FUNCTION validate_seating_bench_bounds();

-- ==============================================================================
-- 2. MOCK DATA FOR REALISTIC TESTING & DEMONSTRATION
-- ==============================================================================

-- Classrooms (with physical row x bench x capacity layouts)
INSERT INTO Classroom (Room_No, Num_Rows, Benches_Per_Row, Bench_Capacity, Exam_Capacity) VALUES
('LH-101', 4, 3, 2, 24),
('LH-102', 5, 3, 2, 30),
('LH-103', 3, 2, 2, 12),
('CS-LAB-1', 5, 2, 3, 30),
('AUDITORIUM', 8, 4, 3, 96);

-- Faculty Members
INSERT INTO Faculty (Faculty_ID, Name, Department) VALUES
('FAC001', 'Dr. Ramesh Kumar', 'Computer Science & Engineering'),
('FAC002', 'Prof. Priya Sharma', 'Information Science & Engineering'),
('FAC003', 'Dr. Anand Verma', 'Computer Science & Engineering'),
('FAC004', 'Prof. Sunita Rao', 'Electronics & Communication'),
('FAC005', 'Dr. Suresh Patil', 'Mechanical Engineering'),
('FAC006', 'Prof. Divya Hegde', 'Computer Science & Engineering');

-- Exam Sessions
INSERT INTO Exam_Session (Exam_ID, Course_Code, Exam_Type, Exam_Date, Time_Slot) VALUES
(1, '21CS51', 'CIE-1', CURRENT_DATE, '09:30 AM - 11:00 AM'),
(2, '21CS52', 'CIE-1', CURRENT_DATE, '02:00 PM - 03:30 PM'),
(3, '21IS53', 'CIE-2', CURRENT_DATE + INTERVAL '1 day', '09:30 AM - 11:00 AM');

-- Reset Serial Sequence for Exam_Session to match max id
SELECT setval('exam_session_exam_id_seq', (SELECT MAX(Exam_ID) FROM Exam_Session));

-- Students (Semester 5 CSE & ISE)
INSERT INTO Student (USN, Name, Branch, Semester) VALUES
('1RV21CS001', 'Aarav Sharma', 'CSE', 5),
('1RV21CS002', 'Aditi Rao', 'CSE', 5),
('1RV21CS003', 'Akash Nair', 'CSE', 5),
('1RV21CS004', 'Ananya Gupta', 'CSE', 5),
('1RV21CS005', 'Ayush Verma', 'CSE', 5),
('1RV21CS006', 'Bhavana Reddy', 'CSE', 5),
('1RV21CS007', 'Chetan Kumar', 'CSE', 5),
('1RV21CS008', 'Deepika Bhat', 'CSE', 5),
('1RV21CS009', 'Dhruv Patel', 'CSE', 5),
('1RV21CS010', 'Esha Joshi', 'CSE', 5),
('1RV21CS011', 'Gaurav Kulkarni', 'CSE', 5),
('1RV21CS012', 'Harshita Iyer', 'CSE', 5),
('1RV21CS013', 'Ishaan Deshmukh', 'CSE', 5),
('1RV21CS014', 'Janani Krishnan', 'CSE', 5),
('1RV21CS015', 'Karthik Prabhu', 'CSE', 5),
('1RV21CS016', 'Lavanya Shenoy', 'CSE', 5),
('1RV21CS017', 'Manish Hegde', 'CSE', 5),
('1RV21CS018', 'Neha Kulkarni', 'CSE', 5),
('1RV21CS019', 'Omkar Patil', 'CSE', 5),
('1RV21CS020', 'Pooja Kamath', 'CSE', 5),
('1RV21CS021', 'Pranav Menon', 'CSE', 5),
('1RV21CS022', 'Rhea Chakraborty', 'CSE', 5),
('1RV21CS023', 'Rohan Gowda', 'CSE', 5),
('1RV21CS024', 'Sahana Hegde', 'CSE', 5),
('1RV21CS025', 'Siddharth Rao', 'CSE', 5),
('1RV21CS026', 'Tanvi Pai', 'CSE', 5),
('1RV21CS027', 'Utkarsh Singh', 'CSE', 5),
('1RV21CS028', 'Varun Nayak', 'CSE', 5),
('1RV21CS029', 'Vidya Murthy', 'CSE', 5),
('1RV21CS030', 'Yashaswini K', 'CSE', 5),
-- Extra student for subquery demonstration (intentionally left unallocated)
('1RV21CS099', 'Zoya Khan (Unallocated Demo)', 'CSE', 5),
-- Other branches (AML & ISE for dual-branch bench allocation demos)
('1RV21AM001', 'Abhinav Rao', 'AML', 5),
('1RV21AM002', 'Bhargavi Nair', 'AML', 5),
('1RV21AM003', 'Charan Gowda', 'AML', 5),
('1RV21AM004', 'Divyashree K', 'AML', 5),
('1RV21AM005', 'Eshwar Hegde', 'AML', 5),
('1RV21AM006', 'Farhan Ali', 'AML', 5),
('1RV21AM007', 'Gayathri Menon', 'AML', 5),
('1RV21AM008', 'Harish Shetty', 'AML', 5),
('1RV21AM009', 'Indira Joshi', 'AML', 5),
('1RV21AM010', 'Jayanth Patil', 'AML', 5),
('1RV21AM011', 'Kavya Sharma', 'AML', 5),
('1RV21AM012', 'Lokesh Verma', 'AML', 5),
('1RV21AM013', 'Meghana Bhat', 'AML', 5),
('1RV21AM014', 'Nikhil Kulkarni', 'AML', 5),
('1RV21AM015', 'Ojaswini Pai', 'AML', 5),
('1RV21AM016', 'Pavan Kumar', 'AML', 5),
('1RV21AM017', 'Qasim Ahmed', 'AML', 5),
('1RV21AM018', 'Raksha Deshmukh', 'AML', 5),
('1RV21AM019', 'Sanjay Kamath', 'AML', 5),
('1RV21AM020', 'Tejaswini Iyer', 'AML', 5),
('1RV21IS001', 'Arjun Nambiar', 'ISE', 5),
('1RV21IS002', 'Bhavya Shetty', 'ISE', 5),
('1RV21IS003', 'Chirag Sethi', 'ISE', 5);

-- Pre-seed Seating Plan for Exam 1 (LH-103: 3x2x2=12, LH-101: 4x3x2=24)
-- LH-103: 12 seats (Row 1..3, Bench 1..2, Pos 1..2)
INSERT INTO Seating_Plan (Exam_ID, USN, Room_No, Seat_No, Row_No, Bench_No, Bench_Position) VALUES
(1, '1RV21CS001', 'LH-103', 1, 1, 1, 1),
(1, '1RV21CS002', 'LH-103', 2, 1, 1, 2),
(1, '1RV21CS003', 'LH-103', 3, 1, 2, 1),
(1, '1RV21CS004', 'LH-103', 4, 1, 2, 2),
(1, '1RV21CS005', 'LH-103', 5, 2, 1, 1),
(1, '1RV21CS006', 'LH-103', 6, 2, 1, 2),
(1, '1RV21CS007', 'LH-103', 7, 2, 2, 1),
(1, '1RV21CS008', 'LH-103', 8, 2, 2, 2),
(1, '1RV21CS009', 'LH-103', 9, 3, 1, 1),
(1, '1RV21CS010', 'LH-103', 10, 3, 1, 2),
(1, '1RV21CS011', 'LH-103', 11, 3, 2, 1),
(1, '1RV21CS012', 'LH-103', 12, 3, 2, 2),
-- LH-101: 13 students (Row 1..3, Bench 1..3, Pos 1..2)
(1, '1RV21CS013', 'LH-101', 1, 1, 1, 1),
(1, '1RV21CS014', 'LH-101', 2, 1, 1, 2),
(1, '1RV21CS015', 'LH-101', 3, 1, 2, 1),
(1, '1RV21CS016', 'LH-101', 4, 1, 2, 2),
(1, '1RV21CS017', 'LH-101', 5, 1, 3, 1),
(1, '1RV21CS018', 'LH-101', 6, 1, 3, 2),
(1, '1RV21CS019', 'LH-101', 7, 2, 1, 1),
(1, '1RV21CS020', 'LH-101', 8, 2, 1, 2),
(1, '1RV21CS021', 'LH-101', 9, 2, 2, 1),
(1, '1RV21CS022', 'LH-101', 10, 2, 2, 2),
(1, '1RV21CS023', 'LH-101', 11, 2, 3, 1),
(1, '1RV21CS024', 'LH-101', 12, 2, 3, 2),
(1, '1RV21CS025', 'LH-101', 13, 3, 1, 1);

-- Pre-seed Invigilation for Exam 1
INSERT INTO Invigilation (Exam_ID, Room_No, Faculty_ID) VALUES
(1, 'LH-103', 'FAC001'),
(1, 'LH-101', 'FAC002');


-- ==============================================================================
-- 3. THE 5 REQUIRED DEMONSTRATION QUERIES (FOR PROJECT EVALUATION & GRADING)
-- ==============================================================================

-- ------------------------------------------------------------------------------
-- QUERY 1: Multi-Table JOIN
-- Problem: Retrieve a student's exact seating location and invigilator details
-- for an exam occurring on a specific date.
-- ------------------------------------------------------------------------------
-- Demonstration Execution:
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


-- ------------------------------------------------------------------------------
-- QUERY 2: Smart Door Display Query
-- Problem: Show the current exam, assigned invigilator, room capacity, and total
-- seated students for a specific room right now (or for a given date/time slot).
-- ------------------------------------------------------------------------------
-- Demonstration Execution:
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


-- ------------------------------------------------------------------------------
-- QUERY 3: Aggregation (Total Allocated vs. Empty Seats Left)
-- Problem: Calculate total allocated students vs. empty seats left for EVERY
-- classroom during a specific exam (using COUNT, GROUP BY, and arithmetic).
-- ------------------------------------------------------------------------------
-- Demonstration Execution:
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


-- ------------------------------------------------------------------------------
-- QUERY 4: Subquery (NOT IN)
-- Problem: Find all eligible students in a specific semester and branch who
-- were accidentally missed or not yet allocated seating for a given exam.
-- ------------------------------------------------------------------------------
-- Demonstration Execution:
SELECT 
    s.USN,
    s.Name AS Student_Name,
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


-- ------------------------------------------------------------------------------
-- QUERY 5: Data Integrity Check (GROUP BY and HAVING)
-- Problem: Prove and mathematically audit that no faculty member has been
-- double-booked for different rooms or exams at the exact same Date and Time_Slot.
-- If this query returns 0 rows, system scheduling integrity is 100% verified.
-- ------------------------------------------------------------------------------
-- Demonstration Execution:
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
