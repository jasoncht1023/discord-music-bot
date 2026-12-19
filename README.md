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

### Logging:
- Application and yt-dlp logs are written to the console and `logs/musicbot.log` with timestamps.
- The log file rotates at 512 MB and keeps up to three backups.
- FFmpeg writes its own diagnostics directly to stderr. Those lines are not formatted by Python's logger but will go to `/logs/bot-console.log` if the bot is started using `start_bot.sh`