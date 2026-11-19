"""
vision — understanding what's on screen (Phase 2a smart cropping).

    frames.py    fast frame reading through ffmpeg (small, downscaled frames)
    faces.py     face detection (YuNet neural net, Haar fallback)
    shots.py     camera-cut detection (PySceneDetect)
    facecam.py   find a streamer's webcam box in gaming videos
    analyzer.py  decide the layout + crop for every shot of a clip
"""
