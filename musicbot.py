import discord
import asyncio
from discord.ext import commands
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path

WRITE_LOG_TO_FILE = os.environ.get("WRITE_LOG_TO_FILE", "").strip().lower() == "true"

if WRITE_LOG_TO_FILE:
    log_dir = Path(__file__).resolve().parent / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_handlers = [
        RotatingFileHandler(
            log_dir / "musicbot.log",
            maxBytes=512 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8"
        )
    ]
else:
    log_handlers = [logging.StreamHandler()]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=log_handlers
)
logger = logging.getLogger(__name__)

bot = commands.Bot(
    command_prefix = '!', 
    intents = discord.Intents.all()
)
token = ""
with open("token.txt") as file:
    token = file.read()

@bot.event
async def on_ready():
    logger.info("Bot logged in as %s", bot.user)

@bot.event
async def on_error(event, *args):
    logger.exception("Unhandled exception in event %s", event)

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        logger.info("Unknown command (guild_id=%s)", getattr(ctx.guild, "id", None))
        return
    logger.error(
        "Command failed (command=%s, guild_id=%s)",
        getattr(ctx.command, "qualified_name", None),
        getattr(ctx.guild, "id", None),
        exc_info=(type(error), error, error.__traceback__),
    )

@bot.command()
async def bothelp(ctx):
    message_embed = discord.Embed()
    message_embed.description = "Command list:\n!join\n!play <song name/url>\n!insert <song name/url>\n!queue\n!remove <queue number/all>\n!shuffle\n!skip\n!pause\n!resume\n!loop"
    await ctx.send(embed=message_embed)

async def load():
    for filename in os.listdir("./cogs"):
        if filename.endswith(".py"):
            await bot.load_extension(f"cogs.{filename[:-3]}")

async def main():
    async with bot:
        await load()
        await bot.start(token)

try:
    asyncio.run(main())
except Exception:
    logger.exception("Bot terminated with an unhandled exception")
    raise

