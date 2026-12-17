from getpass import getpass
from werkzeug.security import generate_password_hash
from database import get_db_connection, initialize_schema


def reset_password():
    email = input("Enter your registered email: ").strip().lower()
    password = getpass("Enter your new password: ")
    confirm = getpass("Confirm your new password: ")
    if len(password) < 8:
        print("Password must contain at least 8 characters.")
        return
    if password != confirm:
        print("Passwords do not match.")
        return

    initialize_schema()
    db = get_db_connection()
    try:
        candidate = db.execute(
            "SELECT id FROM candidates WHERE lower(trim(email))=?", (email,)
        ).fetchone()
        if not candidate:
            print("No registered account found with that email.")
            return
        password_hash = generate_password_hash(password)
        db.execute(
            "UPDATE candidates SET password_hash=?, password=? WHERE id=?",
            (password_hash, password_hash, candidate["id"]),
        )
        db.execute("DELETE FROM password_reset_tokens WHERE candidate_id=?", (candidate["id"],))
        db.commit()
        print("Password reset successfully. You can now sign in with the new password.")
    except Exception as error:
        db.rollback()
        print("Password reset failed:", type(error).__name__)
    finally:
        db.close()


if __name__ == "__main__":
    reset_password()
