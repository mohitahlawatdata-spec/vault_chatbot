-- SAMPLE course notes, so you can test the bot. Run once after schema.sql.
-- Replace them with your real notes on the admin page before you go live.

insert into public.knowledge (topic, question, answer)
select * from (values
  ('Course',  'What is this course about?', 'It is a beginner course on personal budgeting: tracking spending, planning a month, saving for goals and avoiding common money mistakes.'),
  ('Course',  'Who is it for?', 'Students and first-time earners. You do not need any background in finance or maths.'),
  ('Course',  'What topics are covered?', '1) Tracking your spending. 2) Making a monthly budget. 3) Building an emergency fund. 4) Setting savings goals. 5) Common mistakes and how to avoid them.'),
  ('Format',  'How are the lessons delivered?', 'As short recorded videos and PDF notes in a private Telegram channel. There are no fixed class timings, so you can learn whenever you like.'),
  ('Format',  'How long are the lessons?', 'There are 12 videos of about 15 minutes each. Most students finish in 3 to 4 weeks.'),
  ('Format',  'Which language is the course in?', 'The videos are in simple Hindi with English terms. The PDF notes are in English.'),
  ('Access',  'Can I download the videos?', 'No. Saving and forwarding are turned off in the channel, but you can watch the videos as many times as you like.'),
  ('Access',  'Do I need any software?', 'No. A phone with Telegram is enough. A free spreadsheet app is useful for the budgeting exercise.'),
  ('Support', 'Can I ask questions during the course?', 'Yes. Ask here at any time, or send /help to reach the teacher directly.'),
  ('Support', 'Do I get a certificate?', 'No, this course does not include a certificate.')
) as sample (topic, question, answer)
where not exists (select 1 from public.knowledge);
