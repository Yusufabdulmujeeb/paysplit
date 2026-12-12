import os

import paystack
from decimal import Decimal, InvalidOperation
from functools import wraps
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, flash, session
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from dotenv import load_dotenv
load_dotenv()


app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-only-change-later")
database_url = os.environ.get("DATABASE_URL", "").strip().strip("'\"")
if not database_url:
    database_url = "sqlite:///paysplit.db"
if database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
elif database_url.startswith("postgresql://"):
    database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)
print("DB scheme:", database_url.split("://")[0])
app.config["SQLALCHEMY_DATABASE_URI"] = database_url
db = SQLAlchemy(app)


class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    kyc_status = db.Column(db.String(20), default="not_started")


class Beneficiary(db.Model):
    __tablename__ = "beneficiaries"
    __table_args__ = (
        db.UniqueConstraint("user_id", "bank_code", "account_number",
                            name="uq_beneficiary_account"),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    name = db.Column(db.String(150), nullable=False)      # name returned by the bank
    category = db.Column(db.String(30), nullable=False)
    bank_name = db.Column(db.String(100), nullable=False)
    bank_code = db.Column(db.String(10), nullable=False)
    account_number = db.Column(db.String(10), nullable=False)
    narration = db.Column(db.String(100))
    recipient_code = db.Column(db.String(50))             # Paystack's id for this account
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Rule(db.Model):
    __tablename__ = "rules"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    beneficiary_id = db.Column(db.Integer, db.ForeignKey("beneficiaries.id"))
    label = db.Column(db.String(100), nullable=False)
    rule_type = db.Column(db.String(10), nullable=False)   # "percent" or "fixed"
    value = db.Column(db.BigInteger, nullable=False)         # 10 (percent) or kobo (fixed)
    priority = db.Column(db.Integer, default=1)
    is_active = db.Column(db.Boolean, default=True)



class Transaction(db.Model):
    __tablename__ = "transactions"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    rule_id = db.Column(db.Integer, db.ForeignKey("rules.id"))
    amount_kobo = db.Column(db.BigInteger, nullable=False)
    status = db.Column(db.String(20), default="pending")
    reference = db.Column(db.String(64), unique=True, nullable=False)
    description = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class LedgerAccount(db.Model):
    __tablename__ = "ledger_accounts"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))  # empty = system account
    kind = db.Column(db.String(20), nullable=False)  # salary, wallet, external_in, external_out
    name = db.Column(db.String(100), nullable=False)


class Journal(db.Model):
    __tablename__ = "journals"
    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(64), unique=True, nullable=False)
    kind = db.Column(db.String(30), nullable=False)
    description = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class LedgerEntry(db.Model):
    __tablename__ = "ledger_entries"
    id = db.Column(db.Integer, primary_key=True)
    journal_id = db.Column(db.Integer, db.ForeignKey("journals.id"), nullable=False)
    account_id = db.Column(db.Integer, db.ForeignKey("ledger_accounts.id"), nullable=False)
    amount_kobo = db.Column(db.BigInteger, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Wallet(db.Model):
    __tablename__ = "wallets"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    ledger_account_id = db.Column(db.Integer, db.ForeignKey("ledger_accounts.id"), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    category = db.Column(db.String(30), nullable=False)
    target_kobo = db.Column(db.BigInteger)
    color = db.Column(db.String(10), default="blue")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


def get_system_account(kind):
    account = LedgerAccount.query.filter_by(kind=kind, user_id=None).first()
    if account is None:
        account = LedgerAccount(kind=kind, name=kind.replace("_", " ").title())
        db.session.add(account)
        db.session.flush()
    return account


def get_salary_account(user_id):
    account = LedgerAccount.query.filter_by(user_id=user_id, kind="salary").first()
    if account is None:
        account = LedgerAccount(user_id=user_id, kind="salary", name="Salary account")
        db.session.add(account)
        db.session.flush()
    return account


def post_journal(reference, kind, description, lines):
    if len(lines) < 2:
        raise ValueError("A journal needs at least two lines.")

    total = 0
    for account_id, amount in lines:
        if not isinstance(amount, int) or isinstance(amount, bool) or amount == 0:
            raise ValueError("Amounts must be non-zero whole numbers (kobo).")
        total += amount

    if total != 0:
        raise ValueError(f"Journal does not balance: off by {total} kobo.")

    journal = Journal(reference=reference, kind=kind, description=description)
    db.session.add(journal)
    db.session.flush()

    for account_id, amount in lines:
        db.session.add(
            LedgerEntry(journal_id=journal.id, account_id=account_id, amount_kobo=amount)
        )
    db.session.flush()
    return journal


def get_balance(account_id):
    total = (
        db.session.query(db.func.coalesce(db.func.sum(LedgerEntry.amount_kobo), 0))
        .filter(LedgerEntry.account_id == account_id)
        .scalar()
    )
    return int(total)


with app.app_context():
    db.create_all()

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user_id = session.get("user_id")
        if user_id is None or db.session.get(User, user_id) is None:
            session.clear()
            flash("Please log in first.")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped

BENEFICIARY_CATEGORIES = ["Family", "Personal", "Rent", "Utilities", "Education", "Bills", "Other"]



@app.template_filter("mask")
def mask(account_number):
    return "*****" + account_number[-4:]

@app.template_filter("naira")
def naira(kobo):
    sign = "-" if kobo < 0 else ""
    whole, cents = divmod(abs(kobo), 100)
    return f"{sign}₦{whole:,}.{cents:02d}"

@app.route("/")
def home():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form["name"].strip()
        email = request.form["email"].strip().lower()
        password = request.form["password"]

        if not name or not email or len(password) < 8:
            flash("Fill every field. Password must be at least 8 characters.")
            return redirect(url_for("register"))

        if User.query.filter_by(email=email).first():
            flash("That email is already registered.")
            return redirect(url_for("register"))

        user = User(
            name=name,
            email=email,
            password_hash=generate_password_hash(password),
        )
        db.session.add(user)
        db.session.flush()
        get_salary_account(user.id)
        db.session.commit()

        flash("Account created! Please log in.")
        return redirect(url_for("login"))

    return render_template("register.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        password = request.form["password"]

        user = User.query.filter_by(email=email).first()

        if user is None or not check_password_hash(user.password_hash, password):
            flash("Invalid email or password.")
            return redirect(url_for("login"))

        session.clear()
        session["user_id"] = user.id
        return redirect(url_for("dashboard"))

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.")
    return redirect(url_for("login"))



@app.route("/dashboard")
@login_required
def dashboard():
    user = db.session.get(User, session["user_id"])
    salary = get_salary_account(user.id)
    db.session.commit()
    balance = get_balance(salary.id)

    now = datetime.utcnow()
    hour = (now.hour + 1) % 24  # Lagos is UTC+1
    greeting = "Good Morning" if hour < 12 else "Good Afternoon" if hour < 17 else "Good Evening"
    return render_template("dashboard.html", user=user, balance=balance, greeting=greeting, today=now.strftime("%A, %B %d, %Y"))



WALLET_CATEGORIES = ["Savings", "Emergency", "Rent", "Bills", "Education", "Travel", "Investment", "Other"]
WALLET_COLORS = ["green", "orange", "purple", "blue"]


def current_user():
    return db.session.get(User, session["user_id"])


def naira_to_kobo(text):
    try:
        value = Decimal(text.replace(",", "").strip())
    except InvalidOperation:
        raise ValueError("Enter a valid amount.")
    if value <= 0 or value.as_tuple().exponent < -2:
        raise ValueError("Amount must be positive with at most 2 decimal places.")
    return int(value * 100)


@app.route("/destinations")
@login_required
def destinations():
    user = current_user()
    wallets = Wallet.query.filter_by(user_id=user.id).order_by(Wallet.created_at).all()
    cards = []
    for w in wallets:
        balance = get_balance(w.ledger_account_id)
        progress = min(100, balance * 100 // w.target_kobo) if w.target_kobo else None
        cards.append({"wallet": w, "balance": balance, "progress": progress})
    return render_template("destinations.html", user=user, cards=cards)


@app.route("/wallets/new", methods=["GET", "POST"])
@login_required
def wallet_new():
    user = current_user()
    if request.method == "POST":
        name = request.form["name"].strip()
        category = request.form["category"]
        color = request.form.get("color", "blue")
        no_target = request.form.get("no_target") == "on"
        target = None
        try:
            if not name:
                raise ValueError("Give the wallet a name.")
            if category not in WALLET_CATEGORIES:
                raise ValueError("Pick a category.")
            if color not in WALLET_COLORS:
                color = "blue"
            if not no_target:
                target = naira_to_kobo(request.form["target"])
        except ValueError as error:
            flash(str(error))
            return redirect(url_for("wallet_new"))

        account = LedgerAccount(user_id=user.id, kind="wallet", name=name)
        db.session.add(account)
        db.session.flush()
        db.session.add(Wallet(user_id=user.id, ledger_account_id=account.id, name=name, category=category, target_kobo=target, color=color))
        db.session.commit()
        flash("Wallet created.")
        return redirect(url_for("destinations"))

    return render_template("wallet_new.html", user=user, categories=WALLET_CATEGORIES, colors=WALLET_COLORS)


@app.route("/beneficiaries")
@login_required
def beneficiaries():
    user = current_user()
    items = (Beneficiary.query.filter_by(user_id=user.id)
             .order_by(Beneficiary.created_at.desc()).all())
    return render_template("beneficiaries.html", user=user, items=items)


@app.route("/beneficiaries/new", methods=["GET", "POST"])
@login_required
def beneficiary_new():
    user = current_user()
    try:
        banks = paystack.list_banks()
    except paystack.PaystackError as error:
        flash(str(error))
        return redirect(url_for("beneficiaries"))

    form = {"bank_code": "", "account_number": "", "category": "", "narration": ""}
    resolved = None

    if request.method == "POST":
        form = {key: request.form.get(key, "").strip() for key in form}
        bank = next((b for b in banks if b["code"] == form["bank_code"]), None)
        try:
            if bank is None:
                raise ValueError("Choose a bank.")
            if not (form["account_number"].isdigit() and len(form["account_number"]) == 10):
                raise ValueError("Account number must be exactly 10 digits.")
            if form["category"] not in BENEFICIARY_CATEGORIES:
                raise ValueError("Pick a category.")
            if len(form["narration"]) > 100:
                raise ValueError("Narration is too long (100 characters max).")
            if Beneficiary.query.filter_by(user_id=user.id, bank_code=bank["code"],
                                           account_number=form["account_number"]).first():
                raise ValueError("You already saved this account.")

            resolved = paystack.resolve_account(form["account_number"], bank["code"])

            if request.form.get("action") == "save":
                if request.form.get("confirmed_name") != resolved:
                    raise ValueError("Account details changed. Please verify again.")
                code = paystack.create_recipient(resolved, form["account_number"], bank["code"])
                db.session.add(Beneficiary(
                    user_id=user.id, name=resolved, category=form["category"],
                    bank_name=bank["name"], bank_code=bank["code"],
                    account_number=form["account_number"],
                    narration=form["narration"] or None, recipient_code=code))
                db.session.commit()
                flash(f"Beneficiary saved: {resolved}")
                return redirect(url_for("beneficiaries"))
        except (ValueError, paystack.PaystackError) as error:
            flash(str(error))
            resolved = None

    return render_template("beneficiary_new.html", user=user, banks=banks,
                           categories=BENEFICIARY_CATEGORIES, form=form, resolved=resolved)

@app.route("/health")
def health():
    return {
        "status": "ok",
        "paystack_configured": bool(os.environ.get("PAYSTACK_SECRET_KEY")),
        "dojah_configured": bool(os.environ.get("DOJAH_SECRET_KEY")
                                 and os.environ.get("DOJAH_APP_ID")),
    }


if __name__ == "__main__":
    app.run(debug=True)















