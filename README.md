# Telegram course bot

A Telegram bot that answers students' questions about a course with AI, and a small
website where they pay once and get a private channel link for one person.

- **Set it up on Streamlit (free, for testing):** follow [docs/SETUP.md](docs/SETUP.md), one step at a time.
- **Sell to real students:** move to Railway with [docs/RAILWAY.md](docs/RAILWAY.md).
- **Change the price, texts, limits or course notes:** send `/admin` to your bot and open
  the link. No code and no restart needed.

## What each part does

| File | Job |
| --- | --- |
| `streamlit_app.py` | Start file on Streamlit |
| `app/st_student.py`, `app/st_owner.py` | The Streamlit pages for students and for the owner |
| `app/runtime.py` | Keeps one bot running behind the Streamlit pages |
| `app/main.py` | Start file on Railway |
| `app/web.py`, `app/admin.py` | The same pages for Railway, plus the Razorpay webhook |
| `app/shop.py` | Orders, payments and link recovery, shared by both websites |
| `app/services.py` | Connects the parts and starts the bot |
| `app/content.py` | Every setting the owner can change, with its starting value |
| `app/bot.py` | Telegram commands and messages |
| `app/ai.py` | AI answers and the fixed rules the AI must follow |
| `app/payments.py` | Razorpay checks, invite links, `/resend` and `/remove` |
| `app/db.py` | Reads and writes the database |
| `sql/` | Creates the tables and adds sample course notes |

## Rules the code keeps

- The bot never sends a price button, payment link or UPI ID, even if one is saved in a text.
- The AI has no access to payments or links. It only writes text, and that text is checked.
- A payment counts only after Razorpay's signature or Razorpay's own server confirms it.
- The price comes from the database, never from the browser. Each order keeps the price it
  was made with, so changing the price does not break a payment in progress.
- One payment gives one link. The link is cancelled as soon as somebody joins with it.
- Run only one copy of the service. Two copies would fight over the same bot.

## Tests

GitHub runs the tests on every push. They use a real Postgres database and PostgREST (the
program behind Supabase's API), with stand-ins for Telegram, Razorpay and Gemini. To run them
yourself, set `TEST_DATABASE_URL` and `POSTGREST_BIN` as in `.github/workflows/tests.yml`:

```
pip install -r requirements-dev.txt
python -m pytest
```
