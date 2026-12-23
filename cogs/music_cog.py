import discord
import asyncio
from discord.ext import commands
from yt_dlp import YoutubeDL
import io
import logging
import os
import re
import shlex
import threading
import time
import random

logger = logging.getLogger(__name__)
HTTP_FORBIDDEN = re.compile(r"(?:HTTP error|Server returned) 403\b", re.IGNORECASE)
STREAM_HEADERS = {"accept", "accept-language", "origin", "referer", "user-agent"}

class FFmpegLogWriter(io.RawIOBase):
    def __init__(self):
        self._buffer = bytearray()
        self.finished = threading.Event()
        self.forbidden = False

    def writable(self):
        return True

    def write(self, data):
        if not data:
            self.flush()
            self.finished.set()
            return 0
        self._buffer.extend(data)
        while True:
            line_end = self._buffer.find(b"\n")
            if line_end < 0:
                break
            line = bytes(self._buffer[:line_end]).rstrip(b"\r").decode("utf-8", errors="replace")
            del self._buffer[:line_end + 1]
            self.log_line(line)

        if len(self._buffer) > 8192:
            self.log_line(bytes(self._buffer).decode("utf-8", errors="replace"))
            self._buffer.clear()
        return len(data)

    def flush(self):
        if self._buffer:
            self.log_line(bytes(self._buffer).decode("utf-8", errors="replace"))
            self._buffer.clear()

    def log_line(self, line):
        if not line.strip():
            return
        if HTTP_FORBIDDEN.search(line):
            self.forbidden = True
        level = logging.ERROR if "error" in line.casefold() or "failed" in line.casefold() else logging.WARNING
        logger.log(level, "FFmpeg: %s", line)


class StreamAudio(discord.FFmpegPCMAudio):
    def __init__(self, url, **options):
        self.diagnostics = FFmpegLogWriter()
        self.started = False
        self.startup_forbidden = False
        super().__init__(url, stderr=self.diagnostics, **options)

    def read(self):
        frame = super().read()
        if frame:
            self.started = True
        elif not self.started:
            # discord.py drains stderr on another thread, which can lag behind stdout EOF.
            self.diagnostics.finished.wait(timeout=0.25)
            # discord.py may also have consumed stderr when it checked the process exit code.
            self.startup_forbidden = self.diagnostics.forbidden or bool(
                HTTP_FORBIDDEN.search(str(self._current_error or ""))
            )
        return frame


class YtDlpLogger:
    def debug(self, message):
        if message.startswith("[debug]"):
            logger.debug("%s", message)
        else:
            logger.info("%s", message)

    def warning(self, message):
        logger.warning("%s", message)

    def error(self, message):
        logger.error("%s", message)

class MusicCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.current_song = {}                              # stores the song currently playing in all servers
        self.music_queue = {}                               # stores the song queues of all servers
        self.server_status = {}                             # stores status flags of all servers, containing: is_playing, is_looping
        self.last_action = {}                               # stores last action (play / join) time and ctx for all servers
        self.retry_tasks = {}
        try:
            self.max_403_retries = int(os.environ.get("MUSICBOT_403_RETRIES", "1"))
            if self.max_403_retries < 0:
                raise ValueError
        except ValueError:
            logger.warning("MUSICBOT_403_RETRIES must be a non-negative integer; using 1")
            self.max_403_retries = 1
        self.YDL_OPTIONS = {
            "format": "bestaudio/best",
            "youtube_include_dash_manifest": False, 
            "extractor_args": {
                "youtube": {
                    "player_client": ["default"],
                    "skip": ["dash", "hls"],
                }
            },
            "noplaylist": False,
            "default_search": "auto",
            "skip_download": True,
            "logger": YtDlpLogger()
        }
        self.FFMPEG_OPTIONS = {
            "before_options": "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5", 
            "options": "-vn"
        }

        self.timeout_interval = self.bot.loop.create_task(self.timeout_check())

    # checks for timeout for all servers every 60 seconds
    # disconnects the bot of the server for inactivity of 10 minutes
    async def timeout_check(self):
        while True:
            for server_id in list(self.last_action.keys()):
                if server_id not in self.last_action:
                    continue
                if (self.last_action[server_id]["time"] + 600 < time.time()):
                    if (server_id in self.server_status and self.server_status[server_id]["is_playing"] == True):
                        self.last_action[server_id]["time"] = time.time()
                    else:
                        voice_client = self.bot.get_guild(server_id).voice_client
                        ctx = self.last_action[server_id]["ctx"]
                        await ctx.send(embed=discord.Embed(description="Disconnected due to inactivity"))  
                        if (voice_client is not None):
                            voice_client.stop()
                            await voice_client.disconnect()
            await asyncio.sleep(60) 
                
    @commands.Cog.listener()
    async def on_ready(self):
        logger.info("Loaded MusicCog")
    
    # delete all states associated to the server when being disconnected from voice channel
    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if (member == self.bot.user):
            if (before.channel is not None and after.channel is None):                 # check if the bot was disconnected from the voice channel
                server_id = before.channel.guild.id
                self._cancel_retry(server_id)
                if (server_id in self.current_song):
                    del self.current_song[server_id]
                if (server_id in self.music_queue):
                    del self.music_queue[server_id]
                if (server_id in self.server_status):
                    del self.server_status[server_id]
                if (server_id in self.last_action):
                    del self.last_action[server_id]
                
    # search audio source from user input
    def search_yt(self, query, *, check_formats=False):
        options = self.YDL_OPTIONS.copy()
        if check_formats:
            options.update(check_formats="selected", noplaylist=True)
        with YoutubeDL(options) as ydl:
            try:
                info = ydl.extract_info(query, download=False)
                entries = info.get("entries", [info])
            except Exception:
                logger.exception("yt-dlp extraction failed")
                return []
        songs = []
        for entry in entries:
            if ((not entry) or (not entry.get('url'))):
                continue
            songs.append({
                "source": entry["url"],
                "title": entry["title"],
                "yt_url": entry["webpage_url"],
                "http_headers": entry.get("http_headers") or {}
            })
        return songs

    def _cancel_retry(self, server_id):
        task = self.retry_tasks.pop(server_id, None)
        if task is not None:
            task.cancel()

    def _after_playback(self, vc, server_id, track, source, retries_left, error):
        if self.current_song.get(server_id) is not track or not vc.is_connected():
            return
        if error is not None:
            logger.error("Audio playback callback failed (guild_id=%s): %s", server_id, error)
        if source.startup_forbidden:
            if retries_left:
                self.retry_tasks[server_id] = self.bot.loop.create_task(
                    self._retry_track(vc, server_id, track, retries_left)
                )
            else:
                self._fail_track(vc, server_id, track, "the media server returned HTTP 403")
            return
        if not source.started and retries_left < self.max_403_retries:
            self._fail_track(vc, server_id, track, "the refreshed stream could not be opened")
            return
        self.play_next(vc, server_id)

    async def _retry_track(self, vc, server_id, track, retries_left):
        song = track[0]
        try:
            for remaining in range(retries_left - 1, -1, -1):
                logger.info("Refreshing stream after HTTP 403 (guild_id=%s, title=%r)", server_id, song["title"])
                refreshed = await asyncio.to_thread(self.search_yt, song["yt_url"], check_formats=True)
                if self.current_song.get(server_id) is not track or not vc.is_connected():
                    return
                if refreshed:
                    song["source"] = refreshed[0]["source"]
                    song["http_headers"] = refreshed[0]["http_headers"]
                    try:
                        self._start_track(vc, server_id, track, remaining)
                    except discord.ClientException as error:
                        logger.error("Could not start refreshed stream (guild_id=%s): %s", server_id, error)
                        self._fail_track(vc, server_id, track, "the refreshed stream could not be opened")
                    return
            self._fail_track(vc, server_id, track, "no playable stream was found after HTTP 403")
        finally:
            if self.retry_tasks.get(server_id) is asyncio.current_task():
                self.retry_tasks.pop(server_id)

    def _fail_track(self, vc, server_id, track, reason):
        self.server_status[server_id]["is_looping"] = False
        message = f"Could not play **{track[0]['title']}**: {reason}."
        self.bot.loop.create_task(track[2].send(embed=discord.Embed(description=message)))
        self.play_next(vc, server_id)

    def create_audio_source(self, song):
        before_options = self.FFMPEG_OPTIONS["before_options"]
        headers = "".join(
            f"{name}: {value}\r\n"
            for name, value in song.get("http_headers", {}).items()
            if name.lower() in STREAM_HEADERS and "\r" not in value and "\n" not in value
        )
        if headers:
            before_options += f" -headers {shlex.quote(headers)}"
        return StreamAudio(song["source"], before_options=before_options, options=self.FFMPEG_OPTIONS["options"])

    def _start_track(self, vc, server_id, track, retries_left):
        source = self.create_audio_source(track[0])
        try:
            vc.play(source, after=lambda error: self.bot.loop.call_soon_threadsafe(
                self._after_playback, vc, server_id, track, source, retries_left, error
            ))
        except Exception:
            source.cleanup()
            raise

    # play the next song in the queue when the current song is finished
    # play the current song when it is looping instead of the next song in the queue
    def play_next(self, vc, server_id):
        if (server_id not in self.last_action
            or server_id not in self.server_status
            or server_id not in self.music_queue
        ):
            logger.info("Ignoring playback callback after guild state was cleared (guild_id=%s)", server_id)
            return
        logger.debug("Advancing playback (guild_id=%s)", server_id)
        self.last_action[server_id]["time"] = time.time()
        status = self.server_status[server_id]
        track = self.current_song.pop(server_id, None)
        status["is_playing"] = False
        if status["is_looping"] and track is not None:
            logger.info("Looping track (guild_id=%s, title=%r)", server_id, track[0]["title"])
        elif self.music_queue[server_id]:
            track = self.music_queue[server_id].pop(0)
            song = track[0]
            logger.info("Starting track (guild_id=%s, title=%r)", server_id, song["title"])
            message = f"Now playing: [{song['title']}]({song['yt_url']})"
            self.bot.loop.create_task(track[2].send(embed=discord.Embed(description=message)))
        else:
            return
        self._start_track(vc, server_id, track, self.max_403_retries)
        self.current_song[server_id] = track
        status["is_playing"] = True

    # join the voice channel of the command sender
    @commands.command()
    async def join(self, ctx):                                          
        server_id = ctx.message.guild.id
        self.last_action[server_id] = { "time": time.time(), "ctx": ctx }
        if (ctx.author.voice is None):
            await ctx.send(embed=discord.Embed(description="You are not in a voice channel"))
        voice_channel = ctx.author.voice.channel
        if (ctx.voice_client is None):
            await voice_channel.connect()
        else:
            await ctx.voice_client.move_to(voice_channel)

    async def add_songs(self, ctx, query, is_insert):
        server_id = ctx.message.guild.id
        voice_channel = None
        self.last_action[server_id] = { "time": time.time(), "ctx": ctx }
        if (self.server_status.get(server_id) == None):
            self.server_status[server_id] = { "is_playing": False, "is_looping": False }
        if (ctx.author.voice is None):                                                             # join the command sender's voice channel or ask the sender to join one
            await ctx.send(embed=discord.Embed(description="Connect to a voice channel to play music"))
        elif (ctx.voice_client is None):
            await ctx.author.voice.channel.connect()
            voice_channel = ctx.voice_client.channel
        elif (ctx.author.voice.channel == ctx.voice_client.channel):
            voice_channel = ctx.voice_client.channel
        elif (self.server_status[server_id]["is_playing"] == True and ctx.author.voice.channel != ctx.voice_client.channel):
            await ctx.send(embed=discord.Embed(description="You have to be in the same voice channel as the bot"))            
        else:
            await ctx.voice_client.disconnect()
            await ctx.author.voice.channel.connect()
            voice_channel = ctx.author.voice.channel
        if (server_id not in self.music_queue):
            self.music_queue[server_id] = []
        if (ctx.author.voice is not None and ctx.author.voice.channel == voice_channel):           # add the song to the queue and start playing
            if any(x in query for x in ['youtube.com/playlist', '&list=', 'playlist?list=']):
                await ctx.send(embed=discord.Embed(description="Extracting playlist. Please wait...")) 
            songs = self.search_yt(query)
            if (len(songs) == 0):
                await ctx.send(embed=discord.Embed(description="Could not download the song. Try another keyword"))
            else:
                if (is_insert == False):                                                           # append songs at the end 
                    for song in songs:
                        self.music_queue[server_id].append([song, voice_channel, ctx.channel])
                else:                                                                              # insert songs at the front
                    new_music_queue = []
                    for song in songs:
                        new_music_queue.append([song, voice_channel, ctx.channel])
                    new_music_queue.extend(self.music_queue[server_id])
                    self.music_queue[server_id] = new_music_queue
                if (len(songs) > 1 or (self.server_status[server_id]["is_playing"] == True and len(songs) == 1)):
                    if (len(songs) == 1):
                        message = f"Added to the queue: [{songs[0]['title']}]({songs[0]['yt_url']})" 
                    else:
                        lines = [f"{i}. [{s['title']}]({s['yt_url']})" for i, s in enumerate(songs[:10], 1)]
                        if (len(songs) > 10):
                            lines.append(f"... and {len(songs) - 10} more")
                        message = f"Added {len(songs)} songs to the queue:\n" + "\n".join(lines)
                    await ctx.send(embed=discord.Embed(description=message)) 
                if (self.server_status[server_id]["is_playing"] == False):
                    self.play_next(ctx.voice_client, server_id)

    # play song in the voice channel of the command sender, append at the end of the music queue
    @commands.command()
    async def play(self, ctx, *, query):
        await self.add_songs(ctx, query, is_insert=False)

    # play song in the voice channel of the command sender, insert at the front of the music queue
    @commands.command()
    async def insert(self, ctx, *, query):
        await self.add_songs(ctx, query, is_insert=True)

    # show the song queue
    @commands.command()
    async def queue(self, ctx):
        retval = "Song queue:\n"
        server_id = ctx.message.guild.id
        if (server_id not in self.music_queue):
            message = "No song in the queue"
        else:
            for i in range(0, len(self.music_queue[server_id])):
                retval += f"{str(i+1)}. [{self.music_queue[server_id][i][0]['title']}]({self.music_queue[server_id][i][0]['yt_url']})\n"
            if retval != "Song queue:\n":
                message = retval
            else:
                message = "No song in the queue"
        await ctx.send(embed=discord.Embed(description=message))

    # remove songs in the song queue
    @commands.command()                                                                                 
    async def remove(self, ctx, q_num):
        server_id = ctx.message.guild.id
        if (q_num == 'all'):                                                                                    # remove all the songs
            message = "All queued songs have been remove"
            self.music_queue[server_id] = []    
        elif (q_num.isdigit() == False or int(q_num) < 1 or int(q_num) > (len(self.music_queue[server_id]))):   # report for wrong input
            message = "Please enter a correct queue number"
        else:
            message = f"Song removed: [{self.music_queue[server_id][int(q_num)-1][0]['title']}]({self.music_queue[server_id][int(q_num)-1][0]['yt_url']})"           
            self.music_queue[server_id].pop(int(q_num)-1)                                                       # remove a specific song
        await ctx.send(embed=discord.Embed(description=message))   

    # shuffle the song queue
    @commands.command()
    async def shuffle(self, ctx):
        server_id = ctx.message.guild.id
        if (not self.music_queue.get(server_id) or len(self.music_queue[server_id]) < 2):
            return await ctx.send(embed=discord.Embed(description="Not enough songs in queue to shuffle"))
        random.shuffle(self.music_queue[server_id])
        await ctx.send(embed=discord.Embed(description="Queue shuffled"))
    
    # skip the current song and initiate to play the next song
    @commands.command()
    async def skip(self, ctx):
        server_id = ctx.message.guild.id
        vc = ctx.voice_client
        status = self.server_status.get(server_id)
        if vc is not None and status is not None:
            was_looping = status["is_looping"]
            status["is_looping"] = False
            self.current_song.pop(server_id, None)
            self._cancel_retry(server_id)
            vc.stop()
            self.play_next(vc, server_id)
            if was_looping:
                await ctx.send(embed=discord.Embed(description="Loop is disabled"))
            await ctx.send(embed=discord.Embed(description="Song skipped"))
    
    # pause the current song
    @commands.command()       
    async def pause(self, ctx):
        server_id = ctx.message.guild.id
        if (self.server_status.get(server_id) == None or self.server_status[server_id]["is_playing"] == False):
            message = "No song is playing now"    
        elif (ctx.voice_client.is_paused() == True):
            message = "Song is already paused"
        elif not ctx.voice_client.is_playing():
            message = "No song is playing now"
        else:
            ctx.voice_client.pause()
            message = "Song paused"
        await ctx.send(embed=discord.Embed(description=message))
    
    # resume the current song
    @commands.command()                                         
    async def resume(self, ctx):
        server_id = ctx.message.guild.id
        if (self.server_status.get(server_id) == None or self.server_status[server_id]["is_playing"] == False):
            message = "No song is playing now"
        elif (ctx.voice_client.is_paused() == False):
            message = "Song is already playing"
        else:
            ctx.voice_client.resume()
            message = "Song resumed"
        await ctx.send(embed=discord.Embed(description=message))
    
    # loop the current playing song
    @commands.command()                                             
    async def loop(self, ctx):
        server_id = ctx.message.guild.id
        if (self.server_status[server_id]["is_looping"] == False):
            message = "Loop is enabled"
        else:
            message = "Loop is disabled"
        self.server_status[server_id]["is_looping"] = not(self.server_status[server_id]["is_looping"])
        await ctx.send(embed=discord.Embed(description=message))
    
    # disconnect the bot
    @commands.command()                                             
    async def disconnect(self, ctx):
        if (ctx.voice_client is not None):
            server_id = ctx.message.guild.id
            self.current_song.pop(server_id, None)
            self._cancel_retry(server_id)
            ctx.voice_client.stop()
            await ctx.voice_client.disconnect()

async def setup(bot):
    await bot.add_cog(MusicCog(bot))