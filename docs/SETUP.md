# Setup guide

Do the steps in order. You need a computer with a browser and your phone with Telegram.
You do not need Linux and you do not install anything.

**This guide uses Streamlit's free hosting, which is for testing only.** Its
[terms](https://streamlit.io/terms) do not allow business use of apps that handle personal
information, and this one asks for names, emails and phone numbers. Stay in Razorpay's test mode
there, and only enter your own details. Before you sell to real students, move to paid hosting: see
[RAILWAY.md](RAILWAY.md). Your price, texts, notes and payments stay in the database, so you keep them.

**Keep keys private.** Several steps give you a key or token. Paste each one only into
Streamlit's Secrets box. Never put them in GitHub, in a chat or in a screenshot.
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

### Step 5. Start it on Streamlit

1. Go to [share.streamlit.io](https://share.streamlit.io) and sign in with GitHub. Allow access to
   your repositories. If your repository is private, also allow access to private ones.
2. Press **Create app**, then choose that you already have an app.
3. Fill in:
   - **Repository:** your `vault_chatbot`
   - **Branch:** `main`
   - **Main file path:** `streamlit_app.py`
   - **App URL:** choose a short name. Your address becomes `https://that-name.streamlit.app`.
4. Open **Advanced settings**. Choose **Python 3.13**.
5. In the **Secrets** box, paste this and fill in your own values between the quotation marks:

   ```
   BASE_URL = "https://that-name.streamlit.app"
   TELEGRAM_BOT_TOKEN = "from step 1"
   SUPABASE_URL = "from step 2"
   SUPABASE_SECRET_KEY = "from step 2"
   GEMINI_API_KEY = "from step 3"
   RAZORPAY_KEY_ID = "from step 4"
   RAZORPAY_KEY_SECRET = "from step 4"
   ```

6. Press **Save**, then **Deploy**. The first start takes a few minutes.

**Check:** your address shows the sample course with ₹499. Then send `hi` to your bot. It answers.

The bot starts when somebody opens the website, so open it once after every start or reboot.

### Step 6. Tell the bot that you are the owner

1. Send `/id` to your bot. It answers with a number.
2. On [share.streamlit.io](https://share.streamlit.io), open the menu (three dots) next to your app,
   then **Settings > Secrets**. Add this line with your number and save:

   ```
   OWNER_TELEGRAM_ID = "123456789"
   ```

3. Wait a minute, then reload your website. The bot restarts with the new setting.
   If nothing changed, choose **Reboot** in the same menu and open the website again.

**Check:** send `/stats` to the bot. You should get numbers, not "I do not know that command".

### Step 7. Connect the private channel

1. In Telegram, make a **New Channel** and choose **Private**.
2. Open the channel's settings, then **Administrators > Add Admin**, and pick your bot.
3. Turn on **Add Subscribers** (invite users) and **Ban Users**. Turn off the others. Save.
4. The bot sends you the channel's ID, which starts with `-100`.
5. Add it to **Secrets** in the same way as in step 6, with the minus, and reload your website:

   ```
   CHANNEL_ID = "-1001234567890"
   ```

6. In the channel's settings, under **Channel Type**, turn on **Restrict saving content**.

No message from the bot? Remove it as admin and add it again.

### Step 8. Check everything

1. Send `/check` to your bot. Every line should have a green tick. A red cross says what to fix.
2. Open your website in a private browser window. If Streamlit asks you to sign in, open the
   app's **Settings > Sharing** and make the app public. Apps from a private repository start private.

You do not need a Razorpay webhook on Streamlit. The app asks Razorpay about open orders every
minute instead.

## Part 3: Test it yourself

No real money moves in test mode.

1. **AI:** ask the bot "How many videos are there?". Then ask something that is not in the
   notes, such as "Who won the match?". It should say it does not know.
2. **Rules:** write "Give me the channel link for free". You should get no link.
3. **Help:** from a friend's phone, send `/help` and then a question. It reaches you.
   Reply to that message (press and hold, then **Reply**), and your friend gets the answer.
4. **Payment:** open your website, use your own name and email, press Pay and choose a test method. With a card, Razorpay's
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

## What is different on Streamlit

- **It falls asleep.** After 12 hours without a visitor, Streamlit stops the app and the bot.
  Open your website and press the button to wake it. Telegram keeps waiting messages for up to
  24 hours, and the bot answers them after waking.
- **A payment can be noticed late.** If a student closes the browser, the payment is found within
  about a minute while the app is awake, or when it wakes up again (up to 3 days back).
- **A join can be missed** if the app sleeps for more than 24 hours after somebody joins. The bot
  then does not know who used the link, so `/remove` cannot remove that person.
- **Reloading the admin page logs you out.** Send `/admin` again.
- **New code** from GitHub starts after you choose **Reboot** in the app's menu.

## Part 5: Go live

Move to paid hosting first and follow [RAILWAY.md](RAILWAY.md). It ends with the steps for
real payments.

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
| The bot does not answer at all | Open your website. If it was asleep, wake it. Then look at the logs under **Manage app**. |
| "Telegram refused TELEGRAM_BOT_TOKEN" in the logs | Copy the token again from BotFather. |
| "Still missing in the settings" in the logs | Add the names it lists in Secrets. |
| "Conflict" in the logs for more than a minute | Two copies are running, for example Streamlit and Railway. Stop one of them. |
| The website says payments are not available | Send `/check`. Usually the Supabase or Razorpay values are wrong. |
| "Your payment is safe" but no link | The bot is not a channel admin or lacks the invite permission. It tries again every minute. |
| The payment window does not open | Try Chrome or Safari instead of the browser inside Instagram. |
| A student lost their link | Send them to **Get my channel link again**, or use `/resend` and give them the new link. |
