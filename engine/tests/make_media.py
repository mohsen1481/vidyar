"""Create synthetic test media: speech with pauses, a retake and a filler; screen + face recordings with offset/noise."""
import subprocess
import sys
from pathlib import Path

out = Path(sys.argv[1] if len(sys.argv) > 1 else "testmedia")
out.mkdir(parents=True, exist_ok=True)

lines = [
    ("Hello and welcome to this tutorial.", 1.8),
    ("Today we will learn how to", 0.9),
    ("Today we will learn how to edit videos automatically.", 0.5),
    ("um", 0.6),
    ("First, open the application and choose your files.", 2.5),
    ("Then press the big button and wait a moment.", 0.4),
    ("That is all for today. Thanks for watching.", 1.5),
]


def run(cmd):
    subprocess.run(cmd, check=True, capture_output=True)


parts = []
for i, (txt, pause) in enumerate(lines):
    p = out / f"l{i}.wav"
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"flite=text='{txt}':voice=slt", "-ar", "48000", "-ac", "1", str(p)])
    parts.append(p)
    s = out / f"s{i}.wav"
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=mono", "-t", str(pause), str(s)])
    parts.append(s)
lst = out / "list.txt"
lst.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
speech = out / "speech.wav"
run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "1.2", str(out / "lead.wav")])
lst.write_text(f"file '{(out / 'lead.wav').resolve()}'\n" + lst.read_text())
run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c:a", "pcm_s16le", str(speech)])
dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(speech)],
                           capture_output=True, text=True).stdout)
# screen recording: test pattern + clean audio (mkv, like OBS)
run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"testsrc2=s=1920x1080:r=30:d={dur}", "-i", str(speech),
     "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(out / "screen.mkv")])
# face cam: starts 1.37 s earlier (so the same audio appears later), noisier mic, 25 fps
run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=0x553377:s=1280x720:r=25:d={dur + 3}",
     "-f", "lavfi", "-i", f"anoisesrc=a=0.02:d={dur + 3}:r=48000",
     "-i", str(speech), "-filter_complex",
     "[2:a]adelay=1370,volume=0.8[d];[d][1:a]amix=inputs=2:duration=longest:normalize=0[a]",
     "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-t", str(dur + 3),
     str(out / "face.mp4")])
print(out.resolve(), dur)
