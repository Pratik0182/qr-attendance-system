# QR Attendance System

A FastAPI classroom attendance app. Teachers can open a session, display a time-limited QR code, and enter attendance manually. Students can scan the code and view their attendance by course.

![Attendance app overview](assets/imgs/Screenshot%202026-01-24%20163351.png)

## Features

- Teacher dashboard with course attendance records and manual entry by date.
- Student QR scanning and attendance history.
- Signed QR tokens with expiry checks and a same-subnet check for QR submissions.
- Separate student and teacher sessions and SQLite persistence.

## Run locally

From the repository root, create a Python virtual environment and install the dependencies.

```bash
python -m venv .venv
```

Activate it with `.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` on macOS or Linux.

```bash
python -m pip install -r requirements.txt
python -m uvicorn main:app --reload
```

Open [localhost:8000](http://localhost:8000). On first startup, the app creates the SQLite schema and seeds demo courses and student accounts. See [app/config.py](app/config.py) for local configuration.

## Use the app

1. Start a teacher session by selecting a seeded course.
2. Open QR attendance, generate a code, and display it for students. Manual attendance is available from the teacher dashboard.
3. Sign in as a seeded student, open the scanner, and scan while the code is valid. Check the student dashboard for the recorded attendance.

## Architecture

| Area | Code |
| --- | --- |
| App setup, template and static routes, demo data | [main.py](main.py) |
| Authentication, teacher workflows, and student workflows | [app/routes/](app/routes/) |
| SQLAlchemy models and database configuration | [app/models.py](app/models.py), [app/database.py](app/database.py) |
| QR generation, token signing, and subnet checks | [app/services/](app/services/), [app/utils/](app/utils/) |
| Server-rendered pages | [templates/](templates/) |

Login uses a roll number or course selection without password verification. Keep this demo local.
