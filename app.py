import csv
import io
import uuid
import engine
import dojah
from flask import Flask, render_template, request, redirect, url_for, flash, session, Response
import os

import calendar
import mailer

import paystack
from decimal import Decimal, InvalidOperation
from functools import wraps
import calendar
import mailer
from datetime import datetime, date
from flask import Flask, render_template, request, redirect, url_for, flash, session
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from dotenv import load_dotenv
load_dotenv()


app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-only-change-later")
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SECURE"] = bool(os.environ.get("RENDER"))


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
    kyc_last4 = db.Column(db.String(4))
    kyc_name = db.Column(db.String(150))
    salary_day = db.Column(db.Integer)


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
    wallet_id = db.Column(db.Integer, db.ForeignKey("wallets.id"))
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


class SalaryPayment(db.Model):
    __tablename__ = "salary_payments"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    amount_kobo = db.Column(db.BigInteger, nullable=False)
    reference = db.Column(db.String(64), unique=True, nullable=False)
    source = db.Column(db.String(20), default="simulated")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class SplitExecution(db.Model):
    __tablename__ = "split_executions"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    salary_payment_id = db.Column(db.Integer, db.ForeignKey("salary_payments.id"),
                                  unique=True, nullable=False)
    trigger = db.Column(db.String(10), nullable=False)
    status = db.Column(db.String(30), nullable=False)
    allocated_kobo = db.Column(db.BigInteger, default=0)
    remaining_kobo = db.Column(db.BigInteger, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    items = db.relationship("ExecutionItem", order_by="ExecutionItem.id")


class ExecutionItem(db.Model):
    __tablename__ = "execution_items"
    id = db.Column(db.Integer, primary_key=True)
    execution_id = db.Column(db.Integer, db.ForeignKey("split_executions.id"), nullable=False)
    rule_label = db.Column(db.String(100))
    destination = db.Column(db.String(160))
    requested_kobo = db.Column(db.BigInteger, default=0)
    allocated_kobo = db.Column(db.BigInteger, default=0)
    status = db.Column(db.String(30))
    reason = db.Column(db.String(100))
    reference = db.Column(db.String(64))

class Notification(db.Model):
    __tablename__ = "notifications"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    message = db.Column(db.String(300), nullable=False)
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class AuditLog(db.Model):
    __tablename__ = "audit_log"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    action = db.Column(db.String(50), nullable=False)
    detail = db.Column(db.String(200))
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

def audit(user_id, action, detail=""):
    db.session.add(AuditLog(user_id=user_id, action=action, detail=detail[:200]))


def notify(user_id, message):
    db.session.add(Notification(user_id=user_id, message=message[:300]))


def next_expected_date(day):
    if not day:
        return None
    today = date.today()
    year, month = today.year, today.month
    for _ in range(2):
        last = calendar.monthrange(year, month)[1]
        candidate = date(year, month, min(day, last))
        if candidate >= today:
            return candidate
        month += 1
        if month == 13:
            month, year = 1, year + 1
    return candidate


@app.context_processor
def inject_unread():
    uid = session.get("user_id")
    if not uid:
        return {}
    return {"unread_count": Notification.query.filter_by(user_id=uid, is_read=False).count()}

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
    user = current_user()
    salary_account = get_salary_account(user.id)
    db.session.commit()
    balance = get_balance(salary_account.id)

    wallets = Wallet.query.filter_by(user_id=user.id).all()
    wallet_total = sum(get_balance(w.ledger_account_id) for w in wallets)
    last = (SplitExecution.query.filter_by(user_id=user.id)
            .order_by(SplitExecution.id.desc()).first())
    rules_count = Rule.query.filter_by(user_id=user.id, is_active=True).count()
    recent = (db.session.query(ExecutionItem, SplitExecution)
              .join(SplitExecution, SplitExecution.id == ExecutionItem.execution_id)
              .filter(SplitExecution.user_id == user.id)
              .order_by(ExecutionItem.id.desc()).limit(5).all())

    now = datetime.utcnow()
    hour = (now.hour + 1) % 24  # Lagos is UTC+1
    greeting = "Good Morning" if hour < 12 else "Good Afternoon" if hour < 17 else "Good Evening"
    return render_template(
        "dashboard.html", user=user, balance=balance, greeting=greeting,
        today=now.strftime("%A, %B %d, %Y"), wallet_total=wallet_total,
        wallet_count=len(wallets), last_allocated=last.allocated_kobo if last else 0,
        rules_count=rules_count, recent=recent,
        next_date=next_expected_date(user.salary_day))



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

    form = {"bank_code": "", "account_number": "", "category": "",
            "narration": "", "manual_name": ""}
    resolved = None
    manual_allowed = False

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

            try:
                resolved = paystack.resolve_account(form["account_number"], bank["code"])
            except paystack.ResolveLimitError:
                if not paystack.is_test_mode():
                    raise paystack.PaystackError("Bank lookup is unavailable. Try again later.")
                manual_allowed = True
                name = form["manual_name"]
                if len(name) < 2:
                    raise ValueError("The sandbox bank-lookup limit is reached for today. "
                                     "Type the account name below to continue (test mode only).")
                resolved = name[:100] + " (unverified, sandbox)"

            if request.form.get("action") == "save":
                if request.form.get("confirmed_name") != resolved:
                    raise ValueError("Account details changed. Please verify again.")
                code = paystack.create_recipient(resolved.replace(" (unverified, sandbox)", ""),
                                                 form["account_number"], bank["code"])
                db.session.add(Beneficiary(
                    user_id=user.id, name=resolved, category=form["category"],
                    bank_name=bank["name"], bank_code=bank["code"],
                    account_number=form["account_number"],
                    narration=form["narration"] or None, recipient_code=code))
                audit(user.id, "beneficiary_added", f"{bank['name']} ending {form['account_number'][-4:]}")
                db.session.commit()
                flash(f"Beneficiary saved: {resolved}")
                return redirect(url_for("beneficiaries"))
        except (ValueError, paystack.PaystackError) as error:
            flash(str(error))
            resolved = None

    return render_template("beneficiary_new.html", user=user, banks=banks,
                           categories=BENEFICIARY_CATEGORIES, form=form,
                           resolved=resolved, manual_allowed=manual_allowed)

@app.route("/health")
def health():
    return {
        "status": "ok",
        "paystack_configured": bool(os.environ.get("PAYSTACK_SECRET_KEY")),
        "dojah_configured": bool(os.environ.get("DOJAH_SECRET_KEY") and os.environ.get("DOJAH_APP_ID")),
        "email_configured": bool(os.environ.get("SMTP_PASSWORD")),
    }


def rule_destination(rule):
    if rule.wallet_id:
        wallet = db.session.get(Wallet, rule.wallet_id)
        return ("Wallet", wallet.name if wallet else "Deleted wallet")
    ben = db.session.get(Beneficiary, rule.beneficiary_id) if rule.beneficiary_id else None
    return ("Beneficiary", ben.name if ben else "Deleted beneficiary")

def run_split(user, payment, trigger):
    if user.kyc_status != "approved":
        raise ValueError("Complete KYC before money can be split or sent.")
    if SplitExecution.query.filter_by(salary_payment_id=payment.id).first():
        raise ValueError("This salary has already been split.")

    active = Rule.query.filter_by(user_id=user.id, is_active=True).all()
    plan = engine.calculate_split(payment.amount_kobo, [
        {"id": r.id, "rule_type": r.rule_type, "value": r.value, "priority": r.priority}
        for r in active])
    by_id = {r.id: r for r in active}
    salary_account = get_salary_account(user.id)

    execution = SplitExecution(user_id=user.id, salary_payment_id=payment.id,
                               trigger=trigger, status=plan["status"])
    db.session.add(execution)
    db.session.flush()

    rows = []
    for item in plan["items"]:
        rule = by_id[item["rule_id"]]
        kind, name = rule_destination(rule)
        status, reason, amount = item["status"], item["reason"], item["allocated_kobo"]
        ref = None

        if status == "allocated" and rule.wallet_id:
            wallet = db.session.get(Wallet, rule.wallet_id)
            ref = f"split-{execution.id}-rule-{rule.id}"
            post_journal(ref, "wallet_allocation", f"{rule.label} to {name}",
                         [(salary_account.id, -amount), (wallet.ledger_account_id, amount)])
        elif status == "allocated":
            ben = db.session.get(Beneficiary, rule.beneficiary_id) if rule.beneficiary_id else None
            ref = f"ps-split-{execution.id:06d}-rule-{rule.id:06d}"
            try:
                if ben is None or not ben.recipient_code:
                    raise paystack.PaystackError("Beneficiary is not available.")
                result = paystack.send_transfer(amount, ben.recipient_code, ref, rule.label)
                status = "success" if result == "success" else "pending"
                post_journal(ref, "beneficiary_transfer", f"{rule.label} to {name}",
                             [(salary_account.id, -amount),
                              (get_system_account("external_out").id, amount)])
            except paystack.PaystackError as error:
                status, reason, amount, ref = "failed", str(error)[:100], 0, None

        rows.append(ExecutionItem(
            execution_id=execution.id, rule_label=rule.label,
            destination=f"{kind}: {name}", requested_kobo=item["requested_kobo"],
            allocated_kobo=amount, status=status, reason=reason, reference=ref))

    db.session.add_all(rows)
    done = [r for r in rows if r.status in ("allocated", "success", "pending")]
    failed = [r for r in rows if r.status == "failed"]
    skipped = [r for r in rows if r.status == "skipped"]
    execution.allocated_kobo = sum(r.allocated_kobo for r in done)
    execution.remaining_kobo = payment.amount_kobo - execution.allocated_kobo
    if not rows:
        execution.status = "no_rules"
    elif len(done) == len(rows):
        execution.status = "successful"
    elif done:
        execution.status = "partially_completed"
    else:
        execution.status = "failed"

    summary = (f"Salary of {naira(payment.amount_kobo)} was split "
               f"({execution.status.replace('_', ' ')}): {naira(execution.allocated_kobo)} "
               f"allocated, {naira(execution.remaining_kobo)} remaining.")
    notify(user.id, summary)
    lines = [summary]
    for r in failed:
        text = f"Transfer failed for {r.destination}: {r.reason}"
        notify(user.id, text)
        lines.append(text)
    for r in skipped:
        lines.append(f"Skipped: {r.rule_label} ({(r.reason or '').replace('_', ' ')})")
    audit(user.id, "split_run", f"payment {payment.id}, {trigger}, {execution.status}")
    db.session.commit()

    mailer.send_email_async(user.email, "PaySplit: your salary was split", "\n".join(lines))
    return execution


@app.route("/kyc", methods=["GET", "POST"])
@login_required
def kyc():
    user = current_user()
    if request.method == "POST":
        id_type = request.form.get("id_type")
        number = request.form.get("number", "").strip()
        try:
            if id_type not in ("bvn", "nin"):
                raise ValueError("Choose BVN or NIN.")
            if not (number.isdigit() and len(number) == 11):
                raise ValueError("BVN and NIN are exactly 11 digits.")
            entity = dojah.lookup_bvn(number) if id_type == "bvn" else dojah.lookup_nin(number)
            full_name = f"{entity.get('first_name', '')} {entity.get('last_name', '')}".strip()
            user.kyc_status = "approved"
            user.kyc_last4 = number[-4:]
            user.kyc_name = full_name or None
            audit(user.id, "kyc_approved", f"ID ending {number[-4:]}")
            notify(user.id, "Your identity was verified. You can now split and send money.")
            db.session.commit()
            flash("Identity verified.")
            return redirect(url_for("dashboard"))
        except (ValueError, dojah.DojahError) as error:
            flash(str(error))
            return redirect(url_for("kyc"))
    return render_template("kyc.html", user=user)


@app.route("/rules")
@login_required
def rules_list():
    user = current_user()
    items = Rule.query.filter_by(user_id=user.id).order_by(Rule.priority, Rule.id).all()
    rows = [{"rule": r, "dest": rule_destination(r)} for r in items]
    return render_template("rules.html", user=user, rows=rows)


@app.route("/rules/new", methods=["GET", "POST"])
@login_required
def rule_new():
    user = current_user()
    wallets = Wallet.query.filter_by(user_id=user.id).all()
    bens = Beneficiary.query.filter_by(user_id=user.id).all()
    if request.method == "POST":
        label = request.form.get("label", "").strip()
        dest = request.form.get("destination", "")
        method = request.form.get("method")
        raw = request.form.get("value", "").strip()
        try:
            priority = int(request.form.get("priority", "1"))
        except ValueError:
            priority = 0
        try:
            if not label:
                raise ValueError("Give the rule a name.")
            if not 1 <= priority <= 10:
                raise ValueError("Priority must be from 1 to 10.")
            kind, _, ident = dest.partition(":")
            if not ident.isdigit():
                raise ValueError("Choose a destination.")
            ident = int(ident)
            wallet_id = beneficiary_id = None
            if kind == "w" and any(w.id == ident for w in wallets):
                wallet_id = ident
            elif kind == "b" and any(b.id == ident for b in bens):
                beneficiary_id = ident
            else:
                raise ValueError("Choose a destination.")
            if Rule.query.filter_by(user_id=user.id, wallet_id=wallet_id,
                                    beneficiary_id=beneficiary_id).first():
                raise ValueError("That destination already has a rule.")
            if method == "percent":
                if not (raw.isdigit() and 1 <= int(raw) <= 100):
                    raise ValueError("Percent must be a whole number from 1 to 100.")
                value = int(raw)
                used = sum(r.value for r in Rule.query.filter_by(
                    user_id=user.id, rule_type="percent", is_active=True))
                if used + value > 100:
                    raise ValueError("Your percentage rules would add up to more than 100%.")
            elif method == "fixed":
                value = naira_to_kobo(raw)
            else:
                raise ValueError("Choose fixed amount or percentage.")
        except ValueError as error:
            flash(str(error))
            return redirect(url_for("rule_new"))

        db.session.add(Rule(user_id=user.id, wallet_id=wallet_id,
                            beneficiary_id=beneficiary_id, label=label,
                            rule_type=method, value=value, priority=priority))
        audit(user.id, "rule_created", label)
        db.session.commit()
        flash("Rule created.")
        return redirect(url_for("rules_list"))
    return render_template("rule_new.html", user=user, wallets=wallets, bens=bens)


@app.route("/rules/<int:rule_id>/toggle", methods=["POST"])
@login_required
def rule_toggle(rule_id):
    rule = Rule.query.filter_by(id=rule_id, user_id=session["user_id"]).first_or_404()
    rule.is_active = not rule.is_active
    db.session.commit()
    return redirect(url_for("rules_list"))


@app.route("/rules/<int:rule_id>/delete", methods=["POST"])
@login_required
def rule_delete(rule_id):
    rule = Rule.query.filter_by(id=rule_id, user_id=session["user_id"]).first_or_404()
    db.session.delete(rule)
    audit(rule.user_id, "rule_deleted", rule.label)
    db.session.commit()
    return redirect(url_for("rules_list"))


@app.route("/salary", methods=["GET", "POST"])
@login_required
def salary():
    user = current_user()
    if request.method == "POST":
        try:
            amount = naira_to_kobo(request.form.get("amount", ""))
        except ValueError as error:
            flash(str(error))
            return redirect(url_for("salary"))
        reference = f"sim-{uuid.uuid4().hex[:16]}"
        payment = SalaryPayment(user_id=user.id, amount_kobo=amount,
                                reference=reference, source="simulated")
        db.session.add(payment)
        db.session.flush()
        post_journal(f"salary-{reference}", "salary_in",
                     "Salary received (simulated pay-in)",
                     [(get_system_account("external_in").id, -amount),
                      (get_salary_account(user.id).id, amount)])
        db.session.commit()
        try:
            run_split(user, payment, "auto")
            flash("Salary received and split.")
        except ValueError as error:
            db.session.rollback()
            flash(f"Salary received. {error}")
        return redirect(url_for("salary"))

    payments = (SalaryPayment.query.filter_by(user_id=user.id)
                .order_by(SalaryPayment.id.desc()).all())
    executions = {e.salary_payment_id: e
                  for e in SplitExecution.query.filter_by(user_id=user.id).all()}
    return render_template("salary.html", user=user, payments=payments,
                           executions=executions)


@app.route("/salary/<int:payment_id>/run", methods=["POST"])
@login_required
def salary_run(payment_id):
    user = current_user()
    payment = SalaryPayment.query.filter_by(id=payment_id, user_id=user.id).first_or_404()
    try:
        run_split(user, payment, "manual")
        flash("Split completed.")
    except ValueError as error:
        db.session.rollback()
        flash(str(error))
    return redirect(url_for("salary"))


def user_ledger_rows(user):
    salary_account = get_salary_account(user.id)
    return (db.session.query(LedgerEntry, Journal)
            .join(Journal, Journal.id == LedgerEntry.journal_id)
            .filter(LedgerEntry.account_id == salary_account.id)
            .order_by(LedgerEntry.id.desc()).all())


@app.route("/transactions")
@login_required
def transactions():
    user = current_user()
    return render_template("transactions.html", user=user, rows=user_ledger_rows(user))


@app.route("/transactions.csv")
@login_required
def transactions_csv():
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Reference", "Description", "Type", "Date", "Amount (NGN)"])
    for entry, journal in user_ledger_rows(current_user()):
        whole, cents = divmod(abs(entry.amount_kobo), 100)
        sign = "-" if entry.amount_kobo < 0 else ""
        description = journal.description or ""
        if description[:1] in ("=", "+", "-", "@"):
            description = "'" + description
        writer.writerow([journal.reference, description, journal.kind,
                         entry.created_at.strftime("%Y-%m-%d %H:%M"),
                         f"{sign}{whole}.{cents:02d}"])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition":
                             "attachment; filename=paysplit-statement.csv"})


@app.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    user = current_user()
    if request.method == "POST":
        action = request.form.get("action")
        try:
            if action == "profile":
                name = request.form.get("name", "").strip()
                raw_day = request.form.get("salary_day", "").strip()
                if not name:
                    raise ValueError("Name cannot be empty.")
                day = None
                if raw_day:
                    if not (raw_day.isdigit() and 1 <= int(raw_day) <= 31):
                        raise ValueError("Salary day must be from 1 to 31.")
                    day = int(raw_day)
                user.name = name[:100]
                user.salary_day = day
                audit(user.id, "profile_update")
                db.session.commit()
                flash("Settings saved.")
            elif action == "password":
                current = request.form.get("current", "")
                new = request.form.get("new", "")
                confirm = request.form.get("confirm", "")
                if not check_password_hash(user.password_hash, current):
                    raise ValueError("Current password is wrong.")
                if len(new) < 8:
                    raise ValueError("New password must be at least 8 characters.")
                if new != confirm:
                    raise ValueError("New passwords do not match.")
                user.password_hash = generate_password_hash(new)
                audit(user.id, "password_change")
                db.session.commit()
                flash("Password changed.")
        except ValueError as error:
            flash(str(error))
        return redirect(url_for("settings"))
    return render_template("settings.html", user=user,
                           next_date=next_expected_date(user.salary_day))


@app.route("/notifications")
@login_required
def notifications():
    user = current_user()
    items = (Notification.query.filter_by(user_id=user.id)
             .order_by(Notification.id.desc()).limit(50).all())
    rows = [(n, not n.is_read) for n in items]
    for n in items:
        n.is_read = True
    db.session.commit()
    return render_template("notifications.html", user=user, rows=rows)


@app.route("/receipt/<int:item_id>")
@login_required
def receipt(item_id):
    user = current_user()
    row = (db.session.query(ExecutionItem, SplitExecution)
           .join(SplitExecution, SplitExecution.id == ExecutionItem.execution_id)
           .filter(ExecutionItem.id == item_id, SplitExecution.user_id == user.id)
           .first_or_404())
    return render_template("receipt.html", user=user, item=row[0], execution=row[1])

if __name__ == "__main__":
    app.run(debug=True)















