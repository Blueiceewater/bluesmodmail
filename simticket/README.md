# SimTicket

Training simulations for Modmail staff. A trainer plays the customer through the bot while a trainee practises replying.

## Flow
1. A trainer runs `/createsimticket trainee [scenario] [customer_name]`. The bot creates a private channel in the simulation
   category (only the trainee, the trainer role and the bot can see it) with a panel: **Claim**, **Unclaim**, **Send as customer**, **Close**.
2. A trainer presses **Claim**. If a ready-made scenario was picked, the customer's opening message is sent and the trainer privately
   sees the scenario's goal.
3. The trainer plays the customer with **Send as customer** (or `/customer [image]`): the bot posts the message as an embed
   from the simulated customer. The trainee just replies in the channel.
4. The trainer closes it with **Close** (or `/simclose`), optionally giving a 1-5 rating and feedback.
   The trainee is DM'd their evaluation, stats and a transcript. The full transcript (plus private notes) goes to the log channel.
   The channel is deleted 10 seconds later.

## Extras
- 7 ready-made scenarios (question, payment, ban appeal, bug, report a user, upset customer, staff complaint).
- Response times: how long the trainee takes to answer each customer message (average and slowest).
- `/simnote` private trainer notes (in the log transcript, never the trainee's copy).
- `/simstats [trainee]` completed simulations, average rating and reply time (trainers can view anyone; trainees see their own).
- One open simulation per trainee. Deleting a sim channel by hand closes the ticket in the bot.

## Roles and category (admins)
`?simsetcategory <category>`, `?simsettrainerrole @role`, `?simsettraineerole @role` (optional: only they can be trainees),
`?simsetlog #channel`, `?simsettings`. Administrators can always use everything.
The bot needs Manage Channels in the category, plus Manage Messages and Embed Links.
