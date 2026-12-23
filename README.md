# Discord Music Bot

A discord music bot to stream youtube audio in the discord servers. Host your own discord music bot in your servers. Developed using Python.

### Supported functions / commands:
- Stream youtube audio in your servers
	- !play, !insert, !join, !queue, !remove, !shuffle, !skip, !pause, !resume, !loop, !disconnect
- Download audio file from youtube
	- !download, !downloadhelp

### Hosting:
- Prerequisites:
	- [Python](https://www.python.org/downloads/)
	- [FFmpeg](http://ffmpeg.org/download.html)
	- [discord.py](https://discordpy.readthedocs.io/en/stable/) (Python library)
	- [yt-dlp](https://github.com/yt-dlp/yt-dlp) (Python library)
- Setup:
	- Clone or download the repository
	- Create a "token.txt" file in the root folder and paste your discord bot token in the file
	- Create the environment with `python3 -m venv venv` and install dependencies with `venv/bin/pip install -r requirements.txt`
	- Start the bot by `venv/bin/python musicbot.py`
	- On Linux, you can run `bash scripts/start_bot.sh` to start the bot in the background and run `bash scripts/stop_bot.sh` to stop it
	- After changing pinned versions in `requirements.txt`, stop the bot and run `bash scripts/upgrade_dependencies.sh`
	- If YouTube returns HTTP 403 before a track starts, the bot refreshes the stream URL and retries once by default. Set `MUSICBOT_403_RETRIES` to change the number of additional attempts (`0` disables retries), for example `MUSICBOT_403_RETRIES=2 bash scripts/start_bot.sh`. The bot checks alternate formats only on a retry.

### Logging:
- By default, application, yt-dlp, and FFmpeg logs go to the console. `scripts/start_bot.sh` sets `WRITE_LOG_TO_FILE=true` to select file logging and create `logs/` if needed.
- File logs go to `logs/musicbot.log`, rotating at 512 MB with up to three backups.
- FFmpeg log lines have timestamps and include the full diagnostics.
