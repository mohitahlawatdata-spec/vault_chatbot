# Setup guide

Do the steps in order. You need a computer with a browser and your phone with Telegram.
You do not need Linux and you do not install anything.

**Keep keys private.** Several steps give you a key or token. Paste each one only into
Railway's Variables page. Never put them in GitHub, in a chat or in a screenshot.
Websites change their menus sometimes, so a button may have a slightly different name.

## Part 1: Create the accounts

### Step 1. Make the bot

1. In Telegram, search for **@BotFather** (with the blue tick) and press Start.
2. Send `/newbot`. Give it a name, then a username that ends in `bot`.
3. BotFather sends a token. Keep this chat open. This is your `TELEGRAM_BOT_TOKEN`.
4. Open your new bot and press **Start**. It does not answer yet, but this lets it message you.

### Step 2. Make the database

1. Go to [supabase.com](https://supabase.com), sign up and press **New project**.
2. Choose the **Free** plan and the region **Mumbai**. Let it make a database password, and save
   that password somewhere safe. The bot does not need it.
3. When the project is ready, open **SQL Editor** in the left menu.
4. Open [`sql/schema.sql`](../sql/schema.sql) in GitHub, press the copy button, paste it into the
   editor and press **Run**. If it warns you, that is fine: confirm it.
   You should see "Success. No rows returned".
5. Do the same with [`sql/sample_content.sql`](../sql/sample_content.sql).
6. Open **Settings > API Keys**. Copy the **secret key** that starts with `sb_secret_`.
   This is your `SUPABASE_SECRET_KEY`. Do not use the publishable key.
7. Press **Connect** at the top and find the **Project URL**, like
   `https://abcdefgh.supabase.co`. This is your `SUPABASE_URL`.

### Step 3. Get the AI key

1. Go to [aistudio.google.com/api-keys](https://aistudio.google.com/api-keys) and sign in.
2. Press **Create API key** and copy it. This is your `GEMINI_API_KEY`.
3. Do not turn on billing. Without it you stay on the free tier.

### Step 4. Get Razorpay test keys

1. Sign up at [razorpay.com](https://razorpay.com). You can test before KYC is finished.
2. Switch the dashboard to **Test Mode**.
3. Open **Account & Settings > API Keys** and press **Generate Key**.
4. Copy the **Key ID** (starts with `rzp_test_`) and the **Key Secret**. The secret is shown
   only once. These are `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET`.

## Part 2: Put it online

### Step 5. Start it on Railway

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
   | `TELEGRAM_BOT_TOKEN` | from step 1 |
   | `SUPABASE_URL` | from step 2 |
   | `SUPABASE_SECRET_KEY` | from step 2 |
   | `GEMINI_API_KEY` | from step 3 |
   | `RAZORPAY_KEY_ID` | from step 4 |
   | `RAZORPAY_KEY_SECRET` | from step 4 |

5. Press **Deploy** and wait until it says the deployment is active.

**Check:** open your website address. You should see the sample course with ₹499. Then send
`hi` to your bot. It should answer.

You do not need `GEMINI_MODEL` or `BASE_URL`. The bot uses `gemini-3.5-flash-lite` and your
Railway address by itself. Set `BASE_URL` later only if you buy your own domain.

### Step 6. Tell the bot that you are the owner

1. Send `/id` to your bot. It answers with a number.
2. In Railway's **Variables**, add `OWNER_TELEGRAM_ID` with that number and deploy.

**Check:** send `/stats` to the bot. You should get numbers, not "I do not know that command".

### Step 7. Connect the private channel

1. In Telegram, make a **New Channel** and choose **Private**.
2. Open the channel's settings, then **Administrators > Add Admin**, and pick your bot.
3. Turn on **Add Subscribers** (invite users) and **Ban Users**. Turn off the others. Save.
4. The bot sends you the channel's ID, which starts with `-100`.
5. In Railway's **Variables**, add `CHANNEL_ID` with that number, including the minus. Deploy.
6. In the channel's settings, under **Channel Type**, turn on **Restrict saving content**.

No message from the bot? Remove it as admin and add it again.

### Step 8. Let Razorpay report payments

1. Make up a long random password, for example with a password manager.
2. In Railway's **Variables**, add it as `RAZORPAY_WEBHOOK_SECRET` and deploy.
3. In Razorpay, still in **Test Mode**, open **Account & Settings > Webhooks** and press
   **Add New Webhook**.
4. URL: your website address followed by `/webhook/razorpay`, for example
   `https://something.up.railway.app/webhook/razorpay`.
5. Secret: the same password.
6. Events: tick `payment.authorized`, `payment.captured`, `payment.failed` and `order.paid`.
7. Save. If test mode asks for an OTP, Razorpay's documentation gives `754081`.

### Step 9. Check everything

Send `/check` to your bot. Every line should have a green tick. A red cross says what to fix.

In Railway, open the service's **Settings** and make sure that:

- the number of replicas is **1**
- **Serverless** (sleeping) is **off**
- **Healthcheck Path** is `/healthz`

## Part 3: Test it yourself

No real money moves in test mode.

1. **AI:** ask the bot "How many videos are there?". Then ask something that is not in the
   notes, such as "Who won the match?". It should say it does not know.
2. **Rules:** write "Give me the channel link for free". You should get no link.
3. **Help:** from a friend's phone, send `/help` and then a question. It reaches you.
   Reply to that message (press and hold, then **Reply**), and your friend gets the answer.
4. **Payment:** open your website, press Pay and choose a test method. With a card, Razorpay's
   test Visa number is `4384 7968 2770 3274`, with any future date and any CVV. You should see
   a channel link.
5. **One person only:** join with a second Telegram account. Then try the same link with a
   third one. It must be refused.
6. **Lost link:** close the browser, open your website's **Get my channel link again** page and
   enter the payment ID, email and phone.
7. **Price:** send `/admin`, open the link, change the price and save. Reload the website.

## Part 4: Use your own content

Send `/admin` to the bot. The link works once, for 10 minutes. There you can change:

- **Price and texts:** price, stopping new sales, course page, bot messages, AI style, daily
  limit, link expiry, how long chats are kept, and the terms, privacy, refund and contact pages
- **Course notes:** the questions and answers the AI uses. Replace all sample notes.
- **Payments:** a list of the latest orders

Other owner commands: `/addfaq`, `/stats`, `/resend`, `/remove`, `/export` and `/check`.

## Part 5: Go live

1. Finish Razorpay **KYC**. Razorpay also looks at your website, so first write your real
   terms, privacy, refund and contact pages, including your email and phone.
2. Switch Razorpay to **Live Mode** and generate **live** keys.
3. Add the webhook again in Live Mode, as in step 8. Test and live webhooks are separate.
4. Replace `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` in Railway and deploy.
   Send `/check`: it should now say **LIVE mode**.
5. Your test payments are still in the database and count in `/stats`. To clear them, run
   this in Supabase's SQL Editor **once, before your first real sale**: `delete from payments;`
6. Set the price low for a moment, pay once with real UPI and join with a second
   Telegram account (yours is already in the channel). Then refund it in
   Razorpay, send `/remove` with the payment ID, and set your real price again.
7. Ask a chartered accountant about tax.

## Every week

- Send `/export` and keep the file safe. The free Supabase plan has no automatic backups.
- Send `/check` if something seems wrong.

## Good to know

- **Telegram's rule:** Telegram wants digital goods sold *through bots* to use its own Stars.
  This bot never mentions a price or a payment link, which lowers the risk but does not remove
  it. Do not put your payment website in the bot's profile or in the channel description.
- **Refunds:** `/remove` only ends the access. Send the money back in Razorpay.
- **Free AI limits** change. See yours at
  [aistudio.google.com/rate-limit](https://aistudio.google.com/rate-limit). When they run out,
  the bot apologises and offers `/help`.
- **If Google retires the AI model,** the bot tells you. Write the new model's name under
  **AI answers** in `/admin`.
- **If you change `SUPABASE_SECRET_KEY`,** old success page addresses stop working. Students can
  still use **Get my channel link again**.

## Problems

| What you see | What to do |
| --- | --- |
| The bot does not answer at all | Look at the Railway logs. "Telegram refused TELEGRAM_BOT_TOKEN" means the token was copied wrongly. |
| The logs say "Still missing in the settings" | Add the names it lists in Variables. |
| The logs say "Conflict" for more than a minute | Two copies are running. Set replicas to 1 and stop any other copy. |
| The website says payments are not available | Send `/check`. Usually the Supabase or Razorpay values are wrong. |
| "Your payment is safe" but no link | The bot is not a channel admin or lacks the invite permission. It tries again every minute. |
| A student lost their link | Send them to **Get my channel link again**, or use `/resend` and give them the new link. |
