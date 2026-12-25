"""Film the private desktop while a test drives Softfall. Only for use inside desk.sh.

with Film(folder) as film: film.say("scroll") ... film.cut("demo.mp4") adds the voice and the words as subtitles.
"""

import json
import subprocess
import time
from pathlib import Path

from drive import bus, cache, events, say
from gi.repository import GLib

CAST = "org.gnome.Mutter.ScreenCast"


def call(path, iface, method, args=None):
    return bus.call_sync(CAST, path, iface, method, args, None, 0, 10000, None)


class Film:
    def __init__(self, folder):
        self.folder, self.marks = Path(folder), []
        self.folder.mkdir(parents=True, exist_ok=True)

    def __enter__(self):
        self.audio = [subprocess.Popen([p], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for p in ("pipewire", "wireplumber")]
        time.sleep(2)
        session = call("/org/gnome/Mutter/ScreenCast", CAST, "CreateSession", GLib.Variant("(a{sv})", ({},))).unpack()[0]
        stream = call(session, CAST + ".Session", "RecordMonitor", GLib.Variant("(sa{sv})", ("", {"cursor-mode": GLib.Variant("u", 1)}))).unpack()[0]
        node, loop = [], GLib.MainLoop()
        bus.signal_subscribe(CAST, CAST + ".Stream", "PipeWireStreamAdded", stream, None, 0, lambda *a: (node.append(a[5].unpack()[0]), loop.quit()))
        call(session, CAST + ".Session", "Start")
        GLib.timeout_add_seconds(8, loop.quit)
        loop.run()
        self.raw = self.folder / "raw.mkv"
        self.raw.unlink(missing_ok=True)
        steps = [["pipewiresrc", f"path={node[0]}", "do-timestamp=true", "keepalive-time=33"], ["videorate"], ["video/x-raw,framerate=30/1"], ["videoconvert"], ["queue"],
                 ["x264enc", "speed-preset=veryfast", "bitrate=8000", "threads=6"], ["h264parse"], ["matroskamux"], ["filesink", f"location={self.raw}"]]
        self.gst = subprocess.Popen(["gst-launch-1.0", "-q", "-e", *" ! ".join(" ".join(s) for s in steps).split()], stdout=subprocess.DEVNULL)
        time.sleep(1.5)
        return self

    def say(self, sample, words):
        began, end = say(sample)
        self.marks.append({"at": began, "end": end, "words": words, "wav": str(cache / f"wav/{sample}.wav")})
        return began, end

    def __exit__(self, *_):
        self.stop = time.monotonic()
        self.gst.send_signal(2)
        self.gst.wait(30)
        for p in self.audio:
            p.terminate()
        (self.folder / "marks.json").write_text(json.dumps({"stop": self.stop, "marks": self.marks, "events": events()}))

    def cut(self, name):
        length = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", self.raw], text=True))
        zero = self.stop - length
        inputs, sound, picture = ["-i", str(self.raw)], [], "[0:v]pad=iw:ih+64:0:0:0x14151b"
        for i, m in enumerate(self.marks, 1):
            at, end = m["at"] - zero, m["end"] - zero
            text = self.folder / f"words{i}.txt"
            text.write_text(f"“{m['words']}”")
            inputs += ["-i", m["wav"]]
            sound.append(f"[{i}:a]aformat=sample_rates=48000:channel_layouts=mono,adelay={int(at * 1000)}[a{i}]")
            picture += f",drawtext=textfile={text}:font=Inter:fontcolor=0xeef0f5:fontsize=22:x=(w-text_w)/2:y=h-43:enable='between(t,{at:.2f},{end + 1:.2f})'"
        start = max(0, self.marks[0]["at"] - zero - 1.2)
        mix = "".join(f"[a{i}]" for i in range(1, len(sound) + 1)) + f"amix=inputs={len(sound)}:normalize=0,apad[a]"
        subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join([picture + "[v]", *sound, mix]), "-map", "[v]", "-map", "[a]", "-ss", f"{start:.2f}",
                        "-t", f"{length - start:.2f}", "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", self.folder / name], check=True)
        self.length = length - start
        for e in events():
            if e["t"] in ("start", "hold", "say", "ignored"):
                print(f"{e['at'] - zero - start:6.2f}", e["t"], e.get("kind", ""), str(e.get("what", e.get("text", "")))[:90])
