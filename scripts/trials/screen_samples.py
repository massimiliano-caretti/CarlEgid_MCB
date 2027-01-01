"""
The sample files of the media screens and of the Parakeet step (screens_media.py, trial_gpu_benches.py), made by
run_all.py --prepare before the timed part, on the CPU, from nothing downloaded: ffmpeg's own sources (colours, sine
tones, silence), the synthetic Italian speech set of scripts/bench/stt_compare.py --make-set (the installed Piper
voices), a .docx and two PDFs written here byte by byte (the scanned one drawn with Pillow). Each file is made only
when missing; what cannot be made is reported with why (its screens are then not_measured).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TABLE = (("Mese", "Entrate", "Uscite"), ("Gennaio", "2100", "980"), ("Febbraio", "2300", "1240"),
         ("Marzo", "1900", "1105"))
MEETING = ("Verbale. La riunione di progetto è fissata per il 12 marzo alle ore 10 in sala B. Ordine del giorno: "
           "budget e calendario dei rilasci.\n")
CONTRACT = ("Contratto di fornitura. Il fornitore consegna i beni entro {days} giorni dall'ordine. Il prezzo è "
            "fisso per dodici mesi.")
MELODY = r"sin(2*PI*(330+110*floor(mod(t*2\,4)))*t)*0.4"     # the comma escaped: lavfi splits options on it


def ffmpeg(*args: str, run=subprocess.run) -> str:
    """'' when ffmpeg made the file, else why not."""
    if not shutil.which("ffmpeg"):
        return "ffmpeg is not installed"
    done = run(["ffmpeg", "-y", "-loglevel", "error", *args], capture_output=True, text=True, timeout=300)
    return "" if done.returncode == 0 else f"ffmpeg exited {done.returncode}: {done.stderr[-200:]}"


def _color(colour: str, seconds: float) -> list[str]:
    return ["-f", "lavfi", "-i", f"color=c={colour}:s=320x240:r=10:d={seconds}"]


def docx(path: Path, tracked: bool) -> None:
    body = CONTRACT.format(days=30)
    if tracked:
        run = ('<w:r><w:t xml:space="preserve">Contratto di fornitura. Il fornitore consegna i beni entro </w:t></w:r>'
               '<w:del w:id="1" w:author="Revisore" w:date="2026-12-01T10:00:00Z"><w:r><w:delText>30</w:delText>'
               '</w:r></w:del><w:ins w:id="2" w:author="Revisore" w:date="2026-12-01T10:00:00Z"><w:r><w:t>90</w:t>'
               '</w:r></w:ins><w:r><w:t xml:space="preserve"> giorni dall\'ordine. Il prezzo è fisso per dodici mesi.'
               '</w:t></w:r>')
    else:
        run = f'<w:r><w:t xml:space="preserve">{body}</w:t></w:r>'
    document = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="http://schemas.'
                'openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p>' + run + '</w:p></w:body></w:document>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.'
                         'openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType='
                         '"application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" '
                         'ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType='
                         '"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        package.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.'
                         'openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.'
                         'openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target='
                         '"word/document.xml"/></Relationships>')
        package.writestr("word/document.xml", document)


def text_pdf(path: Path) -> None:
    """A one-page PDF whose table is real text (Helvetica), written by hand: no library."""
    lines = ["BT /F1 14 Tf 72 720 Td (Riepilogo trimestrale) Tj ET"]
    for index, row in enumerate(TABLE):
        y = 680 - 24 * index
        lines += [f"BT /F1 12 Tf {x} {y} Td ({cell}) Tj ET" for x, cell in zip((72, 220, 340), row)]
    stream = "\n".join(lines).encode("latin-1")
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R"
               b" >> >> >>", b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, start)
    path.write_bytes(bytes(out))


def scanned_pdf(path: Path) -> str:
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return "Pillow is not installed in this Python"
    image = Image.new("L", (850, 500), 255)
    draw = ImageDraw.Draw(image)
    draw.text((60, 40), "Riepilogo trimestrale", fill=0)
    for index, row in enumerate(TABLE):
        for x, cell in zip((60, 300, 520), row):
            draw.text((x, 110 + 60 * index), cell, fill=0)
        draw.line((50, 100 + 60 * index, 760, 100 + 60 * index), fill=0)
    image.rotate(0.7, fillcolor=255).save(path, "PDF", resolution=100.0)
    return ""


def make_all(folder: Path, python: str = sys.executable, run=subprocess.run) -> dict[str, str]:
    """{file: '' made or already there | why not}."""
    folder.mkdir(parents=True, exist_ok=True)
    found: dict[str, str] = {}

    def once(name: str, maker) -> None:
        path = folder / name
        if path.is_file():
            found[name] = ""
            return
        try:
            found[name] = maker(path) or ""
        except Exception as exc:                                # noqa: BLE001 - one sample's failure is its why
            found[name] = f"{type(exc).__name__}: {exc}"

    once("meeting_note.txt", lambda p: p.write_text(MEETING, encoding="utf-8") and "")
    once("contract_tracked.docx", lambda p: docx(p, True))
    once("contract_clean.docx", lambda p: docx(p, False))
    once("text_table.pdf", text_pdf)
    once("scanned_table.pdf", scanned_pdf)
    once("scenes.mp4", lambda p: ffmpeg(*_color("blue", 8), *_color("red", 3), *_color("green", 19), "-filter_complex",
                                        "[0][1][2]concat=n=3:v=1:a=0", "-pix_fmt", "yuv420p", str(p), run=run))
    once("one_scene.mp4", lambda p: ffmpeg(*_color("green", 20), "-pix_fmt", "yuv420p", str(p), run=run))
    # the camera screen's frame: a red square whose centre is screen_triggers.BOX_CENTRE (0.75, 0.29 of 640 x 480)
    once("boxes_frame.jpg", lambda p: ffmpeg("-f", "lavfi", "-i", "color=c=gray:s=640x480:d=1", "-vf",
                                             "drawbox=x=400:y=80:w=160:h=120:color=red:t=fill", "-frames:v", "1",
                                             str(p), run=run))
    # the photo-to-3D screen (model3d.photo_to_3d): a drawn object, two faces of a red box, on a plain white ground
    once("object_photo.png", lambda p: ffmpeg("-f", "lavfi", "-i", "color=c=white:s=512x512:d=1", "-vf",
                                              "drawbox=x=150:y=170:w=140:h=200:color=0xB03020:t=fill,"
                                              "drawbox=x=290:y=170:w=80:h=200:color=0x701810:t=fill",
                                              "-frames:v", "1", str(p), run=run))
    once("tone_video.mp4", lambda p: ffmpeg(*_color("gray", 10), "-f", "lavfi", "-i", f"aevalsrc={MELODY}:d=10",
                                            "-shortest", "-pix_fmt", "yuv420p", str(p), run=run))
    stt = folder / "stt"
    if not any(stt.glob("*.wav")):
        done = run([python, str(ROOT / "scripts" / "bench" / "stt_compare.py"), "--make-set", str(stt)],
                   capture_output=True, text=True, timeout=900, cwd=str(ROOT))
        found["stt"] = "" if done.returncode == 0 and any(stt.glob("*.wav")) else \
            f"stt_compare.py --make-set exited {done.returncode}: {(done.stdout or '')[-200:]}"
    else:
        found["stt"] = ""
    speech = sorted(stt.glob("*.wav"))[:1]
    if not speech:
        for name in ("speech_video.mp4", "tone_speech.wav"):
            found[name] = "no synthetic speech clip (see stt)"
        return found
    once("speech_video.mp4", lambda p: ffmpeg(*_color("gray", 20), "-i", str(speech[0]), "-filter_complex",
                                              "[1:a]adelay=12000|12000,apad[a]", "-map", "0:v", "-map", "[a]",
                                              "-shortest", "-pix_fmt", "yuv420p", str(p), run=run))
    once("tone_speech.wav", lambda p: ffmpeg("-f", "lavfi", "-i", f"aevalsrc={MELODY}:d=5:s=16000", "-i",
                                             str(speech[0]), "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1",
                                             "-ar", "16000", "-ac", "1", str(p), run=run))
    # the record screen: two different synthetic voices of the speech set, one after the other (16 kHz mono)
    voices = sorted(stt.glob("*.wav"))
    if len(voices) < 2:
        found["two_voices.wav"] = "fewer than two synthetic speech clips (see stt)"
        return found
    once("two_voices.wav", lambda p: ffmpeg("-i", str(voices[0]), "-i", str(voices[-1]), "-filter_complex",
                                            "[0:a][1:a]concat=n=2:v=0:a=1", "-ar", "16000", "-ac", "1", str(p),
                                            run=run))
    return found
