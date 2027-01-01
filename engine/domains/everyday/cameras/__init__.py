"""
Cameras (the "cameras" domain agent, engine/domains/everyday/cameras/agent.py).

    store.py    the cameras the owner added (data/cameras/cameras.json) and their credentials (SecretStore)
    onvif.py    ONVIF without extra libraries: WS-Discovery on the LAN, PTZ, event pull, event XML parsing
    ffmpeg.py   snapshots, short clips, GIF / JPEG exports, frames for the motion check, the MJPEG live view
    feed.py     authenticated streams opened in-process by PyAV and piped to ffmpeg (no credential in any argv)
    motion.py   local frame-difference motion (a relative measure: hardware-agnostic)
    archive.py  the local searchable archive (date, camera, description) and its retention to CarlEgid's trash
    vision.py   analysis by the LOCAL vision model only, never face recognition, false-alarm filtering
    blink.py    Blink through blinkpy (optional, online after the user's OK)
    blink_usb.py   the clips on a Blink Sync Module 2's USB drive (list, download, delete)
    blink_live.py  a Blink live view, relayed by blinkpy on a local port and read by ffmpeg
    hls.py      live sessions with an HLS output in a temporary folder, served to the owner, removed at the end
    lease.py    the webcam / microphone of this computer shared with background readings (they give way to you)
    modules.py  module hooks: RTSP / ONVIF and Blink built in, Home Assistant plugged in by its own agent
    tools.py    the agent's tools

Owner only. Images and clips stay on this computer. Arming / disarming, PTZ moves and every setting change ask the
user first. CarlEgid never records continuously.
"""
