#!/usr/bin/env python3
"""
generate_sentence_audio.py — render one clip per sentence for a lesson whose
package arrived without recordings.

Most lessons ship with your teacher's voice on every line. A few do not: the
2026-11-12 export, for instance, carries audio:"" on all 31 of its sentences,
so there is nothing to import and the page falls back to whatever speech
synthesis the browser happens to have. That fallback is silent on phones with
no Mandarin voice installed, and it changes voice between devices.

This renders the sentences once, locally, with macOS's own Chinese voice, so
the lesson has audio everywhere and the same audio every time.

WHAT THIS IS NOT
----------------
It is not your teacher. A synthesised clip gets the tones right often enough
to be useful for recognition, and wrong often enough that it is no model for
your own pronunciation. Clips land in audio/<lesson-id>-synth/ and the page
labels them as synthesised wherever they play; nothing here is ever presented
as a recording. If a real export turns up later, import it and delete the
-synth folder.

Nothing leaves the machine: `say` and `afconvert` both ship with macOS. The
companion script generate_audio.py posts to ElevenLabs for per-word clips and
sounds better; it needs an API key and sends your lesson text to their servers.

USAGE
-----
  python3 generate_sentence_audio.py --date 2026-11-12 --dry-run
  python3 generate_sentence_audio.py --date 2026-11-12            # render only
  python3 generate_sentence_audio.py --date 2026-11-12 --wire     # and patch index.html

  --voice NAME   any installed zh voice; `say -v '?' | grep zh_` lists them.
                 Default Tingting (zh_CN).
  --force        re-render clips that already exist
"""

import argparse
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
INDEX = os.path.join(ROOT, "index.html")
DEFAULT_VOICE = "Tingting"

# Matches one sentence object's word list and its audio field. The word tuples
# are [pinyin, hanzi, meaning]; joining the hanzi gives the line to speak.
SENT_RE = re.compile(r'\{\s*id:\s*\d+,.*?words:\[(?P<words>.*?)\],\s*translation:', re.S)
WORD_RE = re.compile(r'\["(?:[^"\\]|\\.)*","((?:[^"\\]|\\.)*)","(?:[^"\\]|\\.)*"\]')


def find_lesson(html, date):
    """Return (lesson_const, lesson_id, sentences_const) for a lesson by date."""
    m = re.search(r"const (\w+) = \{(?:[^{}]|\{[^{}]*\})*?date: ?'" + re.escape(date) + r"'", html)
    if not m:
        sys.exit(f"No lesson in index.html with date '{date}'.")
    const = m.group(1)
    block = re.search(r"const " + const + r" = \{(.*?)\n\};", html, re.S).group(1)
    lid = re.search(r"id: ?'([^']+)'", block).group(1)
    sents = re.search(r"sentenceCount: (\w+)\.length", block)
    if not sents:
        sys.exit(f"{const} does not name a sentences array in sentenceCount.")
    return const, lid, sents.group(1)


def sentences_of(html, sentences_const):
    block = re.search(r"const " + sentences_const + r" = \[(.*?)\n\];", html, re.S)
    if not block:
        sys.exit(f"Could not find const {sentences_const}.")
    out = []
    for m in SENT_RE.finditer(block.group(1)):
        out.append("".join(WORD_RE.findall(m.group("words"))))
    return out


def render(text, path, voice):
    """say -> aiff -> 16-bit mono 22.05k wav, matching the imported lessons."""
    aiff = path + ".aiff"
    subprocess.run(["say", "-v", voice, "-o", aiff, text], check=True)
    subprocess.run(["afconvert", aiff, path, "-d", "LEI16@22050", "-c", "1", "-f", "WAVE"],
                   check=True, capture_output=True)
    os.remove(aiff)


def wire(html, sentences_const, rel_paths, lesson_const):
    """Point each sentence at its clip, flag the lesson, bump its rev."""
    start = html.index(f"const {sentences_const} = [")
    end = html.index("\n];", start)
    block = html[start:end]

    i = [0]
    def sub(m):
        if i[0] >= len(rel_paths):
            return m.group(0)
        out = f'audio:"{rel_paths[i[0]]}"'
        i[0] += 1
        return out
    block = re.sub(r'audio:"[^"]*"', sub, block)
    if i[0] != len(rel_paths):
        sys.exit(f"Patched {i[0]} audio fields but rendered {len(rel_paths)} clips — aborting.")
    html = html[:start] + block + html[end:]

    # Mark the lesson, so the page can say whose voice this is, and bump rev so
    # seedLessons re-applies it over a copy already in localStorage.
    lstart = html.index(f"const {lesson_const} = {{")
    lend = html.index("\n};", lstart)
    lblock = html[lstart:lend]
    if "audioSynth" not in lblock:
        lblock = lblock.replace("\n  rev:", "\n  audioSynth: true,\n  rev:")
    lblock = re.sub(r"rev: ?(\d+)", lambda m: f"rev: {int(m.group(1)) + 1}", lblock)
    return html[:lstart] + lblock + html[lend:]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--date", required=True, help="lesson date, e.g. 2026-11-12")
    ap.add_argument("--voice", default=DEFAULT_VOICE)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--wire", action="store_true", help="patch index.html after rendering")
    args = ap.parse_args()

    with open(INDEX, encoding="utf-8") as f:
        html = f.read()

    lesson_const, lesson_id, sentences_const = find_lesson(html, args.date)
    lines = sentences_of(html, sentences_const)
    print(f"{lesson_const} ({lesson_id}) — {len(lines)} sentences in {sentences_const}")

    out_dir = os.path.join(ROOT, "audio", f"{lesson_id}-synth")
    rel_paths = [f"audio/{lesson_id}-synth/{i}.wav" for i in range(len(lines))]

    if args.dry_run:
        for i, t in enumerate(lines):
            print(f"  [{i}] {t}  ->  {rel_paths[i]}")
        return

    os.makedirs(out_dir, exist_ok=True)
    for i, text in enumerate(lines):
        dest = os.path.join(ROOT, rel_paths[i])
        if os.path.exists(dest) and not args.force:
            print(f"  [{i+1}/{len(lines)}] exists, skipping  {rel_paths[i]}")
            continue
        render(text, dest, args.voice)
        print(f"  [{i+1}/{len(lines)}] {text}  ->  {rel_paths[i]}")

    if args.wire:
        html = wire(html, sentences_const, rel_paths, lesson_const)
        with open(INDEX, "w", encoding="utf-8") as f:
            f.write(html)
        print(f"\nWired {len(rel_paths)} clips into {sentences_const}, "
              f"flagged {lesson_const} as synthesised and bumped its rev.")
    else:
        print("\nRendered only. Re-run with --wire to point the lesson at these clips.")


if __name__ == "__main__":
    main()
