
import os
import secrets
import hmac
from functools import wraps
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import psycopg2
from psycopg2.extras import RealDictCursor

from flask import (
    Flask, render_template, request, redirect,
    url_for, session, flash, g,
    send_from_directory, abort
)
from werkzeug.security import generate_password_hash, check_password_hash


app = Flask(__name__, template_folder=".", static_folder=None)

app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("RENDER", "") == "true"
)

DATABASE_URL = os.environ.get("DATABASE_URL", "")

if not app.config["SECRET_KEY"]:
    raise RuntimeError("SECRET_KEY is not configured.")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is not configured.")


# Database connection

class Database:
    def __init__(self):
        self.conn = psycopg2.connect(
            DATABASE_URL,
            sslmode="require",
            cursor_factory=RealDictCursor
        )

    def execute(self, query, params=()):
        cur = self.conn.cursor()
        cur.execute(query.replace("?", "%s"), params)
        return cur

    def executemany(self, query, params):
        cur = self.conn.cursor()
        cur.executemany(query.replace("?", "%s"), params)
        return cur

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def close(self):
        self.conn.close()


def db():
    if "db" not in g:
        g.db = Database()
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn:
        conn.close()


# Price conversion

def price_to_paisa(value):
    try:
        amount = Decimal(str(value)).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP
        )
    except (InvalidOperation, ValueError, TypeError):
        return None

    if not amount.is_finite() or amount <= 0:
        return None

    if amount > Decimal("1000000"):
        return None

    return int(amount * 100)


# Static files

@app.route("/static/<path:filename>", endpoint="static")
def serve_static(filename):
    if filename not in ("style.css", "app.js"):
        abort(404)
    return send_from_directory(".", filename)


# CSRF protection

@app.before_request
def protect_post_requests():
    if request.method == "POST":
        submitted = request.form.get("_csrf_token", "")
        expected = session.get("_csrf_token", "")

        if not submitted or not expected or not secrets.compare_digest(
            submitted, expected
        ):
            return (
                "Invalid or expired form token. "
                "Please go back, refresh, and try again.",
                400
            )


@app.context_processor
def inject_csrf_token():
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_urlsafe(32)

    return {"csrf_token": session["_csrf_token"]}


@app.context_processor
def inject_user():
    user = None

    if session.get("user_id"):
        user = db().execute(
            """SELECT id, username, balance, is_admin
               FROM users WHERE id=?""",
            (session["user_id"],)
        ).fetchone()

    return {"current_user": user}


# Initialize PostgreSQL tables

def init_db():
    conn = Database()

    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id BIGSERIAL PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                balance BIGINT NOT NULL DEFAULT 0,
                is_admin BOOLEAN NOT NULL DEFAULT FALSE
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS services (
                id BIGSERIAL PRIMARY KEY,
                platform TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                price_paisa BIGINT NOT NULL DEFAULT 0,
                active BOOLEAN NOT NULL DEFAULT TRUE
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id BIGSERIAL PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id),
                service_id BIGINT NOT NULL REFERENCES services(id),
                target_url TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                total_paisa BIGINT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Pending',
                created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS payments (
                id BIGSERIAL PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id),
                amount_paisa BIGINT NOT NULL,
                method TEXT NOT NULL,
                reference TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Pending',
                created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        count = conn.execute(
            "SELECT COUNT(*) AS total FROM services"
        ).fetchone()["total"]

        if count == 0:
            conn.executemany(
                """INSERT INTO services
                   (platform, name, description, price_paisa)
                   VALUES (?, ?, ?, ?)""",
                [
                    (
                        "Instagram",
                        "Content promotion campaign",
                        "Campaign setup and promotion planning.",
                        5000
                    ),
                    (
                        "Facebook",
                        "Page promotion consultation",
                        "Audience and campaign consultation.",
                        7500
                    ),
                    (
                        "YouTube",
                        "Video discovery campaign",
                        "Guidance for compliant video promotion.",
                        10000
                    ),
                    (
                        "TikTok",
                        "Short-video promotion plan",
                        "Creative and campaign planning support.",
                        6000
                    )
                ]
            )

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# Authentication decorators

def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))

        return fn(*args, **kwargs)

    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("is_admin"):
            flash("Admin access required.", "error")
            return redirect(url_for("dashboard"))

        return fn(*args, **kwargs)

    return wrapper


# Home

@app.route("/")
def home():
    services = db().execute(
        "SELECT * FROM services WHERE active=TRUE ORDER BY id"
    ).fetchall()

    return render_template("home.html", services=services)


# Registration

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if len(username) < 3 or len(password) < 8:
            flash(
                "Username must be 3+ characters and password 8+ characters.",
                "error"
            )
        else:
            try:
                cur = db().execute(
                    """INSERT INTO users(username, password_hash)
                       VALUES (?, ?) RETURNING id""",
                    (username, generate_password_hash(password))
                )

                user_id = cur.fetchone()["id"]
                db().commit()

                session.clear()
                session["user_id"] = user_id
                session["is_admin"] = False

                return redirect(url_for("dashboard"))

            except psycopg2.IntegrityError:
                db().rollback()
                flash("That username is already taken.", "error")

    return render_template("auth.html", mode="register")


# Login

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        user = db().execute(
            "SELECT * FROM users WHERE username=?",
            (request.form.get("username", "").strip(),)
        ).fetchone()

        if user and check_password_hash(
            user["password_hash"],
            request.form.get("password", "")
        ):
            session.clear()
            session["user_id"] = user["id"]
            session["is_admin"] = bool(user["is_admin"])

            return redirect(url_for("dashboard"))

        flash("Invalid username or password.", "error")

    return render_template("auth.html", mode="login")


# Logout

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))


# User dashboard

@app.route("/dashboard")
@login_required
def dashboard():
    orders = db().execute(
        """SELECT o.*, s.name AS service_name
           FROM orders o
           JOIN services s ON s.id=o.service_id
           WHERE o.user_id=?
           ORDER BY o.id DESC LIMIT 10""",
        (session["user_id"],)
    ).fetchall()

    payments = db().execute(
        """SELECT * FROM payments
           WHERE user_id=?
           ORDER BY id DESC LIMIT 5""",
        (session["user_id"],)
    ).fetchall()

    return render_template(
        "dashboard.html",
        orders=orders,
        payments=payments
    )


# Orders

@app.route("/order", methods=["GET", "POST"])
@login_required
def order():
    services = db().execute(
        """SELECT * FROM services
           WHERE active=TRUE
           ORDER BY platform, name"""
    ).fetchall()

    if request.method == "POST":
        try:
            service_id = int(request.form.get("service_id", "0"))
            quantity = int(request.form.get("quantity", "0"))
        except ValueError:
            service_id, quantity = 0, 0

        target = request.form.get("target_url", "").strip()

        service = db().execute(
            """SELECT * FROM services
               WHERE id=? AND active=TRUE""",
            (service_id,)
        ).fetchone()

        if (
            not service
            or not target.startswith(("https://", "http://"))
            or not (1 <= quantity <= 100000)
        ):
            flash(
                "Please enter a valid service, URL and quantity.",
                "error"
            )

        else:
            total = service["price_paisa"] * quantity

            try:
                user = db().execute(
                    "SELECT balance FROM users WHERE id=? FOR UPDATE",
                    (session["user_id"],)
                ).fetchone()

                if user["balance"] < total:
                    flash(
                        "Insufficient balance. Submit a top-up request first.",
                        "error"
                    )
                else:
                    db().execute(
                        "UPDATE users SET balance=balance-? WHERE id=?",
                        (total, session["user_id"])
                    )

                    db().execute(
                        """INSERT INTO orders
                           (user_id, service_id, target_url,
                            quantity, total_paisa)
                           VALUES (?, ?, ?, ?, ?)""",
                        (
                            session["user_id"],
                            service_id,
                            target,
                            quantity,
                            total
                        )
                    )

                    db().commit()

                    flash("Order submitted for review.", "success")
                    return redirect(url_for("dashboard"))

            except Exception:
                db().rollback()
                raise

    return render_template("order.html", services=services)


# Add funds

@app.route("/add-funds", methods=["GET", "POST"])
@login_required
def add_funds():
    if request.method == "POST":
        try:
            amount = int(
                round(float(request.form.get("amount", "0")) * 100)
            )
        except (ValueError, OverflowError):
            amount = 0

        method = request.form.get("method", "").strip()
        reference = request.form.get("reference", "").strip()

        if (
            amount < 10000
            or amount > 50000000
            or not method
            or not reference
        ):
            flash(
                "Enter an amount between ৳100 and ৳500,000 "
                "and provide payment details.",
                "error"
            )

        else:
            db().execute(
                """INSERT INTO payments
                   (user_id, amount_paisa, method, reference)
                   VALUES (?, ?, ?, ?)""",
                (
                    session["user_id"],
                    amount,
                    method,
                    reference
                )
            )

            db().commit()

            flash(
                "Top-up request submitted. Balance is added only "
                "after admin verification.",
                "success"
            )

            return redirect(url_for("dashboard"))

    return render_template("funds.html")


# Admin dashboard

@app.route("/admin")
@login_required
@admin_required
def admin():
    orders = db().execute(
        """SELECT o.*, u.username, s.name AS service_name
           FROM orders o
           JOIN users u ON u.id=o.user_id
           JOIN services s ON s.id=o.service_id
           ORDER BY o.id DESC"""
    ).fetchall()

    payments = db().execute(
        """SELECT p.*, u.username
           FROM payments p
           JOIN users u ON u.id=p.user_id
           ORDER BY p.id DESC"""
    ).fetchall()

    users = db().execute(
        """SELECT id, username, balance, is_admin
           FROM users ORDER BY id"""
    ).fetchall()

    services = db().execute(
        """SELECT * FROM services
           ORDER BY id DESC"""
    ).fetchall()

    return render_template(
        "admin.html",
        orders=orders,
        payments=payments,
        users=users,
        services=services
    )


# Add new service

@app.route("/admin/service/add", methods=["POST"])
@login_required
@admin_required
def add_service():
    platform = request.form.get("platform", "").strip()
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()
    price = price_to_paisa(request.form.get("price", ""))

    if (
        not platform
        or not name
        or not description
        or len(platform) > 100
        or len(name) > 200
        or len(description) > 2000
        or price is None
    ):
        flash("Please enter valid service information and price.", "error")
        return redirect(url_for("admin"))

    db().execute(
        """INSERT INTO services
           (platform, name, description, price_paisa, active)
           VALUES (?, ?, ?, ?, TRUE)""",
        (platform, name, description, price)
    )
    db().commit()

    flash("New service added successfully.", "success")
    return redirect(url_for("admin"))


# Edit service

@app.route("/admin/service/<int:service_id>/edit", methods=["POST"])
@login_required
@admin_required
def edit_service(service_id):
    platform = request.form.get("platform", "").strip()
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()
    price = price_to_paisa(request.form.get("price", ""))

    if (
        not platform
        or not name
        or not description
        or len(platform) > 100
        or len(name) > 200
        or len(description) > 2000
        or price is None
    ):
        flash("Invalid service information or price.", "error")
        return redirect(url_for("admin"))

    cur = db().execute(
        """UPDATE services
           SET platform=?, name=?, description=?, price_paisa=?
           WHERE id=?""",
        (platform, name, description, price, service_id)
    )
    db().commit()

    if cur.rowcount:
        flash("Service updated successfully.", "success")
    else:
        flash("Service not found.", "error")

    return redirect(url_for("admin"))


# Activate / deactivate service

@app.route("/admin/service/<int:service_id>/toggle", methods=["POST"])
@login_required
@admin_required
def toggle_service(service_id):
    cur = db().execute(
        """UPDATE services
           SET active = NOT active
           WHERE id=?""",
        (service_id,)
    )
    db().commit()

    if cur.rowcount:
        flash("Service status updated.", "success")
    else:
        flash("Service not found.", "error")

    return redirect(url_for("admin"))


# Delete service safely

@app.route("/admin/service/<int:service_id>/delete", methods=["POST"])
@login_required
@admin_required
def delete_service(service_id):
    service = db().execute(
        "SELECT id FROM services WHERE id=?",
        (service_id,)
    ).fetchone()

    if not service:
        flash("Service not found.", "error")
        return redirect(url_for("admin"))

    existing_order = db().execute(
        """SELECT id FROM orders
           WHERE service_id=?
           LIMIT 1""",
        (service_id,)
    ).fetchone()

    if existing_order:
        db().execute(
            """UPDATE services
               SET active=FALSE
               WHERE id=?""",
            (service_id,)
        )
        flash(
            "Service has previous orders, so it was deactivated instead of deleted.",
            "success"
        )
    else:
        db().execute(
            "DELETE FROM services WHERE id=?",
            (service_id,)
        )
        flash("Service deleted successfully.", "success")

    db().commit()
    return redirect(url_for("admin"))


# Approve payment

@app.route(
    "/admin/payment/<int:payment_id>/approve",
    methods=["POST"]
)
@login_required
@admin_required
def approve_payment(payment_id):
    try:
        payment = db().execute(
            """SELECT * FROM payments
               WHERE id=? AND status='Pending'
               FOR UPDATE""",
            (payment_id,)
        ).fetchone()

        if payment:
            db().execute(
                """UPDATE payments
                   SET status='Approved'
                   WHERE id=? AND status='Pending'""",
                (payment_id,)
            )

            db().execute(
                """UPDATE users
                   SET balance=balance+?
                   WHERE id=?""",
                (
                    payment["amount_paisa"],
                    payment["user_id"]
                )
            )

            db().commit()

            flash(
                "Payment approved and balance credited.",
                "success"
            )

    except Exception:
        db().rollback()
        raise

    return redirect(url_for("admin"))


# Reject payment

@app.route(
    "/admin/payment/<int:payment_id>/reject",
    methods=["POST"]
)
@login_required
@admin_required
def reject_payment(payment_id):
    payment = db().execute(
        """SELECT id FROM payments
           WHERE id=? AND status='Pending'""",
        (payment_id,)
    ).fetchone()

    if payment:
        db().execute(
            """UPDATE payments
               SET status='Rejected'
               WHERE id=? AND status='Pending'""",
            (payment_id,)
        )

        db().commit()

        flash(
            "Payment request rejected. No balance was added.",
            "success"
        )

    return redirect(url_for("admin"))


# Order status

@app.route(
    "/admin/order/<int:order_id>/status",
    methods=["POST"]
)
@login_required
@admin_required
def order_status(order_id):
    status = request.form.get("status")

    if status in (
        "Pending",
        "Processing",
        "Completed",
        "Cancelled"
    ):
        db().execute(
            "UPDATE orders SET status=? WHERE id=?",
            (status, order_id)
        )

        db().commit()

    return redirect(url_for("admin"))


# Admin setup

@app.route("/setup-admin", methods=["GET", "POST"])
def setup_admin():
    setup_key = os.environ.get("ADMIN_SETUP_KEY", "")

    if not setup_key:
        return "Admin setup is disabled.", 503

    exists = db().execute(
        """SELECT id FROM users
           WHERE is_admin=TRUE LIMIT 1"""
    ).fetchone()

    if exists:
        return (
            "Admin already configured. "
            "Use the normal admin login.",
            403
        )

    if request.method == "POST":
        key = request.form.get("setup_key", "")
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not hmac.compare_digest(key, setup_key):
            flash("Invalid setup key.", "error")

        elif len(username) < 3 or len(password) < 12:
            flash(
                "Username needs 3+ and password 12+ characters.",
                "error"
            )

        else:
            try:
                cur = db().execute(
                    """INSERT INTO users
                       (username, password_hash, is_admin)
                       VALUES (?, ?, TRUE)
                       RETURNING id""",
                    (
                        username,
                        generate_password_hash(password)
                    )
                )

                user_id = cur.fetchone()["id"]
                db().commit()

                session.clear()
                session["user_id"] = user_id
                session["is_admin"] = True

                return redirect(url_for("admin"))

            except psycopg2.IntegrityError:
                db().rollback()
                flash("Username already exists.", "error")

    return render_template("admin_setup.html")


# Initialize database

with app.app_context():
    init_db()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=False
    )
