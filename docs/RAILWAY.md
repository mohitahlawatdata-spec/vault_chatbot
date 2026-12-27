# Move to Railway for real students

Do this after everything works in test mode with [SETUP.md](SETUP.md). Railway keeps the bot awake
all day and lets Razorpay report payments at once. It costs at least 5 US dollars a month.

You use the same accounts and values as before. The database stays the same, so your price, texts
and course notes come with you.

## Step 1. Start it on Railway

1. Go to [railway.com](https://railway.com), sign up with GitHub and choose the **Hobby** plan.
   It costs at least 5 US dollars a month. The free plan puts services to sleep, which stops the bot.
2. Press **New Project > Deploy from GitHub repo** and pick `vault_chatbot`.
   Let Railway access the repository if it asks.
3. Open the service, then **Settings > Networking**, and press **Generate Domain**.
   The address you get is your website. If it asks for a port, use `8080`.
4. Open **Variables** and add these, one by one:

   | Name | Value |
   | --- | --- |
   | `PORT` | `8080` |
   | `TELEGRAM_BOT_TOKEN` | your bot's token |
   | `SUPABASE_URL` | from Supabase |
   | `SUPABASE_SECRET_KEY` | from Supabase |
   | `GEMINI_API_KEY` | from Google |
   | `RAZORPAY_KEY_ID` | from Razorpay |
   | `RAZORPAY_KEY_SECRET` | from Razorpay |
   | `OWNER_TELEGRAM_ID` | your Telegram ID |
   | `CHANNEL_ID` | the channel's ID, with the minus |

5. **Stop the Streamlit app first:** delete it on share.streamlit.io. Two copies of one bot conflict.
6. Press **Deploy** and wait until it says the deployment is active.

**Check:** open your website address. You should see your course and price. Then send
`hi` to your bot. It should answer.

You do not need `GEMINI_MODEL` or `BASE_URL`. The bot uses `gemini-3.5-flash-lite` and your
Railway address by itself. Set `BASE_URL` later only if you buy your own domain.

## Step 2. Let Razorpay report payments

1. Make up a long random password, for example with a password manager.
2. In Railway's **Variables**, add it as `RAZORPAY_WEBHOOK_SECRET` and deploy.
3. In Razorpay, still in **Test Mode**, open **Account & Settings > Webhooks** and press
   **Add New Webhook**.
4. URL: your website address followed by `/webhook/razorpay`, for example
   `https://something.up.railway.app/webhook/razorpay`.
5. Secret: the same password.
6. Events: tick `payment.authorized`, `payment.captured`, `payment.failed` and `order.paid`.
7. Save. If test mode asks for an OTP, Razorpay's documentation gives `754081`.

## Step 3. Check everything

Send `/check` to your bot. Every line should have a green tick. A red cross says what to fix.

In Railway, open the service's **Settings** and make sure that:

- the number of replicas is **1**
- **Serverless** (sleeping) is **off**
- **Healthcheck Path** is `/healthz`

## Step 4. Go live

1. Finish Razorpay **KYC**. Razorpay also looks at your website, so first write your real
   terms, privacy, refund and contact pages, including your email and phone.
2. Switch Razorpay to **Live Mode** and generate **live** keys.
3. Add the webhook again in Live Mode, as in step 2. Test and live webhooks are separate.
4. Replace `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` in Railway and deploy.
   Send `/check`: it should now say **LIVE mode**.
5. Your test payments are still in the database and count in `/stats`. To clear them, run
   this in Supabase's SQL Editor **once, before your first real sale**: `delete from payments;`
6. Set the price low for a moment, pay once with real UPI and join with a second
   Telegram account (yours is already in the channel). Then refund it in
   Razorpay, send `/remove` with the payment ID, and set your real price again.
7. Ask a chartered accountant about tax.
