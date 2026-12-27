# Multimodal: a driver that sees, speech, documents (7 Dec 2026)

From the owner's list (7 Dec):
- the driver sees images directly, as an option (deepseek-flash takes vision); measure tokens on
  the sight bench before suggesting a default;
- image input from files, the phone and the clipboard;
- image generation, TTS and ASR (DeepSeek APIs);
- PDF and OCR through the DeepSeek file-parsing API;
- audio input (voice).

DeepSeek's API, as its docs read on 7 Dec (api-docs.deepseek.com):
- **vision** on `deepseek-flash` (not v4-pro): `image_url` parts, at most 1,024 tokens an image,
  billed as input;
- **TTS**: `POST /v1/tools/tts`, `{text, voice_id: stella|tide, format: wav|pcm}`, ≤ 10,000
  characters;
- **ASR**: `POST /v1/tools/asr`, multipart `file`, WAV or Ogg Opus, ≤ 8 MiB and 120 s;
- **OCR**: `POST /v1/tools/ocr`, multipart `file` and `purpose` (`text_recognition` or
  `rich_layout_recognition`), PDF, Office and images, ≤ 100 MiB and 1,000 pages, returning `pages[].text`;
- **no image generation endpoint**.

## 1. The driver sees: measured

Built before (computer-use-next.md 2): a driver whose profile says `vision = true` gets the
latest screenshot of each surface as an image part (`[limits] driver_images`). DeepSeek Flash
had no such profile. To turn it on:

```toml
[profiles."deepseek-flash"]
vision = true
```

The sight bench (`--set screen`, 5 tasks, one repeat each, 7 Dec):

| | vision off | vision on |
|---|---|---|
| passed | 5/5 | 5/5 |
| median steps | 7 | 6 |
| median tokens | 98,508 | 89,535 |
| cache hits | 98% | 95% |
| cost of the set | $0.0165 | $0.0134 |
| screen-drag | 24 steps, $0.0101 | 12 steps, $0.0070 |

With vision on, the set cost 19% less and took fewer steps. The cache hit rate fell by 3
points, because each picture is new input. This is one repeat only, so it is not yet enough
to change the default. The default stays off, and the owner decides (asked 7 Dec).

## 2. Images in, from files, the phone and the clipboard

When the driver sees (1), an image file the person attaches is sent to it as an image part with
the request. That covers a file in the app, a photo from the phone, or a clipboard paste the app
saves as a file. A driver that does not see gets the path, as now.

## 3. Speech and documents: tools

These tools use the DeepSeek key of the provider whose URL is api.deepseek.com:
- `speak(text, voice?)`: writes a WAV into the working folder and returns its path;
- `transcribe(path)`: returns the text of a WAV or Ogg Opus file;
- `read_document(path, layout?)`: returns OCR text per page for a PDF, Office or image file.

They are in toolset `media`. Effect: `read` for transcribe and read_document (they send the file
to DeepSeek, so the gate's outside-send rules apply), `act` for speak (it writes a file). Prices
go into the run's cost:
- OCR: $0.225 per 1,000 pages;
- TTS: $0.45 per 10,000 characters;
- ASR: $0.116 per hour.
Each number is a `[limits]` entry.

## 4. Voice input

- In the terminal, `/voice` records from the default microphone until Enter, saves a WAV, and
  sends its transcription as the message. This needs the optional `sounddevice` package; without
  it, `/voice` says how to install it.
- In the app, the composer's microphone records through the browser and posts the audio, and
  the server transcribes it.

## 5. Image generation

DeepSeek has no endpoint for it (7 Dec). Closed: the owner will not generate images or video on cuse (issue 65).

## Done when

- Tests: the media tools against a fake HTTP server (request shape, limits, cost), attached
  images reaching a seeing driver, `/voice` without `sounddevice`.
- Live: one TTS, one ASR of that WAV, and one OCR of a PDF, with the real key.

## As built (7 Dec)

- Images in (2): `driver_images.with_attached`, commit 1f4b85d.
- Tools (3): `cuse/tools/media.py`, toolset `media`. It finds the provider whose URL host is
  api.deepseek.com and takes its key the way `llm.Model` does, so nothing here reads the
  environment. Limits: `media.tts_chars`, `asr_bytes`, `ocr_bytes`, `ocr_chars`,
  `timeout_seconds`, and the three prices. Each result holds its price in `data["cost"]`. The
  loop adds that price to the run's cost (`llm.count_spend`, listed as `tool:<name>` per model).
- The toolset is **not on by default**: adding it to the default toolsets is the owner's call.
  Turn it on with `toolsets = [..., "media"]`.
- Gate: `transcribe` and `read_document` are reads with file facts. The path rules of a file read
  apply: credential stores and personal folders. The file goes to the same provider as the model's
  own messages, so it is not treated as an outside send. Whether it should ask when the driver is
  a different, local model is left to the owner.
- Live run (7 Dec, real key):
  - TTS of 44 characters: a 146 KB WAV, $0.00198;
  - ASR of that WAV: the exact sentence, 3.0 s, $0.0001;
  - OCR of a 1-page PDF: the exact line, $0.000225.
  The reply shapes were checked: TTS sends raw WAV, ASR sends `{text, duration_ms}`, OCR sends
  `pages[].text`.
- Voice in the terminal (4): `cuse/voice.py` and `/voice [file]`.
  - It records up to `[limits] voice.seconds` (60), and Ctrl+C ends it sooner. The design said
    "until Enter", but the prompt owns the keyboard while a command runs, so a time limit plus
    Ctrl+C replaced it.
  - The WAV goes to <home>/voice/, never the working folder. `/voice <file>` transcribes a WAV or
    Ogg file that already exists.
  - Without `sounddevice`, `/voice` names the pip command.
  - Live: transcription through `voice.to_text` gave the exact sentence. Microphone capture itself
    is untested: `sounddevice` is not installed on this PC, and the PC's microphone was not used
    without the owner.
- The app's microphone (4): a mic button beside the paperclip in both composers.
  - One click records. The button turns violet and shows a stop mark and the seconds. A second
    click, or `voice.seconds`, stops it.
  - The page records 16 kHz mono PCM and makes the WAV itself, because DeepSeek ASR takes no webm.
    It sends the WAV to `POST /api/voice` in parts of 600 KB base64, under the 1 MB body cap
    (`server.body_cap`), and `GET /api/voice` gives the limit.
  - The words go into the composer at the caret for the person to read and send. The terminal
    sends at once, because it has no box to edit in.
  - A refused microphone gives a plain error naming Windows' privacy settings.
  - Checked: route tests, and screenshots of the idle and recording looks in both themes and
    both frame styles. A real recording in WebView2 is untested: that needs the owner's
    microphone.
- Owner's answers (7 Dec), as built:
  - The `media` toolset stays off by default, and a run turns it on when its request has an
    `Attached:` line naming audio, a document or an image (`loop._media_attached`).
  - With a local model driving, `transcribe` and `read_document` go ahead, and `speak` asks first.
    It declares the gate kind `media_write` (ask in every mode, not a policy rule). Keys are left
    as the key lock has them.

## 6. The terminal is multimodal too (owner, 7 Dec)

"The fork working on multimodal must ensure that even the CLI must be multimodal." The terminal
gives the request the same `Attached: a, b` line the app does, so the rest is shared: a seeing
driver gets the pictures (2), and audio or a document turns on the media tools (3).
- `/attach <path> ...` (bare: the list; `clear`) and `@path` in a message, in the conversation
  and in `cuse "goal"`. A file inside the working folder is named as it is. A file outside it is
  copied into `attachments/`, as the app saves an upload, and nothing is ever overwritten.
- `/paste`: the clipboard's picture is saved as `attachments/pasted-<time>.png`; files copied in
  Explorer are attached.
- `/voice` (4) for speech.
- The status line counts the files waiting for the next message.
- Tests: `test_tui_attach.py` (5). Live, vision on: `cuse "… @circle.png …"` gave "Green"
  from the picture in the request, with no tool call.

## 1b. The vision default, two repeats (7 Dec, later)

The owner agreed to vision on Flash if repeated runs hold up. On the sight bench (`--set
screen`) with two repeats each, the canvas task was skipped in both sets because it needs a
visible browser:

| | vision off | vision on |
|---|---|---|
| passed | 10/10 | 10/10 |
| median steps | 7.5 | 7.5 |
| median tokens | 107,672 | 111,960 |
| cache hits | 97% | 96% |
| cost of the set | $0.0281 | $0.0421 |

The single repeat had found vision 19% cheaper. Over two repeats it cost 50% more, with no
gain in passes or steps. So the result does not hold, and the default stays off
(`vision = true` per profile remains an option). Reported to the owner.

**Decided** (owner, 8 Dec 2026): vision is off unless the person turns it on. The question is closed.

Live (7 Dec, isolated home, deepseek-flash): `cuse "What is said in the recording I attached,
@memo.wav? ..."` ran with the request line `Attached: memo.wav`. The run's toolsets gained
`media`, it called `transcribe`, and it answered with the exact sentence. The run's cost listed
`tool:transcribe` at $0.00009.
