import discord
import asyncio
from discord.ext import commands
from yt_dlp import YoutubeDL
import io
import logging
import time
import random
import shlex

logger = logging.getLogger(__name__)

class FFmpegLogWriter(io.RawIOBase):
    def __init__(self):
        self._buffer = bytearray()

    def writable(self):
        return True

    def write(self, data):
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
        level = logging.ERROR if "error" in line.casefold() or "failed" in line.casefold() else logging.WARNING
        logger.log(level, "FFmpeg: %s", line)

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
        self.YDL_OPTIONS = {
            "format": "bestaudio/best",
            "youtube_include_dash_manifest": False, 
            "extractor_args": {
                "youtube": {
                    "player_client": ["default"],
                    "skip": ["dash", "hls"],
                    "formats": "missing_pot"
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
                if (server_id in self.current_song):
                    del self.current_song[server_id]
                if (server_id in self.music_queue):
                    del self.music_queue[server_id]
                if (server_id in self.server_status):
                    del self.server_status[server_id]
                if (server_id in self.last_action):
                    del self.last_action[server_id]
                
    # search audio source from user input
    def search_yt(self, query):                              
        with YoutubeDL(self.YDL_OPTIONS) as ydl:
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
                "http_headers": entry.get("http_headers", {})
            })
        return songs

    def _after_playback(self, vc, server_id, error):
        if error is not None:
            logger.error("Audio playback callback failed (guild_id=%s): %s", server_id, error)
        self.bot.loop.call_soon_threadsafe(self.play_next, vc, server_id)

    def create_audio_source(self, url, http_headers=None):
        ffmpeg_options = self.FFMPEG_OPTIONS.copy()
        if http_headers:
            headers = "".join(f"{name}: {value}\r\n" for name, value in http_headers.items())
            ffmpeg_options["before_options"] += f" -headers {shlex.quote(headers)}"
        return discord.FFmpegPCMAudio(
            url,
            stderr=FFmpegLogWriter(),
            **ffmpeg_options
        )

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
        if (self.server_status[server_id]["is_looping"] == True):
            self.server_status[server_id]["is_playing"] = True
            song = self.current_song[server_id][0]
            m_url = song["source"]
            logger.info("Looping track (guild_id=%s, title=%r)", server_id, self.current_song[server_id][0]["title"])
            vc.play(
                self.create_audio_source(m_url, song.get("http_headers")),
                after=lambda e: self._after_playback(vc, server_id, e)
            )
        elif (len(self.music_queue[server_id]) > 0):                                              # play the next song in the queue when queue is not empty
            self.server_status[server_id]["is_playing"] = True
            m_url = self.music_queue[server_id][0][0]['source']
            logger.info("Starting queued track (guild_id=%s, title=%r)", server_id, self.music_queue[server_id][0][0]["title"])
            message = f"Now playing: [{self.music_queue[server_id][0][0]['title']}]({self.music_queue[server_id][0][0]['yt_url']})"
            self.bot.loop.create_task(self.music_queue[server_id][0][2].send(embed=discord.Embed(description=message)))      # show the next song that is going to play
            self.current_song[server_id] = self.music_queue[server_id].pop(0)
            vc.play(
                self.create_audio_source(
                    m_url,
                    self.current_song[server_id][0].get("http_headers"),
                ),
                after=lambda e: self._after_playback(vc, server_id, e)
            )
        else:
            self.server_status[server_id]["is_playing"] = False

    # start to play the song, usually when no song is playing currently
    async def play_music(self, vc, server_id):
        if (len(self.music_queue[server_id]) > 0):
            self.server_status[server_id]["is_playing"] = True
            m_url = self.music_queue[server_id][0][0]['source']
            logger.info("Starting track (guild_id=%s, title=%r)", server_id, self.music_queue[server_id][0][0]["title"])
            message = f"Now playing: [{self.music_queue[server_id][0][0]['title']}]({self.music_queue[server_id][0][0]['yt_url']})"
            await self.music_queue[server_id][0][2].send(embed=discord.Embed(description=message))       # show the next song that is going to play
            self.current_song[server_id] = self.music_queue[server_id].pop(0)
            vc.play(
                self.create_audio_source(
                    m_url,
                    self.current_song[server_id][0].get("http_headers"),
                ),
                after=lambda e: self._after_playback(vc, server_id, e)
            )
        else:
            self.server_status[server_id]["is_playing"] = False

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
                    await self.play_music(ctx.voice_client, server_id)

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
        if (ctx.voice_client != None):
            if (self.server_status[server_id]["is_looping"] == True):
                self.server_status[server_id]["is_looping"] = False
                await ctx.send(embed=discord.Embed(description="Loop is disabled")) 
            self.server_status[server_id]["is_playing"] = False
            await ctx.send(embed=discord.Embed(description="Song skipped"))
            ctx.voice_client.stop()
    
    # pause the current song
    @commands.command()       
    async def pause(self, ctx):
        server_id = ctx.message.guild.id
        if (self.server_status.get(server_id) == None or self.server_status[server_id]["is_playing"] == False):
            message = "No song is playing now"    
        elif (ctx.voice_client.is_paused() == True):
            message = "Song is already paused"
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
            ctx.voice_client.stop()
            await ctx.voice_client.disconnect()

async def setup(bot):
    await bot.add_cog(MusicCog(bot))