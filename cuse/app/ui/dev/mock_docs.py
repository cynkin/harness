"""The mock server's run with one file of each kind, for the document viewer (docs/designs/doc-viewer.md).

The files are real, in a temp folder, and /file is answered by the real cuse.doc_view, so the page
draws what the app would send. Mock-only: GET /dev/doc?name=notes.md&add=text&token=dev adds a line to
the top of a file and sends the event a run would, to see an open file read again.
"""
import base64
import io
import struct
import tempfile
import time
import zipfile
import zlib
from pathlib import Path

from cuse import doc_view

ROOT = Path(tempfile.mkdtemp(prefix="cuse-mock-docs-"))
SID = "20261114-133000-aa1d"
GOAL = "Read the sensor logs, then write the report, the sheet and the driver."
CAP = 200 * 1024
FILES = {}          # shown path, lower case -> real path
SHOWN = {}          # shown path, lower case -> as it is written

NOTES = '''---
title: Sensor report
status: draft
---

# Sensor report

The three sensors ran for **14 days**. One of them, `north`, drifted by *0.4 °C* after the storm.
The driver is in `sensor.c`, and the data sheet is on [the maker's page](https://example.com/bme280).

![Wiring of the three sensors](wiring.png)

## What the numbers say

| Sensor | Readings | Mean °C | Missing |
|--------|---------:|--------:|--------:|
| north  | 20,160   | 7.4     | 12      |
| south  | 20,148   | 9.1     | 24      |
| roof   | 19,002   | 6.8     | 1,170   |

1. The roof sensor lost its power twice.
2. The others missed only single readings.
   - most of them at night
   - none longer than a minute

> A gap under a minute was filled with the reading before it.

## How it was read

```python
def mean(rows):
    """The mean of the good readings."""
    good = [r.value for r in rows if r.ok]
    return sum(good) / len(good) if good else None   # none: the sensor was off
```

- [x] Read the logs
- [x] Leave out the broken readings
- [ ] Ask who changed the roof cable

''' + "\n\n".join(f"### Day {d}\n\nNorth stayed between {4 + d % 3} and {9 + d % 4} °C, and the roof followed about an hour later. "
                  "Nothing in the log says why the two part in the evening; the wind is the likely reason." for d in range(1, 15)) + "\n"

SENSOR_C = '''/* Reads a BME280 over I2C. One reading takes about 8 ms. */
#include <stdint.h>
#include <stdio.h>

#include "i2c.h"

#define BME280_ADDR 0x76
#define REG_TEMP    0xFA

typedef struct {
    uint16_t t1;
    int16_t  t2, t3;
} calib_t;

static calib_t calib;

/* The formula is the maker's own, section 4.2.3 of the data sheet. */
static int32_t compensate(int32_t raw)
{
    int32_t a = ((((raw >> 3) - ((int32_t)calib.t1 << 1))) * calib.t2) >> 11;
    int32_t b = (raw >> 4) - (int32_t)calib.t1;
    b = (((b * b) >> 12) * calib.t3) >> 14;
    return ((a + b) * 5 + 128) >> 8;
}

int sensor_read(float *celsius)
{
    uint8_t buf[3];
    if (i2c_read(BME280_ADDR, REG_TEMP, buf, sizeof buf) != 0) {
        fprintf(stderr, "sensor: no answer at 0x%02x, is the cable in and the address jumper set the way the board expects it?\\n", BME280_ADDR);
        return -1;
    }
    int32_t raw = (buf[0] << 12) | (buf[1] << 4) | (buf[2] >> 4);
    *celsius = compensate(raw) / 100.0f;
    return 0;
}
'''

FILTER_CPP = '''#include <algorithm>
#include <optional>
#include <vector>

namespace sensors {

// The middle of the last N readings: one wild value does not move it.
template <typename T, std::size_t N = 5>
class Median {
public:
    std::optional<T> push(T value) {
        window_.push_back(value);
        if (window_.size() > N) window_.erase(window_.begin());
        if (window_.size() < N) return std::nullopt;
        auto sorted = window_;
        std::nth_element(sorted.begin(), sorted.begin() + N / 2, sorted.end());
        return sorted[N / 2];
    }

private:
    std::vector<T> window_;
};

}  // namespace sensors
'''


def _long_code(lines=20000):
    out = ["# Made by a script: one reading per line.", "READINGS = ["]
    out += [f"    ({i}, {i % 97 / 7:.3f}, 'ok'),{'  # gap before this one' if i % 50 == 0 else ''}" for i in range(lines - 3)]
    return "\n".join(out + ["]"]) + "\n"


def _zip(parts):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in parts.items():
            z.writestr(name, text)
    return b.getvalue()


def png(w=640, h=400):
    """A plot-like picture: two lines over a quiet ground."""
    rows = bytearray()
    for y in range(h):
        rows.append(0)
        for x in range(w):
            a = h * 0.4 + 60 * ((x * 7 // w) % 3 - 1) * (x % (w // 7)) / (w / 7)
            b = h * 0.7 - x * 0.2
            rows += b"\x6d\x3f\xd6" if abs(y - a) < 2 else b"\x1f\x7a\x6c" if abs(y - b) < 2 else b"\xe4\xdc\xd2" if y % 50 == 0 else b"\xfb\xf7\xf2"
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(bytes(rows))) + chunk(b"IEND", b"")


W = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
     'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"')
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
RELS = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
TYPES = '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'


def docx():
    def run(t, m=""):
        return f'<w:r><w:rPr>{m}</w:rPr><w:t xml:space="preserve">{t}</w:t></w:r>'
    def para(runs, ppr=""):
        return f"<w:p><w:pPr>{ppr}</w:pPr>{runs}</w:p>"
    def head(t, n):
        return para(run(t), f'<w:pStyle w:val="Heading{n}"/>')
    def item(t, i=0):
        return para(run(t), f'<w:numPr><w:ilvl w:val="{i}"/><w:numId w:val="1"/></w:numPr>')
    def cell(*ts):
        return "<w:tc>" + "".join(para(run(t)) for t in ts) + "</w:tc>"
    def pic(rid, alt):
        return para(f'<w:r><w:drawing><wp:inline><wp:docPr id="1" name="p" descr="{alt}"/><a:graphic><a:graphicData><a:blip r:embed="{rid}"/></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>')
    table = [(("Part",), ("Cost",), ("Who",)), (("Clamp, steel",), ("£4.20",), ("Site", "or the electrician")), (("Seal, 2 m",), ("£11.00",), ("Site",))]
    body = (head("Letter to the site manager", 1)
            + para(run("The roof sensor lost its power ") + run("twice", "<w:b/>") + run(" in two weeks. Both times the cable at the ")
                   + run("north hatch", "<w:i/>") + run(" was loose. The full numbers are in ")
                   + '<w:hyperlink r:id="rId9">' + run("the report") + "</w:hyperlink>" + run("."))
            + head("What we ask for", 2) + item("A new clamp at the hatch") + item("A look at the seal, from outside")
            + item("before the next rain", 1) + item("A date for the work")
            + head("What it costs", 2)
            + "<w:tbl>" + "".join("<w:tr>" + "".join(cell(*c) for c in r) + "</w:tr>" for r in table) + "</w:tbl>"
            + pic("rId5", "The two gaps in the roof readings") + pic("rId6", "Plan of the roof")
            + para(run("The readings before and after each gap agree to a tenth of a degree, so the sensor itself is sound.")) * 6)
    levels = "".join(f'<w:lvl w:ilvl="{i}"><w:numFmt w:val="decimal"/></w:lvl>' for i in range(3))
    return _zip({
        "[Content_Types].xml": TYPES,
        "_rels/.rels": f'{RELS}<Relationship Id="rId1" Type="{REL}/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>",
        "word/styles.xml": f"<w:styles {W}>" + "".join(
            f'<w:style w:type="paragraph" w:styleId="Heading{n}"><w:name w:val="heading {n}"/><w:pPr><w:outlineLvl w:val="{n - 1}"/></w:pPr></w:style>' for n in (1, 2)) + "</w:styles>",
        "word/numbering.xml": f'<w:numbering {W}><w:abstractNum w:abstractNumId="0">{levels}</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>',
        "word/_rels/document.xml.rels": f'{RELS}<Relationship Id="rId5" Type="{REL}/image" Target="media/gaps.png"/>'
            f'<Relationship Id="rId6" Type="{REL}/image" Target="media/plan.emf"/>'
            f'<Relationship Id="rId9" Type="{REL}/hyperlink" Target="https://example.com/report" TargetMode="External"/></Relationships>',
        "word/media/gaps.png": png(480, 200), "word/media/plan.emf": b"\x01\x00\x00\x00emf",
    })


def _col(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def xlsx():
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    def cell(r, c, v):
        if isinstance(v, (int, float)):
            return f'<c r="{_col(c)}{r}"><v>{v}</v></c>'
        return f'<c r="{_col(c)}{r}" t="inlineStr"><is><t>{v}</t></is></c>'
    def sheet(rows):
        return (f"<worksheet {ns}><sheetData>" + "".join(f'<row r="{r}">' + "".join(cell(r, c, v) for c, v in enumerate(row)) + "</row>" for r, row in enumerate(rows, 1))
                + "</sheetData></worksheet>")
    days = [["Day", "Sensor", "Mean", "Low", "High", "Missing", "Note"] + [f"Hour {h}" for h in range(24)]]
    for d in range(1, 141):
        for name, base in (("north", 7.4), ("south", 9.1), ("roof", 6.8)):
            note = "Lost its power at the north hatch from 02:10 to 05:40" if name == "roof" and d % 9 == 0 else ""
            days.append([d, name, round(base + d % 5 / 10, 2), round(base - 3, 1), round(base + 4, 1), d % 4, note] + [round(base + ((h * d) % 11) / 5, 2) for h in range(24)])
    totals = [["Sensor", "Readings", "Missing"], ["north", 20160, 12], ["south", 20148, 24], ["roof", 19002, 1170]]
    tabs = {"Days": sheet(days), "Totals": sheet(totals), "Notes": sheet([])}
    return _zip({
        "[Content_Types].xml": TYPES,
        "_rels/.rels": f'{RELS}<Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<workbook {ns} xmlns:r="{REL}"><sheets>' + "".join(f'<sheet name="{n}" sheetId="{i}" r:id="rId{i}"/>' for i, n in enumerate(tabs, 1)) + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": RELS + "".join(f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(tabs) + 1)) + "</Relationships>",
        **{f"xl/worksheets/sheet{i}.xml": x for i, x in enumerate(tabs.values(), 1)},
    })


def pdf(pages=6):
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>"]
    kids = []
    for n in range(1, pages + 1):
        text = [f"BT /F2 20 Tf 72 760 Td (Field notes, part {n}) Tj ET"]
        for i in range(26):
            text.append(f"BT /F1 11 Tf 72 {724 - i * 22} Td (Reading {n}.{i + 1}: the roof sensor stood at {5 + (i * n) % 7}.{i % 10} degrees, a little under the north one.) Tj ET")
        stream = "\n".join(text)
        kids.append(f"{len(objs) + 1} 0 R")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {len(objs) + 2} 0 R >>")
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {pages} >>"
    out, at = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        at.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    start = len(out)
    return (out + f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(b"%010d 00000 n \n" % a for a in at)
            + f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF".encode())


def seed(mod, now):
    s = mod.new_session(SID, GOAL, now - 2 * 3600)
    log = "\n".join(f"2026-11-{1 + i // 90:02d} {i % 24:02d}:00  north {6 + i % 5}.{i % 10} ok, and the line goes on a little so that it has to wrap in a narrow panel" for i in range(700))
    csv = "time,sensor,value\n" + "\n".join(f"2026-11-01 {i % 24:02d}:{i % 60:02d},{('north', 'south', 'roof')[i % 3]},{6 + i % 9 / 4:.2f}" for i in range(3000))
    made = {"notes.md": NOTES, "sensor.c": SENSOR_C, "src\\filter.cpp": FILTER_CPP, "src\\notes.md": "# Source notes\n\nThe filter keeps five readings.\n",
            "log.txt": log + "\n", "readings.csv": csv + "\n", "summary.xlsx": xlsx(), "letter.docx": docx(), "field-notes.pdf": pdf(), "plot.png": png(),
            "firmware.bin": bytes(range(256)) * 40, "data\\readings.py": _long_code(), "empty.txt": "", "broken.pdf": b"%PDF-1.4\nnot really", "gone.txt": None}
    mod._assistant(s, "I read the logs first, then write each file.")
    for name, data in reversed(list(made.items())):
        shown, real = f"{mod.WORKDIR}\\{name}", ROOT / name.replace("\\", "/")
        FILES[shown.lower()], SHOWN[shown.lower()] = real, shown
        if data is not None:
            real.parent.mkdir(parents=True, exist_ok=True)
            real.write_bytes(data.encode() if isinstance(data, str) else data)
        body = data[:3000] if isinstance(data, str) else ""
        mod._tool(s, "write_file", {"path": shown, "content": body}, f"Wrote {name}.", changed=True, secs=0.05)
        s["changes"].append({"n": len(s["changes"]) + 1, "at": s["clock"], "tool": "write_file", "paths": [shown], "undone": False, "status": "new"})
    mod.finish(s, "done", "The report is in `notes.md`, the numbers in `summary.xlsx`, the driver in `sensor.c` and the letter in `letter.docx`.\n\n"
                          "The roof sensor lost its power twice; the other two are sound.")


def artifacts():
    out = []
    for low, real in FILES.items():
        there = real.is_file()
        out.append({"path": SHOWN[low], "name": SHOWN[low].split("\\")[-1], "how": "write_file", "exists": there,
                    "size": real.stat().st_size if there else None, "image": real.suffix == ".png"})
    return out


def answer(h, qs):
    """GET /file for this run, as cuse/app/server.py answers it."""
    shown = qs.get("path", [""])[0]
    real = FILES.get(shown.lower())
    if real is None:
        return h._err(403, "Only files of this run open here.")
    if not real.is_file():
        return h._err(404, "No such file.")
    size = real.stat().st_size
    if qs.get("raw") == ["1"]:
        return h._send(200, real.read_bytes(), "application/pdf")
    if real.suffix == ".png":
        return h._send(200, {"path": shown, "size": size, "truncated": False, "image": True, "kind": "image",
                             "content": f"data:image/png;base64,{base64.b64encode(real.read_bytes()).decode()}"})
    cap = None if real.name == "readings.py" else CAP       # the very long one comes whole
    return h._send(200, {"path": shown, "size": size, "truncated": False, **doc_view.view(real, cap, 5 * 1024 * 1024)})


def change(mod, qs):
    s = mod.SESSIONS[SID]
    name = qs.get("name", ["notes.md"])[0]
    shown = SHOWN[f"{mod.WORKDIR}\\{name}".lower()]
    real = FILES[shown.lower()]
    real.write_bytes((qs.get("add", ["A line the run added."])[0] + "\n").encode() + real.read_bytes())
    mod.append(s, {"type": "change", "n": len(s["changes"]) + 1, "tool": "edit_file", "paths": [shown], "at": time.time()})
