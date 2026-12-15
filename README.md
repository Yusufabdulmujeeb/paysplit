# PaySplit

PaySplit splits a user's salary into wallets and bank beneficiaries using rules the user sets (a fixed amount or a percentage, each with a priority). Every movement is written to a double-entry ledger, so balances always add up and nothing is created or lost.

- **Live app:** https://paysplit-1.onrender.com (the free tier sleeps, so the first load can take up to a minute)
- **Health check:** https://paysplit-1.onrender.com/health
- **Repository:** https://github.com/Yusufabdulmujeeb/paysplit
- **Demo video:** https://recordit.dev/record/19f792ac-47ef-4e76-a6b7-ecec532b4b23

## Try it (sandbox values)

1. Sign up with an email you can open, then log in.
2. Open **/kyc**, choose BVN and enter `22222222222` (or NIN `70123456789`). These are Dojah sandbox test values.
3. **Destination**: create a wallet. On the **Beneficiary** tab add a bank account (Zenith Bank, account `1000000001`, Paystack's test account). The app shows the account name returned by the bank before you confirm. If Paystack's daily sandbox lookup limit has been reached, the form lets you type the name yourself (see "Real and simulated").
4. **Split Rules**: add one rule per destination, for example 10% to the wallet and a fixed amount to the beneficiary.
5. Open **/salary** (linked from the dashboard and the Transactions page), enter an amount such as 600,000, and press **Receive salary and split**.
6. Review the split result, open a **Receipt**, check **Notifications**, then open **Transactions** and press **Export Statement CSV**.
7. In **Settings** you can set the expected payday (the dashboard then shows the next expected salary date) and change your password.

Try a small salary (for example 50,000) with the same rules to see a rule skipped for insufficient funds.

## What is built

| Area | What it does |
| --- | --- |
| Accounts | Sign up, log in, log out, change password. Passwords are hashed. Private pages reject anyone who is not logged in. |
| KYC | BVN or NIN lookup through the Dojah sandbox. Splitting and sending money are blocked until KYC is approved, checked on the server. Only the last 4 digits and the name are stored. |
| Wallets | Create wallets with a category, an optional target and a colour. The balance and target progress come from the ledger. |
| Beneficiaries | Paystack bank list and account-name lookup. The user confirms the name before saving. A Paystack transfer recipient is created. Account numbers are masked. |
| Split rules | Fixed or percentage, priority 1 to 10, one rule per destination, percentage rules cannot add up to more than 100%. Rules can be paused, resumed and deleted. |
| Split engine | A pure, tested function (`engine.py`). See "How the money logic works". |
| Ledger | Double-entry journals and entries. Balances are always summed from entries. |
| Salary and split run | A simulated pay-in credits the salary account. The split runs automatically, or manually with "Run split now". |
| Transfers | Beneficiary payouts are sent through Paystack's transfer API in test mode with a fixed reference per execution and rule. |
| Dashboard | Salary balance, last split allocation, total in wallets, expected next salary date (labelled as expected, not confirmed) and recent activity, all calculated from the ledger and split records. |
| Transactions and receipts | Ledger history, a CSV statement download, and a receipt page for each payment with a print or save-as-PDF button. |
| Notifications | In-app notifications for completed splits, failed transfers and KYC approval, plus an email summary of each split sent in the background over SMTP. If the email provider refuses delivery, the in-app notification is still recorded and the split is not affected. |
| Audit log | Sensitive actions (KYC approval, rule changes, beneficiary added, password change, split runs) are written to an audit table. |
| Health | `/health` reports whether the provider keys are configured (true or false only). |

## How the money logic works

- **Kobo, not naira.** All amounts are whole-number kobo stored as `BigInteger`. There are no floats, so there are no rounding surprises. The naira text a user types is parsed with `Decimal` and converted once.
- **Split engine (`engine.py`).**
  - Rules run in priority order (1 first). If two rules tie, the one created first runs first.
  - Percentage rules are always calculated from the **original salary**, not from what is left. The result is rounded **down**, so percentages can never add up to more than the salary.
  - A rule is paid in full or skipped. It is never partly paid. A skipped rule records the amount requested, the amount available and the reason (`insufficient_funds`).
  - Whatever is left stays in the salary account. It is never moved automatically.
  - Overall status: `successful`, `partially_completed`, `failed` or `no_rules`.
- **Double-entry ledger.** Every movement is a journal with at least two lines in signed kobo, and `post_journal` refuses any journal whose lines do not add up to exactly zero. Journal references are unique. Nothing is edited or deleted, and a mistake would be corrected by a new reversing journal.
- **Example.** Salary 600,000 with rules 10%, 100,000, 50,000 and 200,000 allocates 410,000 and leaves 190,000 in the salary account. With a salary of 150,000 the first two rules are paid and the last two are skipped, so the split is `partially_completed` with 35,000 left.

## Safety against double payment

- A salary payment can be split **once**: `split_executions.salary_payment_id` is unique, and the code also checks before running.
- Each Paystack transfer uses a fixed reference (`ps-split-<execution>-rule-<rule>`) and the ledger journal for it uses the same reference. A repeat cannot create a second record.
- If Paystack rejects or cannot be reached, the item is recorded as `failed` with a reason, no money is taken from the salary account for it, and the split is marked `partially_completed`.
- Money-moving actions check KYC on the server, so they cannot be bypassed by calling a URL directly.

## Security

- Passwords hashed with Werkzeug. Secrets (database URL, Paystack, Dojah and SMTP credentials) live only in environment variables. `.env`, the local database and the virtual environment are git-ignored.
- Every query for wallets, beneficiaries, rules, receipts and transactions is filtered by the logged-in user, so changing an id in the address bar shows nothing from another account.
- Server-side validation on every form (amounts, 10-digit account numbers, 11-digit BVN/NIN, category lists, priority range, salary day).
- Account numbers are masked in lists. BVN and NIN are never stored in full or logged.
- Session cookies are `HttpOnly` and `SameSite=Lax`, and `Secure` on the live site.
- CSV export guards against spreadsheet formula injection.
- Email is sent in a background thread, and only the error type is logged if it fails, never credentials or message contents.

## Real and simulated

| Real sandbox calls | Simulated |
| --- | --- |
| Dojah BVN and NIN lookup | The salary pay-in (a form credits the salary account instead of a bank transfer into a virtual account) |
| Paystack bank list, account-name lookup and transfer recipients | |
| Paystack test-mode transfer requests | |
| SMTP email notifications | |

- Paystack's test mode allows only 3 live bank-name lookups per day. The app remembers each lookup so saving does not use a second one. When the limit is still reached and a test key is used, the app lets the user type the account name, and the saved name is marked "(unverified, sandbox)". This fallback cannot trigger with a live key.

## Not built (known limitations)

I would rather list these than hide them.

- Paystack **webhooks** and a **dedicated virtual account** for the salary pay-in, so transfer results are not confirmed asynchronously. A transfer that Paystack reports as pending stays pending, and there is no reconciliation job yet.
- Liveness (selfie) check. KYC is the Dojah BVN/NIN lookup only.
- Scheduled pay-cycle runs. A split runs when salary is received or when "Run split now" is pressed, and the expected payday is shown as an estimate only.
- Admin screens, the setup pop-up and the Analytics screen from the Figma, and the dashboard chart and donut.
- Password reset by email, editing wallets, beneficiaries and rules, and deleting wallets and beneficiaries.
- CSRF tokens (cookies are `SameSite=Lax`), rate limiting, and server-generated PDF statements (receipts can be printed to PDF from the browser).
- Sender-specific rule conditions and scheduled modes were left out on purpose because the PRD marks them out of scope for v1.

## What I would build next

1. A Paystack webhook (signature checked, duplicate events ignored) and a dedicated virtual account, so salary arrives through a real pay-in event.
2. A scheduler that picks up confirmed salary with no split (missed-run recovery) and a reconciliation page that compares local transfer statuses with Paystack.
3. CSRF protection, rate limiting and password reset.
4. The remaining Figma screens (setup pop-up, analytics, admin pay-in) and the dashboard chart.
5. A database migration tool, so model changes no longer need the test database to be recreated.

## Run it locally

```
git clone https://github.com/Yusufabdulmujeeb/paysplit.git
cd paysplit
python -m venv venv
venv\Scripts\activate          # Mac/Linux: source venv/bin/activate
pip install -r requirements.txt
```

Create a `.env` file in the project folder (never commit it):

```
SECRET_KEY=any-long-random-string
PAYSTACK_SECRET_KEY=your_paystack_test_secret_key
DOJAH_APP_ID=your_dojah_app_id
DOJAH_SECRET_KEY=your_dojah_sandbox_secret_key
DOJAH_BASE_URL=https://sandbox.dojah.io
SMTP_HOST=your_smtp_host
SMTP_PORT=587
SMTP_USER=your_smtp_user
SMTP_PASSWORD=your_smtp_password
MAIL_FROM=your_sender_address
```

The SMTP lines are optional: without them the app still works and only skips the emails.

Then run `python app.py` and open http://127.0.0.1:5000. Without `DATABASE_URL` the app uses a local SQLite file. To use Postgres, set `DATABASE_URL` to your connection string.

Run the engine tests with `pip install pytest` and `python -m pytest -q`.

## Project structure

```
app.py            routes, models, ledger helpers, split run
engine.py         pure split engine (no database, no provider)
paystack.py       the only file that talks to Paystack
dojah.py          the only file that talks to Dojah
mailer.py         background email sender
test_engine.py    pytest tests for the engine
templates/        Jinja pages (base.html is the shared layout)
static/style.css  styles taken from the Figma (blue #33A7F5, Inter font)
```

## Deployment

Render (free web service) runs `gunicorn app:app` and installs from `requirements.txt`. The database is a Neon Postgres project, reached through the `postgresql+psycopg` driver. Environment variables set on Render: `DATABASE_URL`, `SECRET_KEY`, `PAYSTACK_SECRET_KEY`, `DOJAH_APP_ID`, `DOJAH_SECRET_KEY`, `DOJAH_BASE_URL` and the five `SMTP_*` / `MAIL_FROM` settings.

## Tool choices and why

| Tool | Why |
| --- | --- |
| Flask, Jinja, plain HTML and CSS | The smallest stack that delivers a full-stack app quickly, with no build step. The frontend follows the Figma colours, fonts and layout. |
| Flask-SQLAlchemy | One set of models works on SQLite locally and Postgres online. |
| Neon (Postgres) | Free and persistent. Render's free disk is wiped on every deploy, so SQLite is not safe there. |
| Render | Free hosting straight from GitHub, with environment variables for secrets. |
| Paystack test mode | A Nigerian payment sandbox with bank lookup, transfer recipients and transfers, with no real money. |
| Dojah sandbox | Nigerian BVN and NIN verification with fixed test data. |
| SMTP (Python `smtplib`) | Standard-library email with the provider supplied for the assessment, so no extra dependency. |
| `paystack.py`, `dojah.py` and `mailer.py` | Each provider sits behind one small file, so the engine and ledger never import a provider and a provider can be swapped without touching the core. |
| pytest | The split engine is the riskiest logic, so it is a pure function tested with the brief's worked example, a shortfall, tie-breaking, rounding and 500 random cases proving that the total never exceeds the salary. |
| gunicorn | A production web server, since Flask's built-in one is for development only. |

## Trade-offs

- I chose a **small, correct, deployed slice** over a wide, half-working one. The ledger, the engine, idempotent references and server-side KYC checks are complete and tested. The integrations that need a public webhook are listed above as next steps.
- The salary pay-in is simulated so the full flow (rules, split, ledger, transfer attempt, notifications, history) can be demonstrated end to end.
