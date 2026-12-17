"""Local administrator helper for publishing roles and updating application statuses."""
from database import get_db_connection, initialize_schema

initialize_schema()


def add_job(db):
    title = input("Job title: ").strip()
    if not title:
        print("A title is required.")
        return
    department = input("Department/team: ").strip()
    location = input("Location (or Remote): ").strip()
    employment = input("Employment type [Full-time]: ").strip() or "Full-time"
    description = input("Job description: ").strip()
    skills = input("Required skills (comma-separated): ").strip()
    if not description:
        print("A description is required.")
        return
    db.execute("INSERT INTO jobs(title,department,location,employment_type,description,skills) VALUES(?,?,?,?,?,?)",
               (title, department, location, employment, description, skills))
    db.commit()
    print("Job published. It is now visible to candidates.")


def list_jobs(db):
    rows = db.execute("SELECT id,title,status FROM jobs ORDER BY id").fetchall()
    if not rows:
        print("No jobs have been added yet.")
    for row in rows:
        print(f"{row['id']}: {row['title']} ({row['status']})")


def close_job(db):
    list_jobs(db)
    try:
        job_id = int(input("Job ID to close: "))
    except ValueError:
        print("Enter a numeric job ID.")
        return
    cur = db.execute("UPDATE jobs SET status='Closed' WHERE id=?", (job_id,))
    db.commit()
    print("Job closed." if cur.rowcount else "Job ID not found.")


def update_application(db):
    rows = db.execute("SELECT a.id,j.title,c.full_name,a.status FROM applications a JOIN jobs j ON j.id=a.job_id JOIN candidates c ON c.id=a.candidate_id ORDER BY a.id DESC").fetchall()
    for row in rows:
        print(f"{row['id']}: {row['full_name']} — {row['title']} [{row['status']}]")
    try:
        app_id = int(input("Application ID: "))
    except ValueError:
        print("Enter a numeric application ID.")
        return
    status = input("New status (Received, In review, Interview, Offer, Accepted, Rejected, Withdrawn): ").strip()
    allowed = {"Received", "In review", "Interview", "Offer", "Accepted", "Rejected", "Withdrawn"}
    if status not in allowed:
        print("Choose one of the listed statuses exactly.")
        return
    cur = db.execute("UPDATE applications SET status=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (status, app_id))
    db.commit()
    print("Status updated." if cur.rowcount else "Application ID not found.")



def update_candidate_classification(db):
    rows=db.execute("SELECT id,full_name,email,account_type,work_status FROM candidates ORDER BY id").fetchall()
    if not rows:
        print("No candidates found.")
        return
    for row in rows:
        print(f"{row['id']}: {row['full_name']} ({row['email']}) — {row['account_type']} / {row['work_status']}")
    try:
        candidate_id=int(input("Candidate ID: "))
    except ValueError:
        print("Enter a numeric candidate ID.")
        return
    account_type=input("Account type (Internal or External): ").strip().title()
    work_status=input("Work status (On Project or On Bench): ").strip().title()
    if account_type not in {"Internal","External"} or work_status not in {"On Project","On Bench"}:
        print("Use exactly Internal or External, and On Project or On Bench.")
        return
    cur=db.execute("UPDATE candidates SET account_type=?,work_status=? WHERE id=?",(account_type,work_status,candidate_id))
    db.commit()
    print("Candidate classification updated." if cur.rowcount else "Candidate ID not found.")

def main():
    db = get_db_connection()
    try:
        print("CIFL CareerPilot local job management")
        print("1) Add/publish job  2) List jobs  3) Close job  4) Update application status  5) Update candidate type/status  6) Exit")
        choice = input("Choose: ").strip()
        if choice == "1": add_job(db)
        elif choice == "2": list_jobs(db)
        elif choice == "3": close_job(db)
        elif choice == "4": update_application(db)
        elif choice == "5": update_candidate_classification(db)
        elif choice != "6": print("Unknown option.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
