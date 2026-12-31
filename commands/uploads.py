"""
commands/uploads.py
Bulk design upload through a private "upload chat".

    /uploaddesigns   (admin role)  - opens a private thread only you can see.
                                     Drop design images into it (several per
                                     message is fine) and the bot posts each one
                                     to your channel as the next Design number.
                                     Type "done" in the thread when finished.

Who made each design is chosen from a dropdown the bot shows under each
upload. It is deliberately NOT done with @mentions: mentioning someone inside
a private thread can add them to it, and they could then read who submitted
what. The dropdown names nobody in the thread.

Reading images from the thread needs the bot's "Message Content Intent" (see
the README), because Discord hides attachments from bots without it.
"""

import asyncio
import os

import discord
from discord import app_commands
from discord.ext import commands

import database as db
from commands.festival import is_admin


class SubmitterSelect(discord.ui.UserSelect):
    def __init__(self):
        super().__init__(placeholder="Pick who made it…", min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction):
        await self.view.on_pick(interaction, self.values[0])


class SubmitterPickerView(discord.ui.View):
    """Dropdown shown under an upload so the admin can say who made it."""

    def __init__(self, admin_id: int, design_ids: list[int], numbers: list[int]):
        super().__init__(timeout=3600)
        self.admin_id = admin_id
        self.design_ids = design_ids
        self.numbers = numbers
        self.message: discord.Message | None = None
        self.add_item(SubmitterSelect())

    async def on_pick(self, interaction: discord.Interaction, user: discord.abc.User):
        if interaction.user.id != self.admin_id:
            await interaction.response.send_message(
                "⚠️ Only the person running this upload can pick.", ephemeral=True
            )
            return
        if user.bot:
            await interaction.response.send_message(
                "⚠️ Pick a person, not a bot.", ephemeral=True
            )
            return

        for design_id in self.design_ids:
            db.update_design(design_id, submitter_id=user.id)

        label = ", ".join(f"Design {n}" for n in self.numbers)
        self.stop()
        # Plain name, no @mention — a mention here could add them to the thread.
        await interaction.response.edit_message(
            content=f"✅ {label} — made by **{user.display_name}** (private).", view=None
        )

    async def on_timeout(self):
        if self.message is not None:
            try:
                await self.message.edit(
                    content=self.message.content
                    + "\n⏱️ Timed out — set the submitter with "
                    "`/editdesign design_number:N submitter:@user`.",
                    view=None,
                )
            except discord.HTTPException:
                pass


class UploadCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._locks: dict[int, asyncio.Lock] = {}

    # -- /uploaddesigns ---------------------------------------------------------
    @app_commands.command(
        name="uploaddesigns",
        description="Open a private chat: drop design images and I'll post them for you (admin)",
    )
    @app_commands.describe(
        channel="Where to post the designs (default: the channel you run this in)"
    )
    @is_admin()
    async def uploaddesigns(
        self, interaction: discord.Interaction, channel: discord.TextChannel | None = None
    ):
        festival = db.get_active_festival(interaction.guild_id)
        if not festival or festival["status"] != "setup":
            await interaction.response.send_message(
                "⚠️ No festival is currently being set up. Run `/setupvote` first.",
                ephemeral=True,
            )
            return

        parent = interaction.channel
        if not isinstance(parent, discord.TextChannel):
            await interaction.response.send_message(
                "⚠️ Run this in a normal text channel (not inside a thread).", ephemeral=True
            )
            return

        target = channel or parent
        me = interaction.guild.me

        problems = []
        target_perms = target.permissions_for(me)
        for name, label in (
            ("send_messages", "Send Messages"),
            ("embed_links", "Embed Links"),
            ("attach_files", "Attach Files"),
        ):
            if not getattr(target_perms, name):
                problems.append(f"{label} in {target.mention}")
        parent_perms = parent.permissions_for(me)
        for name, label in (
            ("create_private_threads", "Create Private Threads"),
            ("send_messages_in_threads", "Send Messages in Threads"),
        ):
            if not getattr(parent_perms, name):
                problems.append(f"{label} in {parent.mention}")
        if problems:
            await interaction.response.send_message(
                "⚠️ I'm missing permissions: " + ", ".join(problems) + ".", ephemeral=True
            )
            return

        try:
            thread = await parent.create_thread(
                name=f"design-upload-festival-{festival['id']}",
                type=discord.ChannelType.private_thread,
                invitable=False,
                auto_archive_duration=1440,
            )
            await thread.add_user(interaction.user)
        except discord.HTTPException as error:
            await interaction.response.send_message(
                f"⚠️ Couldn't open the upload chat (Discord error {error.status}).",
                ephemeral=True,
            )
            return

        db.create_upload_session(
            thread.id, interaction.guild_id, festival["id"], interaction.user.id, target.id
        )

        await thread.send(
            f"{interaction.user.mention} 📥 **Design upload chat** — festival #{festival['id']}\n\n"
            f"• Drop design images here. Several per message is fine.\n"
            f"• I post each one to {target.mention} as the next Design number, "
            f"in the order you send them.\n"
            f"• Under each upload I show a menu to pick who made it. Nobody gets pinged "
            f"or added to this chat.\n"
            f"• Type **done** when you've finished."
        )
        await interaction.response.send_message(
            f"✅ Opened {thread.mention} — send your images there.", ephemeral=True
        )

    # -- the chat itself --------------------------------------------------------
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not isinstance(message.channel, discord.Thread):
            return
        session = db.get_upload_session(message.channel.id)
        if not session or message.author.id != session["admin_id"]:
            return

        lock = self._locks.setdefault(message.channel.id, asyncio.Lock())
        async with lock:  # keeps design numbers in the order you sent the images
            await self._handle(message, session)

    async def _handle(self, message: discord.Message, session: dict):
        thread = message.channel

        if message.content.strip().lower() in {"done", "finish", "finished"}:
            await self._finish(thread, session)
            return

        images = [a for a in message.attachments if (a.content_type or "").startswith("image/")]
        if not images:
            return  # ordinary chatter in the thread is ignored

        festival = db.get_festival(session["festival_id"])
        if not festival or festival["status"] != "setup":
            db.delete_upload_session(thread.id)
            await message.reply(
                "⚠️ That festival isn't in setup any more, so I can't add designs. "
                "Upload chat closed.",
                mention_author=False,
            )
            return

        target = self.bot.get_channel(session["target_channel_id"])
        if target is None:
            try:
                target = await self.bot.fetch_channel(session["target_channel_id"])
            except discord.HTTPException:
                await message.reply(
                    "⚠️ I can't find the channel to post in any more.", mention_author=False
                )
                return

        posted: list[tuple[int, int]] = []  # (design_id, number)
        failed = 0
        forbidden = False

        async with thread.typing():
            for attachment in images:
                number = db.next_design_number(festival["id"])
                extension = os.path.splitext(attachment.filename)[1].lower() or ".png"
                filename = f"design_{number}{extension}"
                try:
                    file = await attachment.to_file(filename=filename)
                    embed = discord.Embed(title=f"🖼️ Design {number}", color=discord.Color.gold())
                    embed.set_image(url=f"attachment://{filename}")
                    post = await target.send(embed=embed, file=file)
                except discord.Forbidden:
                    forbidden = True
                    break
                except discord.HTTPException:
                    failed += 1
                    continue

                # Submitter is filled in from the dropdown right after.
                design_id, _ = db.add_design(
                    festival["id"],
                    "",
                    None,
                    number=number,
                    image_channel_id=post.channel.id,
                    image_message_id=post.id,
                )
                posted.append((design_id, number))

        notes = []
        if forbidden:
            notes.append(
                f"⚠️ I can't post in {target.mention}. I need Send Messages, "
                f"Embed Links and Attach Files there."
            )
        if failed:
            notes.append(
                f"⚠️ {failed} image(s) failed to upload (too large?). Send those again."
            )

        if not posted:
            await message.reply("\n".join(notes) or "⚠️ Nothing was posted.", mention_author=False)
            return

        numbers = [n for _, n in posted]
        label = ", ".join(f"Design {n}" for n in numbers)
        text = (
            f"✅ Posted {label} to {target.mention}.\n"
            f"**Who made {'it' if len(posted) == 1 else 'them'}?** Pick below."
        )
        if notes:
            text += "\n" + "\n".join(notes)

        view = SubmitterPickerView(session["admin_id"], [d for d, _ in posted], numbers)
        view.message = await message.reply(text, view=view, mention_author=False)

    async def _finish(self, thread: discord.Thread, session: dict):
        designs = db.get_designs(session["festival_id"])
        missing = [d["number"] for d in designs if not d["submitter_id"]]
        db.delete_upload_session(thread.id)

        text = f"✅ Upload chat closed. The festival now has **{len(designs)}** design(s)."
        if missing:
            text += (
                "\n⚠️ Still missing a submitter: "
                + ", ".join(f"Design {n}" for n in missing)
                + ". Set each with `/editdesign design_number:N submitter:@user` "
                "before `/startvote`."
            )
        else:
            text += "\nEvery design has a submitter. Next: `/startvote`."
        await thread.send(text)

        try:
            await thread.edit(archived=True)
        except discord.HTTPException:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(UploadCog(bot))
