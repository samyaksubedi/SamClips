"""
live — Phase 5: live streams + chat.

    chat.py      read chat: Twitch live (IRC), YouTube live, Kick live, YouTube replays (VOD chat)
    spikes.py    find moments where chat explodes (messages/5 s vs the recent normal + hype words)
    platforms.py which platform a URL is, is the channel live, how to get the stream URL
    recorder.py  record a live stream in 10-minute pieces while logging its chat
    watcher.py   the always-on loop: check watchlist → record → on a chat spike cut a clip
"""
