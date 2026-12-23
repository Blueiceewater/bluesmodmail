import asyncio
import datetime
import io
import logging
import random
import re
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from core import checks
from core.models import PermissionLevel

logger = logging.getLogger("Modmail")

UTC = datetime.timezone.utc
CLOSE_DELAY = 10            # seconds between closing a simulation and deleting its channel
SIMULATE_TYPING = True      # show "typing…" briefly before a simulated customer message
MAX_TRANSCRIPT_MESSAGES = 1000
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic")
KEEP_DAYS = 180             # finished simulation records (for /simstats) are deleted this long after closing

# Ready-made customers. Each scenario has several different STORYLINES ("paths"). When a ticket is claimed the bot picks
# one at random, so the whole ticket goes differently each time: a different problem, different details, a different
# mood. A storyline is a script of 7 customer messages (an opening, five follow-ups and a goodbye). The first message is
# sent when the ticket is claimed; after the trainee confirms each response, the next one is sent. Every step also has two
# wordings, and one is picked at random. The trainer privately sees which storyline is running and its goal.
SCENARIOS = {
    "question": {
        "title": "General question",
        "paths": [
            {
                "name": "Complete beginner",
                "goal": "Keep it simple and step by step, point them to the right guides, and check they feel comfortable before closing.",
                "steps": [
                    ["Hi, I'm not sure how to get started. Can someone explain how it works and what I need to do?",
                     "hey, I'm new here and kind of lost. where do I even begin?"],
                    ["Okay, thanks. Do I need anything before I start, like an account or a certain level?",
                     "That makes sense. Do I have to sign up somewhere first, or can I just start?"],
                    ["I tried reading the pages earlier but it was a lot. Is there a short version?",
                     "Sorry, there's so much info. Can you tell me just the first two things I should do?"],
                    ["Got it. And if I get stuck later, who should I ask?",
                     "Okay. Is there anything I should avoid doing as a beginner?"],
                    ["Thanks! Is there a cost involved, or is all of this free?",
                     "One more thing, is there a time limit or can I take it slow?"],
                    ["Great, I think I understand now. How will I know when I'm all set up?",
                     "Perfect. Is there a way to check my progress as I go?"],
                    ["Thank you so much! That cleared everything up. Have a great day!",
                     "Awesome, that's everything I needed. Thanks for being so patient with me!"],
                ],
            },
            {
                "name": "Wrong place",
                "goal": "Politely explain this isn't handled here, point them to the right team, and don't leave them stuck or bounced around.",
                "steps": [
                    ["Hi, I need help with my order. It hasn't arrived and the tracking hasn't updated in a week.",
                     "hello, my package is stuck and the courier isn't answering. can you help me track it?"],
                    ["Wait, so you can't look up my order here? I was told this was the right place.",
                     "Oh... so who do I talk to? Everyone keeps sending me in circles."],
                    ["I've already spoken to three different people. I really don't want to start over again.",
                     "That's frustrating. Nobody told me this was the wrong place until now."],
                    ["Okay, but can you at least tell me who the right person or team to contact is?",
                     "Alright. Is there a link or an email I can use so I don't get lost again?"],
                    ["And will they need my details again? I don't have the order number with me.",
                     "What should I have ready when I contact them so it goes faster?"],
                    ["Okay, that's clear. Sorry for being short with you, I've had a bad week.",
                     "Alright, thanks. At least now I know where to go."],
                    ["Thanks for pointing me in the right direction, even though you couldn't fix it.",
                     "Okay, I'll contact them now. Thanks for being honest with me."],
                ],
            },
            {
                "name": "Returning member",
                "goal": "Be welcoming, explain what has changed, be honest about what can't be restored, and set clear expectations.",
                "steps": [
                    ["Hi, I used to be part of this a while ago and left. Can I come back, and will I keep my old progress?",
                     "hey, i was a member last year but quit. how do i rejoin?"],
                    ["I'm not sure what my old rank was. Can you look it up for me?",
                     "I don't remember my old username exactly. Is there a way to find it?"],
                    ["Have the rules changed since I left? I remember there being a lot of strict ones.",
                     "Is it the same process as before, or did things change a lot?"],
                    ["Do I have to start over from the very beginning, or can I skip the early stuff?",
                     "I'd hate to redo everything. Is there any way to keep what I earned before?"],
                    ["Fair enough. Is there anything I did back then that could stop me from rejoining?",
                     "I left on bad terms, honestly. Will that be a problem?"],
                    ["Okay. How long does the whole process usually take for returning people?",
                     "Understood. Who decides if I'm accepted back?"],
                    ["Thanks for explaining it all. I'm excited to come back!",
                     "Great, that's helpful. I'll get started on it today. Thanks!"],
                ],
            },
        ],
    },
    "payment": {
        "title": "Payment problem",
        "paths": [
            {
                "name": "Charged twice",
                "goal": "Stay calm, collect the details (username, date, receipt) and follow the refund procedure. Don't promise a refund you can't approve.",
                "steps": [
                    ["Hello, I was charged twice for my purchase but I only got it once. I want my money back!",
                     "hi, my card got charged two times for the same thing. can you fix this??"],
                    ["I don't have the receipt on me. Is there another way you can find the payment?",
                     "It happened yesterday afternoon. I can send a screenshot of my bank app if that helps."],
                    ["My username is the same as on my account. What else do you need from me?",
                     "I paid with a card ending in 4417. Does that help you find it?"],
                    ["How long will a refund take? I really need that money back this week.",
                     "Can't you just refund it right now? Why does it need to be checked?"],
                    ["Alright, I understand. Will I get an email or a message once it's sorted?",
                     "Fine. Can you confirm you've noted this down so it doesn't get lost?"],
                    ["And if the money doesn't show up in a week, what do I do?",
                     "What if my bank takes longer than you say? Who do I talk to then?"],
                    ["Thanks for looking into it. I appreciate you explaining everything.",
                     "Okay, thank you. I'll wait, and I'll message again if I don't hear back."],
                ],
            },
            {
                "name": "Paid but never received it",
                "goal": "Stay calm, verify the payment, don't promise an outcome, and give a clear next step so they don't resort to a chargeback.",
                "steps": [
                    ["I paid for something three days ago and I still haven't received anything. This is starting to feel like a scam.",
                     "hey i bought something and nothing showed up. did i get scammed??"],
                    ["The payment definitely went through. I have the confirmation email right here.",
                     "My bank already took the money, so I know it was paid. Where is my order?"],
                    ["Do I need to do something on my end to claim it? Nobody told me about any extra step.",
                     "Is it possible it went to a different account? I might have typed something wrong."],
                    ["If this isn't fixed soon I'm going to ask my bank for a chargeback.",
                     "I'm honestly about to dispute the payment. Can you just fix this?"],
                    ["Okay, I don't want to do a chargeback if I don't have to. What do you need from me?",
                     "Fine, I'll wait a bit. What's the fastest way to sort this out?"],
                    ["Sorry, I'm just worried because it was a lot of money for me. Will I definitely get it?",
                     "Can you promise it will be sorted? I just need some reassurance."],
                    ["Okay, thank you for being straight with me. I'll check back tomorrow.",
                     "Alright, thanks for calming me down. I'll wait for your update."],
                ],
            },
            {
                "name": "Purchase I didn't make",
                "goal": "Take it seriously, advise securing the account (password, extra security), escalate to the right team, and don't blame them.",
                "steps": [
                    ["Someone bought something on my account and I didn't do it! I think I got hacked.",
                     "hi i just saw a payment i never made on my account. what is going on???"],
                    ["I got an email about a purchase for 40 dollars. I've never bought anything like that.",
                     "My card shows a charge from you guys at 3 AM. I was asleep!"],
                    ["I think someone got into my account. Can you lock it right now?",
                     "Should I change my password first, or will that make things worse?"],
                    ["Do I need to cancel my card too? I'm panicking a bit.",
                     "Can you tell me what was bought and where it was sent?"],
                    ["Will I get my money back if it really was someone else?",
                     "How do I prove I didn't make the purchase?"],
                    ["Okay. Is there a way to stop this from happening again?",
                     "Should I turn on some kind of extra security? Where do I do that?"],
                    ["Thank you for staying calm and helping me. I feel a lot better now.",
                     "Okay, I'll do all of that right away. Thanks for the quick help!"],
                ],
            },
        ],
    },
    "report": {
        "title": "Reporting a user",
        "paths": [
            {
                "name": "Harassment",
                "goal": "Be empathetic, ask for the username/ID and evidence, explain how reports are handled, and don't promise a specific punishment.",
                "steps": [
                    ["I want to report someone who keeps harassing me. They said some really bad things.",
                     "hi, theres a user who keeps sending me nasty messages and i dont feel safe. what can i do"],
                    ["Their name is something like 'xX_dark_Xx' but I'm not sure of the exact spelling.",
                     "I have screenshots, but I'm not sure if I can send them here. Can I?"],
                    ["It started a few days ago and it keeps happening. I've blocked them but they make new accounts.",
                     "They also messaged my friends about me. I'm really upset."],
                    ["Will they know it was me who reported them?",
                     "What's going to happen to them? I want them banned."],
                    ["Should I keep talking to them or just ignore them while this is checked?",
                     "I'm still scared. Is there anything I can do in the meantime to stay safe?"],
                    ["Okay. How long does it usually take for you to look into it?",
                     "Alright. Will someone update me on what you decide?"],
                    ["Thank you for taking this seriously. It means a lot.",
                     "Okay, thanks for the help. I'll wait to hear back from you."],
                ],
            },
            {
                "name": "Scam attempt",
                "goal": "Thank them, reassure them, advise changing their password, explain what staff will never ask for, and collect the evidence.",
                "steps": [
                    ["Someone just tried to get my password by pretending to be staff. I want to report them before they scam others.",
                     "hey a guy messaged me saying he's from your team and asked for my login. this is a scam right??"],
                    ["He said my account would be deleted if I didn't send my password within an hour.",
                     "He sent me a link and told me to sign in there. I didn't click it, I swear."],
                    ["His name was something like 'Support-Team-Official'. It looked totally real.",
                     "I have a screenshot of the whole chat. Where should I send it?"],
                    ["Did anyone else get a message like this? I'm worried about my friends.",
                     "Is it possible he already got other people's passwords?"],
                    ["I opened the link for a second before I realized. Should I be worried?",
                     "Do I need to change my password now? Is it safe to do it on my phone?"],
                    ["How can I tell next time if a message is really from staff?",
                     "Is there something official you'll never ask for, so I know what to watch out for?"],
                    ["Thank you so much for the advice. I feel much safer now.",
                     "Okay, I'll change everything now. Thanks for helping, and for catching this!"],
                ],
            },
            {
                "name": "One-sided story",
                "goal": "Stay neutral, ask for evidence, don't promise punishment, and be fair to both sides even when the story changes.",
                "steps": [
                    ["I need to report a user for being rude to me. They need to be punished.",
                     "hi, someone insulted me in chat and i want them banned right now"],
                    ["They called me names for no reason. I didn't do anything to them.",
                     "It was out of nowhere, I was just chatting normally."],
                    ["Okay, well, maybe I said something first, but it wasn't a big deal.",
                     "I might have joked about them a bit, but they took it way too seriously."],
                    ["I don't have screenshots. Can't you just check the logs yourselves?",
                     "I deleted the messages because I was embarrassed. Can you still do something?"],
                    ["Fine, but they were way worse than me. Doesn't that count for something?",
                     "So you're not going to ban them? That doesn't seem fair."],
                    ["Ugh, okay. What happens to me if it turns out I started it?",
                     "I guess I could apologize. Should I do that?"],
                    ["Alright, thanks for being fair about it. I'll think about what I said.",
                     "Okay, I understand. Thanks for listening to my side."],
                ],
            },
        ],
    },
    "angry": {
        "title": "Upset customer",
        "paths": [
            {
                "name": "Waited too long",
                "goal": "Apologise for the wait, stay professional, find the real problem, and don't get defensive.",
                "steps": [
                    ["This is ridiculous!! I've been waiting FOREVER and nobody has helped me. I want to speak to a manager NOW.",
                     "WHY does it take so long to get a reply here?? This is the third time I'm asking for help!"],
                    ["I don't want to explain everything again. Can't you just read my earlier messages?",
                     "Don't tell me to calm down. I just want my problem solved."],
                    ["Fine. My problem is that my request from last week was never answered.",
                     "My problem is simple: I asked a question five days ago and got no reply."],
                    ["How do I know you're actually going to do something this time?",
                     "And what are you going to do about the fact that I wasted three days on this?"],
                    ["Okay. But I still want a manager to look at this. Is that possible?",
                     "I want someone senior to see how long this took. Can you pass it on?"],
                    ["Alright... that sounds reasonable. How long will this take?",
                     "Hm. I guess that's fair. I'm just frustrated, sorry."],
                    ["Thanks for staying patient with me. I appreciate it.",
                     "Okay, thank you. Sorry I got angry earlier. I'll wait for the update."],
                ],
            },
            {
                "name": "Locked account",
                "goal": "Empathise, don't reveal details you can't share, explain the review steps, and set honest expectations.",
                "steps": [
                    ["MY ACCOUNT IS LOCKED and nobody will tell me why! Fix it right now!",
                     "i cant log into my account and its been locked for two days. this is unacceptable"],
                    ["I didn't do anything wrong. I've been a member for years!",
                     "I got no email, no warning, nothing. Just locked."],
                    ["I have things I need to finish and now I can't access any of it. Do you understand how stressful that is?",
                     "I'm going to lose my progress because of this, aren't I?"],
                    ["Don't just give me a canned answer. Tell me an actual reason.",
                     "Is it a mistake on your side? Because I'm sure it's a mistake."],
                    ["Okay, so what do you need from me to unlock it?",
                     "Fine. Can you at least tell me how long the review takes?"],
                    ["Will I get my progress back? Please tell me I won't lose it.",
                     "And will this be on my record somehow? I don't want that."],
                    ["Okay. Thank you for finally explaining. I was just really worried.",
                     "Alright, I'll send what you asked for. Thanks for helping me out."],
                ],
            },
            {
                "name": "Wrongly punished",
                "goal": "Listen without taking sides, don't promise the punishment will be removed, and explain how the review works.",
                "steps": [
                    ["I got a warning and I did NOTHING wrong. Whoever did this is incompetent.",
                     "I was just punished for something I didn't do. I demand an apology."],
                    ["I wasn't even online when it supposedly happened!",
                     "The staff member didn't even ask my side before doing it."],
                    ["I want that staff member to be told off. They shouldn't have this job.",
                     "Honestly, I want something for the time I wasted dealing with this."],
                    ["Why should I trust anything you say? You're all on the same team.",
                     "You're just going to take their side, aren't you?"],
                    ["Fine. What do you need from me to look into it properly?",
                     "Okay, what evidence do you need? I'll send it."],
                    ["And if it turns out they were wrong, what happens then?",
                     "Will the warning be removed from my record if you find out it was a mistake?"],
                    ["Okay. Thank you for actually listening. That's all I wanted.",
                     "Alright, I'll wait for the result. Thanks for not brushing me off."],
                ],
            },
        ],
    },
    "staff": {
        "title": "Complaint about staff",
        "paths": [
            {
                "name": "Rude moderator",
                "goal": "Listen, ask for details and evidence, don't take sides or discuss staff discipline, and explain how complaints are handled.",
                "steps": [
                    ["One of your staff members was really rude to me yesterday. I think they should be punished.",
                     "I want to make a complaint about a staff member. They were disrespectful and I'm not happy."],
                    ["I don't remember their exact username, but they have the staff role and a blue name.",
                     "It was in the main chat at around 5 PM. Other people saw it too."],
                    ["I have a screenshot, but it's only part of the conversation.",
                     "I didn't take a screenshot, but I remember what they said."],
                    ["Are you going to tell me what punishment they get?",
                     "I want an apology, not just a warning. Can you make that happen?"],
                    ["How do I know you won't just take their side because they're staff?",
                     "Is someone other than their friends going to look at this?"],
                    ["Okay. Will I hear back about what you find?",
                     "Fine. Is there anyone else I can talk to if I'm not happy with the result?"],
                    ["Thank you for listening. I feel a bit better knowing it will be looked into.",
                     "Alright, thanks for taking it seriously. I'll wait for an update."],
                ],
            },
            {
                "name": "Abuse of power",
                "goal": "Stay neutral, explain the appeal and review process, don't discuss staff discipline, and don't blame the staff member or the customer.",
                "steps": [
                    ["A moderator banned my friend and I'm pretty sure it was for no reason. That's an abuse of power.",
                     "i want to report a mod. they banned my friend after a disagreement and thats not fair"],
                    ["They argued with my friend first, then banned them right after. It was obviously personal.",
                     "My friend said the ban reason was just 'attitude'. That's not even a rule."],
                    ["My friend wasn't even given a warning first. Isn't that supposed to happen?",
                     "Can you look at the logs? I'm sure you'll see it was unfair."],
                    ["I just want it to be fair. Can my friend appeal?",
                     "How does my friend get unbanned? They're really upset."],
                    ["Is it normal for staff to ban people on their own without checking with anyone?",
                     "Do moderators get in trouble if they ban someone without a good reason?"],
                    ["Okay. Do I contact you again, or does my friend need to message you?",
                     "I'll tell my friend to contact you. What should they include?"],
                    ["Thanks for taking this seriously and not just defending the staff. I appreciate that.",
                     "Okay, I'll let my friend know. Thank you for being fair about this."],
                ],
            },
            {
                "name": "Private information shared",
                "goal": "Take it very seriously, escalate urgently, reassure them about privacy, and don't speculate about who saw it or what will happen to the staff member.",
                "steps": [
                    ["A staff member shared something private about me in a public channel. I'm really upset and embarrassed.",
                     "hi, a mod posted my personal info in chat without asking me. i want them dealt with"],
                    ["It was something I told them in a private message. I trusted them.",
                     "Everyone could see it for about ten minutes before it got deleted."],
                    ["I've been getting weird messages from people since then. I feel unsafe.",
                     "I'm worried more people saw it than I realize. Can you check?"],
                    ["I want that person removed from staff. They can't be trusted.",
                     "Can you at least make sure they can't see private messages anymore?"],
                    ["Is there a way to make sure my information gets removed everywhere?",
                     "Can you tell me exactly what was shared and who saw it?"],
                    ["How long will the investigation take? I don't want this to drag on.",
                     "Will I be updated, or will this just disappear like my other complaints?"],
                    ["Thank you for taking this seriously. I feel a bit safer knowing someone is handling it.",
                     "Okay, thanks for explaining everything. I'll wait for the update."],
                ],
            },
        ],
    },
}


def scenario_label(ticket):
    """'Payment problem: Charged twice' (or 'Custom') for logs and transcripts."""
    scenario = SCENARIOS.get(ticket.get("scenario"))
    if not scenario:
        return "Custom"
    paths = scenario["paths"]
    path = paths[min(ticket.get("path", 0) or 0, len(paths) - 1)]
    return f"{scenario['title']}: {path['name']}"


def utcnow():
    """Naive UTC datetime (matches what MongoDB hands back)."""
    return datetime.datetime.now(UTC).replace(tzinfo=None)


def fmt_secs(seconds):
    seconds = int(seconds)
    minutes, secs = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


# ---------- forms and buttons ----------

class CustomerModal(discord.ui.Modal):
    def __init__(self, cog, attachment=None):
        super().__init__(title="Message as the customer")
        self.cog = cog
        self.attachment = attachment
        self.text = discord.ui.TextInput(label="Customer message", style=discord.TextStyle.paragraph, max_length=2000)
        self.add_item(self.text)

    async def on_submit(self, interaction: discord.Interaction):
        await self.cog.send_customer(interaction, self.text.value.strip(), self.attachment)


class CloseModal(discord.ui.Modal):
    def __init__(self, cog):
        super().__init__(title="Close simulation ticket")
        self.cog = cog
        self.rating = discord.ui.TextInput(
            label="Rating for the trainee (1-5, optional)", required=False, min_length=1, max_length=1
        )
        self.feedback = discord.ui.TextInput(
            label="Feedback for the trainee (optional)", style=discord.TextStyle.paragraph, required=False, max_length=800
        )
        self.add_item(self.rating)
        self.add_item(self.feedback)

    async def on_submit(self, interaction: discord.Interaction):
        await self.cog.close_ticket(interaction, self.rating.value.strip(), self.feedback.value.strip())


class ConfirmView(discord.ui.View):
    """'Is this your response?' under the trainee's message in a scripted scenario. Persistent across restarts."""

    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Yes, that's my response", style=discord.ButtonStyle.success, custom_id="simticket:confirm_yes")
    async def yes_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.confirm_response(interaction, True)

    @discord.ui.button(label="No, I'll change it", style=discord.ButtonStyle.danger, custom_id="simticket:confirm_no")
    async def no_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.confirm_response(interaction, False)


class PanelView(discord.ui.View):
    """The buttons on a simulation ticket. Persistent: they keep working after the bot restarts."""

    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Claim", style=discord.ButtonStyle.success, custom_id="simticket:claim")
    async def claim_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.claim(interaction)

    @discord.ui.button(label="Unclaim", style=discord.ButtonStyle.secondary, custom_id="simticket:unclaim")
    async def unclaim_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.unclaim(interaction)

    @discord.ui.button(label="Send as customer", style=discord.ButtonStyle.primary, custom_id="simticket:customer")
    async def customer_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.open_customer_form(interaction, None)

    @discord.ui.button(label="Close", style=discord.ButtonStyle.danger, custom_id="simticket:close")
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.open_close_form(interaction)


# ---------- the cog ----------

class SimTicket(commands.Cog):
    """Training simulations: a trainer plays a customer through the bot while a trainee practises replying."""

    def __init__(self, bot):
        self.bot = bot
        self.coll = bot.api.get_plugin_partition(self)
        self.open_channels = set()
        self.panel_view = None
        self.confirm_view = None

    async def cog_load(self):
        try:
            await self.coll.create_index("closed_at", expireAfterSeconds=KEEP_DAYS * 24 * 60 * 60)
        except Exception:
            logger.exception("SimTicket: couldn't create the cleanup index")
        docs = await self.coll.find({"type": "ticket", "status": "open"}).to_list(length=None)
        self.open_channels = {d["channel_id"] for d in docs}
        self.panel_view = PanelView(self)
        self.bot.add_view(self.panel_view)
        self.confirm_view = ConfirmView(self)
        self.bot.add_view(self.confirm_view)

    def cog_unload(self):
        if self.panel_view:
            self.panel_view.stop()
        if self.confirm_view:
            self.confirm_view.stop()

    async def cog_app_command_error(self, interaction, error):
        logger.error("SimTicket command failed", exc_info=error)
        message = "Something went wrong running that command."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)

    # ----- settings + permissions -----

    async def get_config(self):
        return await self.coll.find_one({"_id": "config"}) or {}

    async def set_config(self, key, value):
        await self.coll.update_one({"_id": "config"}, {"$set": {key: value}}, upsert=True)

    @staticmethod
    def has_role(member, role_id):
        return bool(role_id) and any(r.id == role_id for r in getattr(member, "roles", []))

    def is_admin(self, member):
        perms = getattr(member, "guild_permissions", None)
        return perms is not None and perms.administrator

    def is_trainer(self, member, cfg):
        return self.is_admin(member) or self.has_role(member, cfg.get("trainer_role_id"))

    async def next_number(self):
        cfg = await self.get_config()
        number = cfg.get("ticket_counter")
        if number is None:
            number = await self.coll.count_documents({"type": "ticket"})
        number += 1
        await self.set_config("ticket_counter", number)
        return number

    async def get_ticket(self, channel_id):
        return await self.coll.find_one({"type": "ticket", "channel_id": channel_id, "status": "open"})

    @staticmethod
    def get_path(ticket):
        """The storyline (path) this ticket is running, or None for a custom ticket."""
        scenario = SCENARIOS.get(ticket.get("scenario"))
        if not scenario:
            return None
        paths = scenario["paths"]
        return paths[min(ticket.get("path", 0) or 0, len(paths) - 1)]

    def trainer_problem(self, user, ticket, cfg, need_claim=True):
        """Why this person can't run trainer actions on this ticket (or None)."""
        if not self.is_trainer(user, cfg):
            return "Only trainers can do that."
        if user.id == ticket["trainee_id"]:
            return "You're the trainee in this simulation."
        if need_claim:
            if not ticket.get("claimed_by"):
                return "Claim the ticket first."
            if ticket["claimed_by"] != user.id and not self.is_admin(user):
                return f"This ticket is claimed by <@{ticket['claimed_by']}>."
        return None

    # ----- building messages -----

    def panel_embed(self, ticket):
        scenario = SCENARIOS.get(ticket.get("scenario"))
        embed = discord.Embed(
            title=f"🎓 Simulation ticket #{ticket['number']}",
            description=(
                f"This is a **training simulation**. A trainer plays the customer through the bot, and "
                f"<@{ticket['trainee_id']}> handles it like a real Modmail thread: reply in this channel, then the "
                "trainer closes it with feedback."
            ),
            color=discord.Color.blurple(),
        )
        embed.add_field(name="Trainee", value=f"<@{ticket['trainee_id']}>")
        embed.add_field(name="Scenario", value=scenario["title"] if scenario else "Custom (the trainer decides)")
        embed.add_field(
            name="Status",
            value=f"✅ Claimed by <@{ticket['claimed_by']}>" if ticket.get("claimed_by") else "🟡 Waiting for a trainer to claim it",
            inline=False,
        )
        if scenario:
            how = (
                "1️⃣ A trainer presses **Claim**, and the customer sends their first message.\n"
                "2️⃣ The trainee types their response in this channel. The bot then asks **“Is this your response?”**. "
                "**Yes** sends it and the customer replies with the next message. **No** lets you send a new response, "
                "and the bot asks again.\n"
                "3️⃣ The customer keeps going for a few messages (what they say changes every time), then says goodbye. "
                "Reply times are measured.\n"
                f"4️⃣ The trainer closes the ticket with an optional rating and feedback. The trainee gets their evaluation "
                f"and a transcript by DM, and this channel is deleted {CLOSE_DELAY} seconds later."
            )
        else:
            how = (
                "1️⃣ A trainer presses **Claim**.\n"
                "2️⃣ The trainer plays the customer. Their messages appear here as embeds from the bot, like a customer "
                "writing in through Modmail.\n"
                "3️⃣ The trainee replies right here in the channel, like in a real ticket. Reply times are measured.\n"
                f"4️⃣ The trainer closes the ticket with an optional rating and feedback. The trainee gets their evaluation "
                f"and a transcript by DM, and this channel is deleted {CLOSE_DELAY} seconds later."
            )
        embed.add_field(name="How it works", value=how, inline=False)
        embed.add_field(
            name="For the trainer",
            value=(
                "**Send as customer** (long messages) or `/customer message` (tap the + to attach a photo) to write as the "
                "customer · `/simnote` for private notes · "
                "**Unclaim** to hand it over · **Close** (or `/simclose`) when you're done."
            ),
            inline=False,
        )
        embed.set_footer(text="Training simulation: no real customer is involved.")
        return embed

    async def post_customer(self, channel, ticket, text, file=None):
        """Post a message as the simulated customer, and track it for response times."""
        embed = discord.Embed(description=text, color=discord.Color.green(), timestamp=discord.utils.utcnow())
        embed.set_author(name=ticket["customer_name"])
        embed.set_footer(text=f"Simulated customer · Training ticket #{ticket['number']}")
        if file:
            embed.set_image(url=f"attachment://{file.filename}")
        if SIMULATE_TYPING:
            try:
                async with channel.typing():
                    await asyncio.sleep(min(len(text) / 60, 3))
            except discord.HTTPException:
                pass
        if file:
            await channel.send(embed=embed, file=file)
        else:
            await channel.send(embed=embed)
        fresh = await self.coll.find_one({"_id": ticket["_id"]})
        await self.coll.update_one(
            {"_id": ticket["_id"]},
            {
                "$set": {
                    "customer_messages": fresh.get("customer_messages", 0) + 1,
                    "awaiting_since": fresh.get("awaiting_since") or utcnow(),
                }
            },
        )

    async def dm_user(self, user_id, embed, file=None):
        try:
            user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
            if file:
                await user.send(embed=embed, file=file)
            else:
                await user.send(embed=embed)
            return True
        except discord.HTTPException:
            return False

    # ----- creating a simulation -----

    @app_commands.command(name="createsimticket", description="Start a training simulation ticket for a trainee.")
    @app_commands.describe(
        trainee="The person being trained",
        scenario="A ready-made customer (leave empty to play your own)",
        customer_name="What the simulated customer is called (default: Customer)",
    )
    @app_commands.choices(
        scenario=[app_commands.Choice(name=v["title"], value=k) for k, v in SCENARIOS.items()]
    )
    @app_commands.guild_only()
    async def createsimticket(
        self,
        interaction: discord.Interaction,
        trainee: discord.Member,
        scenario: Optional[app_commands.Choice[str]] = None,
        customer_name: Optional[str] = None,
    ):
        cfg = await self.get_config()
        if not self.is_trainer(interaction.user, cfg):
            return await interaction.response.send_message(
                "Only trainers can create simulation tickets. (Admins: set the role with `?simsettrainerrole`.)",
                ephemeral=True,
            )
        guild = interaction.guild
        category = guild.get_channel(cfg.get("category_id", 0))
        if not isinstance(category, discord.CategoryChannel):
            return await interaction.response.send_message(
                "No simulation category is set. An admin needs to run `?simsetcategory`.", ephemeral=True
            )
        if trainee.bot:
            return await interaction.response.send_message("Bots can't be trainees.", ephemeral=True)
        if trainee.id == interaction.user.id:
            return await interaction.response.send_message("You can't train yourself.", ephemeral=True)
        trainee_role = cfg.get("trainee_role_id")
        if trainee_role and not self.has_role(trainee, trainee_role) and not self.is_admin(interaction.user):
            return await interaction.response.send_message(
                f"{trainee.mention} doesn't have the trainee role, so I can't run a simulation for them.", ephemeral=True
            )
        existing = await self.coll.find_one({"type": "ticket", "trainee_id": trainee.id, "status": "open"})
        if existing:
            return await interaction.response.send_message(
                f"{trainee.mention} already has an open simulation: <#{existing['channel_id']}>.", ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)
        number = await self.next_number()
        slug = re.sub(r"[^a-z0-9]+", "-", trainee.display_name.lower()).strip("-")[:20] or "trainee"
        visible = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True
        )
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            trainee: visible,
            guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True, embed_links=True,
                attach_files=True, manage_messages=True, manage_channels=True,
            ),
        }
        trainer_role = guild.get_role(cfg.get("trainer_role_id") or 0)
        if trainer_role:
            overwrites[trainer_role] = visible
        try:
            channel = await guild.create_text_channel(
                name=f"sim-{number}-{slug}",
                category=category,
                overwrites=overwrites,
                topic=f"Training simulation #{number} for {trainee.display_name}",
                reason=f"Simulation ticket created by {interaction.user}",
            )
        except discord.HTTPException:
            return await interaction.followup.send(
                "I couldn't create the channel. Check that I have Manage Channels in the simulation category.",
                ephemeral=True,
            )

        ticket = {
            "type": "ticket",
            "number": number,
            "channel_id": channel.id,
            "guild_id": guild.id,
            "trainee_id": trainee.id,
            "created_by": interaction.user.id,
            "claimed_by": None,
            "scenario": scenario.value if scenario else None,
            "customer_name": (customer_name or "Customer").strip()[:60] or "Customer",
            "status": "open",
            "created_at": utcnow(),
            "opening_sent": False,
            "customer_messages": 0,
            "trainee_messages": 0,
            "awaiting_since": None,
            "response_times": [],
            "notes": [],
        }
        result = await self.coll.insert_one(ticket)
        ticket["_id"] = result.inserted_id
        self.open_channels.add(channel.id)

        panel = await channel.send(
            content=f"{trainee.mention} {interaction.user.mention}",
            embed=self.panel_embed(ticket),
            view=PanelView(self),
            allowed_mentions=discord.AllowedMentions(users=True, roles=False),
        )
        await self.coll.update_one({"_id": ticket["_id"]}, {"$set": {"panel_message_id": panel.id}})
        await interaction.followup.send(
            f"✅ Created {channel.mention}. A trainer needs to press **Claim** there to start.", ephemeral=True
        )

    # ----- claiming -----

    async def claim(self, interaction):
        cfg = await self.get_config()
        ticket = await self.get_ticket(interaction.channel.id)
        if not ticket:
            return await interaction.response.send_message("This isn't an open simulation ticket.", ephemeral=True)
        problem = self.trainer_problem(interaction.user, ticket, cfg, need_claim=False)
        if problem:
            return await interaction.response.send_message(problem, ephemeral=True)
        if ticket.get("claimed_by"):
            return await interaction.response.send_message(f"Already claimed by <@{ticket['claimed_by']}>.", ephemeral=True)
        result = await self.coll.update_one(
            {"_id": ticket["_id"], "claimed_by": None},
            {"$set": {"claimed_by": interaction.user.id, "claimed_at": utcnow()}},
        )
        if not result.modified_count:
            return await interaction.response.send_message("Someone else just claimed it.", ephemeral=True)
        ticket["claimed_by"] = interaction.user.id
        await interaction.response.edit_message(embed=self.panel_embed(ticket))

        scenario = SCENARIOS.get(ticket.get("scenario"))
        if scenario and not ticket.get("opening_sent"):
            path_index = random.randrange(len(scenario["paths"]))
            ticket["path"] = path_index
            await self.coll.update_one(
                {"_id": ticket["_id"]}, {"$set": {"opening_sent": True, "step": 0, "path": path_index}}
            )
            await self.post_customer(interaction.channel, ticket, random.choice(scenario["paths"][path_index]["steps"][0]))
        path = self.get_path(ticket)
        if path:
            briefing = (
                "✅ You claimed this simulation. The customer script runs automatically: after the trainee confirms each "
                "response, the bot sends the customer's next message. You can still jump in any time with "
                "**Send as customer** or `/customer`, and close it when the script finishes."
            )
            briefing += f"\n\n🎭 **Storyline (only you can see this):** {path['name']}\n🎯 **Goal:** {path['goal']}"
        else:
            briefing = "✅ You claimed this simulation. Use **Send as customer** (or `/customer`) to play the customer."
        await interaction.followup.send(briefing, ephemeral=True)

    async def unclaim(self, interaction):
        cfg = await self.get_config()
        ticket = await self.get_ticket(interaction.channel.id)
        if not ticket:
            return await interaction.response.send_message("This isn't an open simulation ticket.", ephemeral=True)
        problem = self.trainer_problem(interaction.user, ticket, cfg)
        if problem:
            return await interaction.response.send_message(problem, ephemeral=True)
        await self.coll.update_one({"_id": ticket["_id"]}, {"$set": {"claimed_by": None}})
        ticket["claimed_by"] = None
        await interaction.response.edit_message(embed=self.panel_embed(ticket))

    # ----- playing the customer -----

    async def open_customer_form(self, interaction, attachment):
        cfg = await self.get_config()
        ticket = await self.get_ticket(interaction.channel.id)
        if not ticket:
            return await interaction.response.send_message(
                "Use this inside an open simulation ticket.", ephemeral=True
            )
        problem = self.trainer_problem(interaction.user, ticket, cfg)
        if problem:
            return await interaction.response.send_message(problem, ephemeral=True)
        await interaction.response.send_modal(CustomerModal(self, attachment))

    async def send_customer(self, interaction, text, attachment):
        await interaction.response.defer(ephemeral=True)
        cfg = await self.get_config()
        ticket = await self.get_ticket(interaction.channel.id)
        if not ticket:
            return await interaction.followup.send("This simulation was closed.", ephemeral=True)
        problem = self.trainer_problem(interaction.user, ticket, cfg)
        if problem:
            return await interaction.followup.send(problem, ephemeral=True)
        if attachment and not (
            (attachment.content_type or "").startswith("image/") or attachment.filename.lower().endswith(IMAGE_EXT)
        ):
            return await interaction.followup.send("⚠️ That attachment isn't an image.", ephemeral=True)
        file = await attachment.to_file() if attachment else None
        await self.post_customer(interaction.channel, ticket, text, file)
        await interaction.followup.send("✅ Sent as the customer.", ephemeral=True)

    @app_commands.command(name="customer", description="Send a message as the simulated customer (trainers).")
    @app_commands.describe(
        message="What the customer says",
        image="Optional: tap the + to attach a photo or screenshot",
    )
    @app_commands.guild_only()
    async def customer(
        self,
        interaction: discord.Interaction,
        message: app_commands.Range[str, 1, 2000],
        image: Optional[discord.Attachment] = None,
    ):
        await self.send_customer(interaction, message.strip(), image)

    @app_commands.command(name="simnote", description="Add a private trainer note to this simulation (not shown to the trainee).")
    @app_commands.describe(note="Your note. It's included in the log transcript, not in the trainee's copy.")
    @app_commands.guild_only()
    async def simnote(self, interaction: discord.Interaction, note: app_commands.Range[str, 1, 500]):
        cfg = await self.get_config()
        ticket = await self.get_ticket(interaction.channel.id)
        if not ticket:
            return await interaction.response.send_message("Use this inside an open simulation ticket.", ephemeral=True)
        problem = self.trainer_problem(interaction.user, ticket, cfg, need_claim=False)
        if problem:
            return await interaction.response.send_message(problem, ephemeral=True)
        notes = list(ticket.get("notes", [])) + [{"by": interaction.user.id, "text": note, "at": utcnow()}]
        await self.coll.update_one({"_id": ticket["_id"]}, {"$set": {"notes": notes}})
        await interaction.response.send_message("📝 Note saved. The trainee won't see it.", ephemeral=True)

    # ----- closing -----

    async def open_close_form(self, interaction):
        cfg = await self.get_config()
        ticket = await self.get_ticket(interaction.channel.id)
        if not ticket:
            return await interaction.response.send_message("This isn't an open simulation ticket.", ephemeral=True)
        problem = self.trainer_problem(interaction.user, ticket, cfg)
        if problem:
            return await interaction.response.send_message(problem, ephemeral=True)
        await interaction.response.send_modal(CloseModal(self))

    @app_commands.command(name="simclose", description="Close this simulation ticket with optional feedback (trainers).")
    @app_commands.guild_only()
    async def simclose(self, interaction: discord.Interaction):
        await self.open_close_form(interaction)

    async def collect_lines(self, channel, ticket):
        lines = []
        async for m in channel.history(limit=MAX_TRANSCRIPT_MESSAGES, oldest_first=True):
            stamp = m.created_at.strftime("%Y-%m-%d %H:%M:%S")
            if m.author.bot:
                embed = m.embeds[0] if m.embeds else None
                if embed is None or not (embed.footer and (embed.footer.text or "").startswith("Simulated customer")):
                    continue  # panel, closing notice, etc.
                who, text = f"CUSTOMER ({embed.author.name})", embed.description or ""
            else:
                who = "TRAINEE" if m.author.id == ticket["trainee_id"] else f"TRAINER ({m.author.display_name})"
                text = m.content
            extras = " ".join(a.url for a in getattr(m, "attachments", []))
            lines.append(f"[{stamp}] {who}: {text}" + (f" {extras}" if extras else ""))
        return lines

    @staticmethod
    def transcript_text(ticket, lines, notes=None):
        header = [f"Simulation ticket #{ticket['number']}", f"Scenario: {scenario_label(ticket)}", ""]
        body = lines or ["(no messages)"]
        extra = []
        if notes:
            extra = ["", "TRAINER NOTES (private)"] + [f"[{n['at']:%Y-%m-%d %H:%M:%S}] <@{n['by']}>: {n['text']}" for n in notes]
        return "\n".join(header + body + extra)

    async def close_ticket(self, interaction, rating_text, feedback):
        if rating_text and rating_text not in ("1", "2", "3", "4", "5"):
            return await interaction.response.send_message(
                "The rating must be a number from 1 to 5. Press Close again to retry.", ephemeral=True
            )
        await interaction.response.defer(ephemeral=True)
        cfg = await self.get_config()
        channel = interaction.channel
        ticket = await self.get_ticket(channel.id)
        if not ticket:
            return await interaction.followup.send("This simulation was already closed.", ephemeral=True)
        problem = self.trainer_problem(interaction.user, ticket, cfg)
        if problem:
            return await interaction.followup.send(problem, ephemeral=True)

        # Reserve the close so two trainers can't close it twice.
        reserved = await self.coll.update_one({"_id": ticket["_id"], "status": "open"}, {"$set": {"status": "closing"}})
        if not reserved.modified_count:
            return await interaction.followup.send("This simulation was already closed.", ephemeral=True)

        now = utcnow()
        rating = int(rating_text) if rating_text else None
        times = ticket.get("response_times", [])
        average = sum(times) / len(times) if times else None
        scenario = SCENARIOS.get(ticket.get("scenario"))
        lines = await self.collect_lines(channel, ticket)
        duration = fmt_secs((now - ticket["created_at"]).total_seconds())
        stats = (
            f"Your messages: {ticket.get('trainee_messages', 0)} · Customer messages: {ticket.get('customer_messages', 0)}\n"
            f"Average reply time: {fmt_secs(average) if average is not None else 'n/a'}"
            + (f" · Slowest: {fmt_secs(max(times))}" if times else "")
            + f"\nDuration: {duration}"
        )

        # The feedback goes out in two places and is not saved anywhere else:
        # 1) the trainee's DM, with a transcript (no private trainer notes)
        dm = discord.Embed(
            title=f"Simulation ticket #{ticket['number']} finished",
            description=f"Scenario: **{scenario_label(ticket)}** · Trainer: {interaction.user.display_name}",
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        if rating:
            dm.add_field(name="Rating", value=f"{'⭐' * rating}{'☆' * (5 - rating)}  ({rating}/5)", inline=False)
        if feedback:
            dm.add_field(name="Feedback", value=feedback, inline=False)
        dm.add_field(name="Your stats", value=stats, inline=False)
        copy = discord.File(io.BytesIO(self.transcript_text(ticket, lines).encode()), filename=f"simulation-{ticket['number']}.txt")
        delivered = await self.dm_user(ticket["trainee_id"], dm, copy)

        # 2) the log channel, with the full transcript (including private trainer notes) as a .txt file
        logged = False
        log_channel = self.bot.get_channel(cfg.get("log_channel_id", 0))
        if log_channel is not None:
            log = discord.Embed(
                title=f"Simulation #{ticket['number']} closed",
                color=discord.Color.blurple(),
                timestamp=discord.utils.utcnow(),
            )
            log.add_field(name="Trainee", value=f"<@{ticket['trainee_id']}>")
            log.add_field(name="Trainer", value=f"<@{ticket.get('claimed_by') or interaction.user.id}>")
            log.add_field(name="Scenario", value=scenario_label(ticket))
            log.add_field(name="Rating", value=f"{rating}/5" if rating else "not rated")
            log.add_field(name="Stats", value=stats.replace("Your messages", "Trainee messages"), inline=False)
            if feedback:
                log.add_field(name="Feedback", value=feedback, inline=False)
            if not delivered:
                log.set_footer(text="Couldn't DM the trainee (DMs closed).")
            full = discord.File(
                io.BytesIO(self.transcript_text(ticket, lines, ticket.get("notes")).encode()),
                filename=f"simulation-{ticket['number']}-full.txt",
            )
            try:
                await log_channel.send(embed=log, file=full)
                logged = True
            except discord.HTTPException:
                logger.warning("SimTicket: couldn't post to the log channel")

        if not delivered and not logged:
            # Nothing is saved, so don't delete the only copy of the feedback.
            await self.coll.update_one({"_id": ticket["_id"]}, {"$set": {"status": "open"}})
            return await interaction.followup.send(
                "⚠️ I couldn't send the feedback anywhere (the trainee's DMs are closed and there's no log channel I can "
                "post in), and I don't save it, so I left the ticket open. Fix that (`?simsetlog`) and close it again.",
                ephemeral=True,
            )

        # Only numbers are kept (for /simstats). The feedback text and trainer notes are NOT saved.
        await self.coll.update_one(
            {"_id": ticket["_id"]},
            {
                "$set": {
                    "status": "closed",
                    "closed_at": now,
                    "closed_by": interaction.user.id,
                    "rating": rating,
                    "avg_response": average,
                    "max_response": max(times) if times else None,
                    "response_times": [],
                    "notes": [],
                }
            },
        )
        self.open_channels.discard(channel.id)

        try:
            await channel.send(f"🔒 This simulation is closed. Deleting this channel in {CLOSE_DELAY} seconds.")
        except discord.HTTPException:
            pass
        sent_to = []
        if delivered:
            sent_to.append("the trainee's DMs")
        if logged:
            sent_to.append("the log channel")
        await interaction.followup.send(
            f"✅ Closed. The evaluation and transcript were sent to {' and '.join(sent_to)}.", ephemeral=True
        )
        await asyncio.sleep(CLOSE_DELAY)
        try:
            await channel.delete(reason="Simulation ticket closed")
        except discord.HTTPException:
            logger.warning("SimTicket: couldn't delete the channel (missing Manage Channels?)")

    # ----- keeping track of the trainee -----

    @commands.Cog.listener()
    async def on_message(self, message):
        """Times how long the trainee takes to answer each customer message."""
        if message.author.bot or message.channel.id not in self.open_channels:
            return
        ticket = await self.get_ticket(message.channel.id)
        if not ticket or message.author.id != ticket["trainee_id"]:
            return
        updates = {"trainee_messages": ticket.get("trainee_messages", 0) + 1}
        if ticket.get("awaiting_since"):
            updates["response_times"] = list(ticket.get("response_times", [])) + [
                (utcnow() - ticket["awaiting_since"]).total_seconds()
            ]
            updates["awaiting_since"] = None
        await self.coll.update_one({"_id": ticket["_id"]}, {"$set": updates})

        # Scripted scenario: ask the trainee to confirm this is their response.
        scenario = SCENARIOS.get(ticket.get("scenario"))
        if scenario and ticket.get("opening_sent") and not ticket.get("script_done"):
            await self.ask_confirmation(message, ticket)

    async def ask_confirmation(self, message, ticket):
        channel = message.channel
        if ticket.get("prompt_message_id"):  # they sent another message: the old question no longer applies
            try:
                await (await channel.fetch_message(ticket["prompt_message_id"])).delete()
            except discord.HTTPException:
                pass
        text = message.content.strip() or "(an attachment)"
        embed = discord.Embed(
            title="Is this your response?",
            description=f"> {text[:500]}".replace("\n", "\n> ")
            + "\n\nPress **Yes** to send it and continue. Press **No** to change it: just send your new response "
            "and I'll ask again.",
            color=discord.Color.orange(),
        )
        try:
            prompt = await message.reply(embed=embed, view=ConfirmView(self), mention_author=False)
        except discord.HTTPException:
            return
        await self.coll.update_one(
            {"_id": ticket["_id"]}, {"$set": {"pending_message_id": message.id, "prompt_message_id": prompt.id}}
        )

    async def confirm_response(self, interaction, yes):
        ticket = await self.get_ticket(interaction.channel.id)
        if not ticket:
            return await interaction.response.send_message("This isn't an open simulation ticket.", ephemeral=True)
        if interaction.user.id != ticket["trainee_id"]:
            return await interaction.response.send_message("Only the trainee can confirm their response.", ephemeral=True)
        if ticket.get("prompt_message_id") != interaction.message.id:
            return await interaction.response.edit_message(
                embed=discord.Embed(description="This question is out of date.", color=discord.Color.greyple()), view=None
            )
        # Take the prompt so a double click can't run it twice.
        taken = await self.coll.update_one(
            {"_id": ticket["_id"], "prompt_message_id": interaction.message.id},
            {"$set": {"prompt_message_id": None, "pending_message_id": None}},
        )
        if not taken.modified_count:
            return await interaction.response.send_message("Already handled.", ephemeral=True)
        if not yes:
            return await interaction.response.edit_message(
                embed=discord.Embed(
                    description="👍 No problem. Send your new response and I'll ask again.", color=discord.Color.greyple()
                ),
                view=None,
            )
        await interaction.response.edit_message(
            embed=discord.Embed(description="✅ Response confirmed.", color=discord.Color.green()), view=None
        )
        await self.advance_script(interaction.channel, ticket)

    async def advance_script(self, channel, ticket):
        """Send the customer's next scripted message (or finish the script)."""
        steps = self.get_path(ticket)["steps"]
        index = ticket.get("step", 0) + 1
        if index >= len(steps):
            return
        await self.post_customer(channel, ticket, random.choice(steps[index]))
        updates = {"step": index}
        if index == len(steps) - 1:
            updates["script_done"] = True
        await self.coll.update_one({"_id": ticket["_id"]}, {"$set": updates})
        if index == len(steps) - 1:
            who = f"<@{ticket['claimed_by']}>" if ticket.get("claimed_by") else "A trainer"
            try:
                await channel.send(
                    f"✅ **Scenario complete.** The customer has said goodbye. {who} can close the ticket with "
                    "feedback (**Close** button or `/simclose`).",
                    allowed_mentions=discord.AllowedMentions(users=True, roles=False),
                )
            except discord.HTTPException:
                pass

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        if channel.id in self.open_channels:
            self.open_channels.discard(channel.id)
            await self.coll.update_one(
                {"type": "ticket", "channel_id": channel.id, "status": "open"},
                {"$set": {"status": "deleted", "closed_at": utcnow()}},
            )

    # ----- stats -----

    @app_commands.command(name="simstats", description="See completed simulations and results.")
    @app_commands.describe(trainee="Whose results to view (trainers only; default: you)")
    @app_commands.guild_only()
    async def simstats(self, interaction: discord.Interaction, trainee: Optional[discord.Member] = None):
        cfg = await self.get_config()
        target = trainee or interaction.user
        if target.id != interaction.user.id and not self.is_trainer(interaction.user, cfg):
            return await interaction.response.send_message("You can only view your own results.", ephemeral=True)
        docs = (
            await self.coll.find({"type": "ticket", "trainee_id": target.id, "status": "closed"})
            .sort("closed_at", -1)
            .to_list(length=None)
        )
        embed = discord.Embed(title=f"Simulation results: {target.display_name}", color=self.bot.main_color)
        if not docs:
            embed.description = "No completed simulations yet."
            return await interaction.response.send_message(embed=embed, ephemeral=True)
        ratings = [d["rating"] for d in docs if d.get("rating")]
        averages = [d["avg_response"] for d in docs if d.get("avg_response") is not None]
        embed.add_field(name="Completed", value=str(len(docs)))
        embed.add_field(name="Average rating", value=f"{sum(ratings) / len(ratings):.1f}/5" if ratings else "n/a")
        embed.add_field(name="Average reply time", value=fmt_secs(sum(averages) / len(averages)) if averages else "n/a")
        lines = []
        for d in docs[:5]:
            title = SCENARIOS.get(d.get("scenario"), {}).get("title", "Custom")
            rating = f"{d['rating']}/5" if d.get("rating") else "not rated"
            reply = fmt_secs(d["avg_response"]) if d.get("avg_response") is not None else "n/a"
            lines.append(f"#{d['number']} · {title} · {rating} · avg reply {reply} · <t:{int(d['closed_at'].replace(tzinfo=UTC).timestamp())}:d>")
        embed.add_field(name="Latest", value="\n".join(lines), inline=False)
        embed.set_footer(text=f"Results are kept for {KEEP_DAYS} days after each simulation.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ----- setup (admins) -----

    @commands.command(name="simsettings")
    @checks.has_permissions(PermissionLevel.ADMINISTRATOR)
    async def simsettings(self, ctx):
        """Show simulation ticket settings."""
        cfg = await self.get_config()
        category = ctx.guild.get_channel(cfg.get("category_id", 0))
        embed = discord.Embed(title="Simulation ticket settings", color=self.bot.main_color)
        if isinstance(category, discord.CategoryChannel):
            can = category.permissions_for(ctx.guild.me).manage_channels
            embed.add_field(name="Category", value=f"{category.name} " + ("✅" if can else "❌ I need Manage Channels there"))
        else:
            embed.add_field(name="Category", value="not set")
        embed.add_field(name="Trainer role", value=f"<@&{cfg['trainer_role_id']}>" if cfg.get("trainer_role_id") else "not set (admins only)")
        embed.add_field(name="Trainee role", value=f"<@&{cfg['trainee_role_id']}>" if cfg.get("trainee_role_id") else "none (any member can be a trainee)")
        embed.add_field(name="Log channel", value=f"<#{cfg['log_channel_id']}>" if cfg.get("log_channel_id") else "not set (no transcripts kept)")
        embed.set_footer(text="?simsetcategory, ?simsettrainerrole, ?simsettraineerole, ?simsetlog")
        await ctx.send(embed=embed)

    @commands.command(name="simsetcategory")
    @checks.has_permissions(PermissionLevel.ADMINISTRATOR)
    async def simsetcategory(self, ctx, category: discord.CategoryChannel):
        """Set the category where simulation ticket channels are created."""
        await self.set_config("category_id", category.id)
        await ctx.send(f"Simulation tickets will be created in **{category.name}**. I need Manage Channels there.")

    @commands.command(name="simsettrainerrole")
    @checks.has_permissions(PermissionLevel.ADMINISTRATOR)
    async def simsettrainerrole(self, ctx, role: discord.Role):
        """Set the role that can create, claim and close simulations."""
        await self.set_config("trainer_role_id", role.id)
        await ctx.send(f"Trainers are now {role.mention}.", allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="simsettraineerole")
    @checks.has_permissions(PermissionLevel.ADMINISTRATOR)
    async def simsettraineerole(self, ctx, role: Optional[discord.Role] = None):
        """Only members with this role can be trainees. Run with no role to allow any member."""
        await self.set_config("trainee_role_id", role.id if role else None)
        await ctx.send(
            f"Only {role.mention} members can be trainees." if role else "Any member can be a trainee now.",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @commands.command(name="simsetlog")
    @checks.has_permissions(PermissionLevel.ADMINISTRATOR)
    async def simsetlog(self, ctx, channel: discord.TextChannel):
        """Set the channel where closed simulations and their transcripts are posted."""
        await self.set_config("log_channel_id", channel.id)
        await ctx.send(f"Closed simulations will be logged in {channel.mention}.")


async def setup(bot):
    await bot.add_cog(SimTicket(bot))
