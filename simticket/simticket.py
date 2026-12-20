import asyncio
import datetime
import io
import logging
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
KEEP_DAYS = 180             # finished simulation records (for /simstats) are deleted this long after closing

# Ready-made customers. The trainer picks one when creating the ticket; its opening message is sent
# when the ticket is claimed, and the goal is shown only to the trainer.
SCENARIOS = {
    "question": {
        "title": "General question",
        "opening": "Hi, I'm not sure how to get started. Can someone explain how it works and what I need to do?",
        "goal": "Answer clearly, point them to the right resources, and check they have what they need before closing.",
    },
    "payment": {
        "title": "Payment problem",
        "opening": "Hello, I was charged twice for my purchase but I only got it once. I want my money back!",
        "goal": "Stay calm, collect the details (username, date, receipt) and follow the refund procedure. Don't promise things you can't approve.",
    },
    "report": {
        "title": "Reporting a user",
        "opening": "I want to report someone who keeps harassing me. They said some really bad things.",
        "goal": "Be empathetic, ask for the username/ID and evidence, and explain how reports are handled.",
    },
    "angry": {
        "title": "Upset customer",
        "opening": "This is ridiculous!! I've been waiting FOREVER and nobody has helped me. I want to speak to a manager NOW.",
        "goal": "De-escalate: apologise for the wait, stay professional, find the real problem, and don't get defensive.",
    },
    "staff": {
        "title": "Complaint about staff",
        "opening": "One of your staff members was really rude to me yesterday. I think they should be punished.",
        "goal": "Listen, ask for details and evidence, don't take sides or discuss staff discipline, and explain how complaints are handled.",
    },
}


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

    async def cog_load(self):
        try:
            await self.coll.create_index("closed_at", expireAfterSeconds=KEEP_DAYS * 24 * 60 * 60)
        except Exception:
            logger.exception("SimTicket: couldn't create the cleanup index")
        docs = await self.coll.find({"type": "ticket", "status": "open"}).to_list(length=None)
        self.open_channels = {d["channel_id"] for d in docs}
        self.panel_view = PanelView(self)
        self.bot.add_view(self.panel_view)

    def cog_unload(self):
        if self.panel_view:
            self.panel_view.stop()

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
        embed.add_field(
            name="How it works",
            value=(
                "1️⃣ A trainer presses **Claim**.\n"
                "2️⃣ The trainer plays the customer. Their messages appear here as embeds from the bot, like a customer "
                "writing in through Modmail.\n"
                "3️⃣ The trainee replies right here in the channel, like in a real ticket. Reply times are measured.\n"
                f"4️⃣ The trainer closes the ticket with an optional rating and feedback. The trainee gets their evaluation "
                f"and a transcript by DM, and this channel is deleted {CLOSE_DELAY} seconds later."
            ),
            inline=False,
        )
        embed.add_field(
            name="For the trainer",
            value=(
                "**Send as customer** (or `/customer`) to write as the customer · `/simnote` for private notes · "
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
            await self.coll.update_one({"_id": ticket["_id"]}, {"$set": {"opening_sent": True}})
            await self.post_customer(interaction.channel, ticket, scenario["opening"])
        briefing = "✅ You claimed this simulation. Use **Send as customer** (or `/customer`) to play the customer."
        if scenario:
            briefing += f"\n\n🎯 **Goal (only you can see this):** {scenario['goal']}"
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
        file = await attachment.to_file() if attachment else None
        await self.post_customer(interaction.channel, ticket, text, file)
        await interaction.followup.send("✅ Sent as the customer.", ephemeral=True)

    @app_commands.command(name="customer", description="Send a message as the simulated customer (trainers).")
    @app_commands.describe(image="Optional screenshot to include with the message")
    @app_commands.guild_only()
    async def customer(self, interaction: discord.Interaction, image: Optional[discord.Attachment] = None):
        await self.open_customer_form(interaction, image)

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
        header = [f"Simulation ticket #{ticket['number']}", f"Scenario: {SCENARIOS.get(ticket.get('scenario'), {}).get('title', 'Custom')}", ""]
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
            description=f"Scenario: **{scenario['title'] if scenario else 'Custom'}** · Trainer: {interaction.user.display_name}",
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
            log.add_field(name="Scenario", value=scenario["title"] if scenario else "Custom")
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
