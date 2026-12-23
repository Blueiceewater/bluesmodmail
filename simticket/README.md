# SimTicket

Training simulations for Modmail staff. A trainer plays the customer through the bot while a trainee practises replying.

## Flow
1. A trainer runs `/createsimticket trainee [scenario] [customer_name]`. The bot creates a private channel in the simulation
   category (only the trainee, the trainer role and the bot can see it) and pings the trainee and whoever opened it. The first message explains how it all works and has a panel: **Claim**, **Unclaim**, **Send as customer**, **Close**.
2. A trainer presses **Claim**. If a ready-made scenario was picked, the customer's opening message is sent and the trainer privately
   sees the scenario's goal.
3. (Custom tickets) The trainer plays the customer with **Send as customer** (a form, good for long messages) or `/customer message [image]` (tap the + to attach a photo or screenshot): the bot posts the message as an embed
   from the simulated customer. The trainee just replies in the channel.
4. The trainer closes it with **Close** (or `/simclose`), optionally giving a 1-5 rating and feedback.
   The trainee is DM'd their evaluation, stats and a transcript. The full transcript (plus private notes) goes to the log channel.
   The channel is deleted 10 seconds later.

## Extras
- 5 ready-made scenarios (general question, payment problem, reporting a user, upset customer, complaint about staff), each with 3 storylines.
- Response times: how long the trainee takes to answer each customer message (average and slowest).
- `/simnote` private trainer notes (in the log transcript, never the trainee's copy).
- `/simstats [trainee]` completed simulations, average rating and reply time (trainers can view anyone; trainees see their own).
- One open simulation per trainee. Deleting a sim channel by hand closes the ticket in the bot.

## Roles and category (admins)
`?simsetcategory <category>`, `?simsettrainerrole @role`, `?simsettraineerole @role` (optional: only they can be trainees),
`?simsetlog #channel`, `?simsettings`. Administrators can always use everything.
The bot needs Manage Channels in the category, plus Manage Messages and Embed Links.

## What is saved
The feedback text and trainer notes are **not** saved anywhere. They go to the trainee's DM and to the log channel (embed + .txt transcript). If neither can be reached when closing, the ticket stays open. Only numbers are kept for `/simstats`: rating, average and slowest reply time, and which sims were completed. Those records are deleted automatically 180 days after the simulation closes (`KEEP_DAYS` at the top of the file).

## Scripted scenarios
Each ready-made scenario has three different storylines (for example the payment scenario can be a double charge, a purchase that never arrived, or a purchase the customer didn't make). When a ticket is claimed the bot picks one at random, so the whole ticket goes differently each time. A storyline is 7 customer messages: the opening, five follow-ups and a goodbye, and every step has two wordings. The trainer privately sees which storyline is running and its goal.
After the first message, the trainee types their response. The bot asks **"Is this your response?"** with Yes / No buttons: **Yes** sends the customer's next message; **No** waits for their next message and asks again. When the script ends the bot tells the trainer to close the ticket. The trainer can still jump in with **Send as customer** / `/customer` at any time. Custom tickets (no scenario) have no script and are played by hand.
