import os
import sqlite3
from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, session, url_for
from database import init_db, get_db
from network_monitor import get_network_status, get_services, get_logs, add_log
from datetime import datetime
from werkzeug.security import check_password_hash
from functools import wraps

load_dotenv()

app = Flask(__name__)

app.config["SECRET_KEY"] = os.getenv("FLASK_SECRET_KEY")

if not app.config["SECRET_KEY"]:
    raise RuntimeError(
        "FLASK_SECRET_KEY is missing. Please configure it in your .env file."
    )

# Initialize database
init_db()

def admin_required(view_function):

    @wraps(view_function)
    def wrapped_view(*args, **kwargs):

        if "username" not in session:
            return redirect(url_for("login"))

        if session.get("role") != "admin":
            return "Access denied: Administrator privileges required.", 403

        return view_function(*args, **kwargs)

    return wrapped_view

@app.route("/", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        username = request.form["username"]
        password = request.form["password"]

        conn = get_db()

        user = conn.execute("""
            SELECT * FROM users
            WHERE username = ?
        """, (username,)).fetchone()

        conn.close()

        if user and check_password_hash(user["password"], password):

            session.clear()

            session["username"] = user["username"]
            session["email"] = user["email"]
            session["department"] = user["department"]
            session["role"] = user["role"]

            if user["role"] == "admin":
                return redirect(url_for("admin_dashboard"))

            return redirect(url_for("dashboard"))

        return render_template(
            "login.html",
            error="Invalid username or password"
        )

    return render_template("login.html")

@app.route("/dashboard")
def dashboard():

    if "username" not in session:
        return redirect(url_for("login"))

    if session.get("role") == "admin":
        return redirect(url_for("admin_dashboard"))

    network = get_network_status()
    services = get_services()
    logs = get_logs()

    return render_template(
        "dashboard.html",
        username=session["username"],
        email=session["email"],
        department=session["department"],
        network=network,
        services=services,
        logs=logs
    )

@app.route("/admin/dashboard")
@admin_required
def admin_dashboard():

    network = get_network_status()
    services = get_services()
    logs = get_logs()

    conn = get_db()

    try:
        total_users = conn.execute("""
            SELECT COUNT(*) FROM users
        """).fetchone()[0]

        total_emails = conn.execute("""
            SELECT COUNT(*) FROM emails
        """).fetchone()[0]

        total_devices = len(network)

        total_services = len(services)

    finally:
        conn.close()

    return render_template(
        "admin_dashboard.html",
        username=session["username"],
        email=session["email"],
        department=session["department"],
        network=network,
        services=services,
        logs=logs,
        total_users=total_users,
        total_emails=total_emails,
        total_devices=total_devices,
        total_services=total_services
    )


@app.route("/admin/users")
@admin_required
def admin_users():

    conn = get_db()

    try:
        users = conn.execute("""
            SELECT id, username, email, department, role
            FROM users
            ORDER BY id ASC
        """).fetchall()

        total_users = len(users)

    finally:
        conn.close()

    return render_template(
        "admin_users.html",
        users=users,
        total_users=total_users
    )


@app.route("/admin/users/add", methods=["GET", "POST"])
@admin_required
def add_user():

    if request.method == "POST":

        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        department = request.form.get("department", "").strip().upper()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        # Required field validation
        if not all([username, email, department, password, confirm_password]):
            return render_template(
                "admin_add_user.html",
                error="All fields are required.",
                username=username,
                email=email,
                department=department
            )

        # Username validation
        if len(username) < 3 or len(username) > 30:
            return render_template(
                "admin_add_user.html",
                error="Username must contain 3 to 30 characters.",
                username=username,
                email=email,
                department=department
            )

        # Email validation
        if (
            "@" not in email
            or email.count("@") != 1
            or email.startswith("@")
            or email.endswith("@")
            or "." not in email.rsplit("@", 1)[1]
            or len(email) > 254
        ):
            return render_template(
                "admin_add_user.html",
                error="Please enter a valid email address.",
                username=username,
                email=email,
                department=department
            )

        # Password validation
        if len(password) < 8:
            return render_template(
                "admin_add_user.html",
                error="Password must contain at least 8 characters.",
                username=username,
                email=email,
                department=department
            )

        if password != confirm_password:
            return render_template(
                "admin_add_user.html",
                error="Passwords do not match.",
                username=username,
                email=email,
                department=department
            )

        from werkzeug.security import generate_password_hash

        conn = get_db()

        try:
            conn.execute("""
                INSERT INTO users
                (username, password, email, department, role)
                VALUES (?, ?, ?, ?, 'user')
            """, (
                username,
                generate_password_hash(password),
                email,
                department
            ))

            conn.commit()

        except sqlite3.IntegrityError:
            conn.rollback()

            return render_template(
                "admin_add_user.html",
                error="Username or email already exists.",
                username=username,
                email=email,
                department=department
            )

        except Exception:
            conn.rollback()
            app.logger.exception("Unable to create campus user")

            return render_template(
                "admin_add_user.html",
                error="Unable to create account. Please try again.",
                username=username,
                email=email,
                department=department
            )

        finally:
            conn.close()

        add_log(f"Administrator created account for {username}")

        return redirect(url_for("admin_users"))

    return render_template("admin_add_user.html")

@app.route("/admin/users/edit/<int:user_id>", methods=["GET", "POST"])
@admin_required
def edit_user(user_id):

    conn = get_db()

    try:
        user = conn.execute("""
            SELECT id, username, email, department, role
            FROM users
            WHERE id = ?
        """, (user_id,)).fetchone()

        if not user:
            return "User not found.", 404

        if request.method == "POST":

            username = request.form.get("username", "").strip()
            department = request.form.get("department", "").strip().upper()

            if not username or not department:
                return render_template(
                    "admin_edit_user.html",
                    user=user,
                    error="All fields are required."
                )

            if len(username) < 3 or len(username) > 30:
                return render_template(
                    "admin_edit_user.html",
                    user=user,
                    error="Username must contain 3 to 30 characters."
                )

            try:
                conn.execute("""
                    UPDATE users
                    SET username = ?, department = ?
                    WHERE id = ?
                """, (username, department, user_id))

                conn.commit()

            except sqlite3.IntegrityError:
                conn.rollback()

                return render_template(
                    "admin_edit_user.html",
                    user=user,
                    error="That username is already in use."
                )

            # Keep the current admin session updated if editing their own username.
            if session.get("username") == user["username"]:
                session["username"] = username
                session["department"] = department

            add_log(
                f"Administrator updated account: {username}"
            )

            return redirect(url_for("admin_users"))

        return render_template(
            "admin_edit_user.html",
            user=user
        )

    finally:
        conn.close()

@app.route("/inbox")
def inbox():

    if "username" not in session or "email" not in session:
        session.clear()
        return redirect(url_for("login"))

    conn = get_db()

    try:
        emails = conn.execute("""
            SELECT * FROM emails
            WHERE receiver = ?
            ORDER BY timestamp DESC
        """, (session["email"],)).fetchall()

    except Exception:
        app.logger.exception("Unable to load inbox")
        return "Unable to load inbox. Please try again later.", 500

    finally:
        conn.close()

    return render_template(
        "inbox.html",
        emails=emails
    )

@app.route("/sent")
def sent():

    if "username" not in session or "email" not in session:
        session.clear()
        return redirect(url_for("login"))

    conn = get_db()

    try:
        emails = conn.execute("""
            SELECT * FROM emails
            WHERE sender = ?
            ORDER BY timestamp DESC
        """, (session["email"],)).fetchall()

    except Exception:
        app.logger.exception("Unable to load sent emails")
        return "Unable to load sent emails. Please try again later.", 500

    finally:
        conn.close()

    return render_template(
        "sent.html",
        emails=emails
    )

@app.route("/compose", methods=["GET", "POST"])
def compose():

    if "username" not in session:
        return redirect(url_for("login"))

    if request.method == "POST":

        receiver = request.form.get("receiver", "").strip().lower()
        subject = request.form.get("subject", "").strip()
        message = request.form.get("message", "").strip()

        # Validate required fields
        if not receiver or not subject or not message:
            return render_template(
                "compose.html",
                error="All fields are required.",
                receiver=receiver,
                subject=subject,
                message=message
            )

        # Basic email format validation
        if (
            "@" not in receiver
            or receiver.count("@") != 1
            or receiver.startswith("@")
            or receiver.endswith("@")
            or "." not in receiver.rsplit("@", 1)[1]
        ):
            return render_template(
                "compose.html",
                error="Please enter a valid recipient email address.",
                receiver=receiver,
                subject=subject,
                message=message
            )

        # Limit input sizes
        if len(receiver) > 254 or len(subject) > 200 or len(message) > 10000:
            return render_template(
                "compose.html",
                error="Input is too long. Subject: maximum 200 characters; message: maximum 10,000 characters.",
                receiver=receiver,
                subject=subject,
                message=message
            )

        conn = get_db()

        try:
            # Confirm that the recipient is a registered user
            user = conn.execute("""
                SELECT email FROM users
                WHERE lower(email) = ?
            """, (receiver,)).fetchone()

            if not user:
                return render_template(
                    "compose.html",
                    error="Recipient email does not exist.",
                    receiver=receiver,
                    subject=subject,
                    message=message
                )

            # Save the internal email
            conn.execute("""
                INSERT INTO emails
                (sender, receiver, subject, message)
                VALUES (?, ?, ?, ?)
            """, (
                session["email"],
                user["email"],
                subject,
                message
            ))

            conn.commit()

        except Exception:
            conn.rollback()
            app.logger.exception("Failed to send an internal email")

            return render_template(
                "compose.html",
                error="Unable to send the email right now. Please try again.",
                receiver=receiver,
                subject=subject,
                message=message
            )

        finally:
            conn.close()

        add_log(
            f"Email sent from {session['email']} to {user['email']}"
        )

        return redirect(url_for("sent"))

    return render_template("compose.html")

@app.route("/logout", methods=["POST"])
def logout():

    session.clear()

    return redirect(url_for("login"))


if __name__ == "__main__":
    app.run(debug=True)