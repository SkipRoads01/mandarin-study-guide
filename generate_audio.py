#!/usr/bin/env python3
"""
generate_audio.py — render one MP3 per vocabulary word for the Learn Path.

The site looks a card up by its Chinese characters in audio/vocab/manifest.json.
This script parses every *_VOCAB array out of index.html, renders any word that
has no clip yet, and rewrites the manifest.

--------------------------------------------------------------------------
WHICH VOICE, AND WHY IT MATTERS MORE THAN IT LOOKS
--------------------------------------------------------------------------
Mandarin is tonal, and a wrong reading teaches a different word. Two rules
came out of getting this wrong twice:

  1. The voice must be a NATIVE zh-CN voice. A "multilingual" model with an
     English voice renders single Chinese words with an English accent —
     there is no context in a one-character word for the model to lean on.
     Every clip on this site was once rendered by ElevenLabs' "Lily", a
     British voice, and every one of them was wrong.

  2. ElevenLabs' free plan cannot do this at all. Its Mandarin voices live in
     the shared Voice Library, which the API refuses to free accounts:
     HTTP 402, "Free users cannot use library voices". The stock voices
     available to a free key are all English speakers. A paid plan lifts this.

So the default here is Microsoft's zh-CN neural voices through `edge-tts`:
native mainland speakers, no API key, no account, no quota. Words alternate
between a female and a male voice by a hash of the word, so the split is
stable — a card sounds the same every time you meet it.

--------------------------------------------------------------------------
USAGE
--------------------------------------------------------------------------
  ./.venv/bin/python generate_audio.py            # render what is missing
  ./.venv/bin/python generate_audio.py --force    # re-render everything
  ./.venv/bin/python generate_audio.py --dry-run  # list, write nothing
  ./.venv/bin/python generate_audio.py --prune    # also delete orphan clips

Set up the venv once:
  python3 -m venv .venv && ./.venv/bin/pip install edge-tts

Spot-check a few clips by ear afterwards. Nothing in this script can tell you
whether a tone came out right.
"""

import argparse
import asyncio
import glob
import hashlib
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
INDEX = os.path.join(ROOT, "index.html")
OUT_DIR = os.path.join(ROOT, "audio", "vocab")
MANIFEST = os.path.join(OUT_DIR, "manifest.json")

# Native mainland-Chinese neural voices. Both are Microsoft's; neither needs a key.
VOICE_F = "zh-CN-XiaoxiaoNeural"
VOICE_M = "zh-CN-YunyangNeural"

CONCURRENCY = 6
MIN_BYTES = 500          # anything smaller is a failed render, not a short word


def extract_vocab(html):
    """Return {char: pinyin} from every *_VOCAB array, first spelling wins."""
    words = {}
    for block in re.finditer(r"_VOCAB\s*=\s*\[(.*?)\n\];", html, re.S):
        for m in re.finditer(r'\[\s*"([^"]*)"\s*,\s*"([^"]*)"\s*,\s*"[^"]*"\s*\]', block.group(1)):
            pinyin, char = m.group(1), m.group(2)
            if char:
                words.setdefault(char, pinyin)
    return words


def digest(char):
    return hashlib.md5(char.encode("utf-8")).hexdigest()


def voice_for(char):
    # Stable per word: the same card never changes voice between runs.
    return VOICE_F if int(digest(char)[-1], 16) % 2 == 0 else VOICE_M


def clip_path(char):
    return f"audio/vocab/{digest(char)[:12]}.mp3"


async def render(items, force):
    """Render each (char, pinyin); return {char: relpath} and a list of failures."""
    import edge_tts

    done, failed = {}, []
    sem = asyncio.Semaphore(CONCURRENCY)

    async def one(char, pinyin):
        rel = clip_path(char)
        absolute = os.path.join(ROOT, rel)
        if os.path.exists(absolute) and not force:
            done[char] = rel
            return
        async with sem:
            for attempt in range(3):
                try:
                    tmp = absolute + ".part"
                    await edge_tts.Communicate(char, voice_for(char)).save(tmp)
                    size = os.path.getsize(tmp)
                    if size < MIN_BYTES:
                        raise RuntimeError(f"render came back {size} bytes")
                    # Only ever swap in a file that rendered whole, so an
                    # interrupted run leaves the previous clip playing.
                    os.replace(tmp, absolute)
                    done[char] = rel
                    return
                except Exception as e:
                    if attempt == 2:
                        failed.append((char, pinyin, repr(e)[:100]))
                    else:
                        await asyncio.sleep(1.2 * (attempt + 1))

    await asyncio.gather(*(one(c, p) for c, p in items))
    return done, failed


def main():
    ap = argparse.ArgumentParser(description="Render vocabulary audio for the Learn Path.")
    ap.add_argument("--dry-run", action="store_true", help="list what would render, write nothing")
    ap.add_argument("--force", action="store_true", help="re-render clips that already exist")
    ap.add_argument("--prune", action="store_true", help="delete clips no word points at")
    args = ap.parse_args()

    with open(INDEX, encoding="utf-8") as f:
        words = extract_vocab(f.read())
    items = sorted(words.items())
    missing = [(c, p) for c, p in items if not os.path.exists(os.path.join(ROOT, clip_path(c)))]

    print(f"{len(items)} vocabulary words in index.html.")
    print(f"{len(items) - len(missing)} already have a clip; "
          f"{len(missing) if not args.force else len(items)} to render.")

    if args.dry_run:
        for c, p in missing:
            print(f"   {c}  ({p})  -> {voice_for(c)}")
        print("Dry run: nothing written.")      # a dry run must not be able to break playback
        return

    try:
        import edge_tts                          # noqa: F401
    except ImportError:
        sys.exit("ERROR: edge-tts is not installed.\n"
                 "  python3 -m venv .venv && ./.venv/bin/pip install edge-tts\n"
                 "  then run this script with ./.venv/bin/python")

    os.makedirs(OUT_DIR, exist_ok=True)
    t0 = time.time()
    done, failed = asyncio.run(render(items, args.force))
    print(f"Rendered {len(done)} clip(s) in {time.time() - t0:.0f}s; {len(failed)} failed.")
    for c, p, err in failed[:20]:
        print(f"   FAILED  {c} ({p}): {err}")

    if failed:
        # The manifest is the site's whole idea of what has audio. Half-writing
        # it after a partial run is how a word ends up pointing at nothing.
        sys.exit(f"\n{len(failed)} word(s) failed — manifest left untouched. Re-run to retry.")

    real = {c: p for c, p in done.items() if os.path.exists(os.path.join(ROOT, p))}
    with open(MANIFEST, "w", encoding="utf-8") as f:
        json.dump(real, f, ensure_ascii=False, indent=0, sort_keys=True)

    female = sum(1 for c in real if voice_for(c) == VOICE_F)
    print(f"\nWrote {MANIFEST} with {len(real)} entries "
          f"({female} {VOICE_F}, {len(real) - female} {VOICE_M}).")

    if args.prune:
        keep = {os.path.basename(p) for p in real.values()} | {"manifest.json"}
        stale = [p for p in glob.glob(os.path.join(OUT_DIR, "*"))
                 if os.path.basename(p) not in keep]
        for p in stale:
            os.remove(p)
        print(f"Pruned {len(stale)} clip(s) no word points at.")

    print("Reload the site — the cards now use these recordings.")


if __name__ == "__main__":
    main()
