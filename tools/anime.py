#!/usr/bin/env python3
"""にゃーさんの回を「アニメ版」（横 16:9・全画面のカット・切り替え）で書き出す。

  python tools/anime.py render episodes/EP004_save.json

ショート（manga.py の縦の漫画）と同じ台本・同じ動画（assets/clips/<回>/pXX-Y.mp4）を使う。
コマの枠・ページめくりは使わず、1コマ＝1カットとして全画面で並べ、カットは切り替え（つなぎの効果なし）。
心の声は画面下の（ ）字幕、声に出すセリフは「 」字幕、状況キャプションは左上。外部APIは呼ばない。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
import manga as mg  # noqa: E402
import nyasan as ny  # noqa: E402

AW, AH, FPS = 1280, 720, ny.FPS
SPEED = 1.0          # 動画は等速で流す（ショートの 1.5 倍速は縦の短さに合わせた値）
MAX_CUT = 4.0        # 1カットの長さの上限（秒）


def cut_list(episode: dict) -> list[tuple[str, dict, dict]]:
    """manga.py と同じ番号（pXX-Y）でコマを並べる。"""
    items = [(s, p) for s in episode["scenes"] for p in s["panels"]]
    cuts = []
    for i, chunk in enumerate(mg.paginate(items)):
        for j, (scene, p) in enumerate(chunk):
            p, _ = mg.resolve(p)
            cuts.append((f"p{i + 1:02d}-{j + 1}", scene, p))
    return cuts


def still(p: dict, episode: dict, assets: dict) -> Image.Image:
    """動画のないカットの絵。画面は描き、白背景の絵は事務所の背景に立たせる。"""
    if p["asset"] == "@screen":
        return mg.draw_screen((AW, AH), p).convert("RGB")
    img = Image.open(ny.IMG_DIR / f"{p['asset']}.png").convert("RGB")
    if assets.get(p["asset"], {}).get("bg") != "white":
        return img.resize((AW, AH), Image.LANCZOS) if img.size[0] * 9 == img.size[1] * 16 else fill(img)
    bg = fill(Image.open(ny.IMG_DIR / f"{episode.get('background', 'BG_OFFICE_WIDE')}.png").convert("RGB"))
    ch = mg.source(p["asset"], assets)
    ch = ch.crop(ch.getbbox())
    s = AH * 0.92 / ch.height
    ch = ch.resize((int(ch.width * s), int(ch.height * s)), Image.LANCZOS)
    bg.paste(ch, ((AW - ch.width) // 2, AH - ch.height), ch)
    return bg


def fill(img: Image.Image) -> Image.Image:
    s = max(AW / img.width, AH / img.height)
    r = img.resize((int(img.width * s + 0.5), int(img.height * s + 0.5)), Image.LANCZOS)
    x, y = (r.width - AW) // 2, (r.height - AH) // 2
    return r.crop((x, y, x + AW, y + AH))


def frames_for(key: str, p: dict, episode: dict, assets: dict) -> list[Image.Image]:
    seconds = float(p.get("seconds", 1.6))
    clip = ny.CLIP_DIR / episode["id"] / f"{key}.mp4"
    flow = p.get("flow") or {}
    if clip.exists() and flow.get("approved"):
        # 仕上げ済みの動画（3.5秒で元の顔に戻る）は最後まで流す。ショート用の range の終わりは使わない
        a = (flow.get("range") or (0.0,))[0]
        b = ny.probe_seconds(clip)
        frames = mg._seg(clip, (AW, AH), a, b, SPEED)
        # 動きを途中で切らない長さにする（ただし上限まで）。足りない分は最後の絵で止める
        need = round(min(MAX_CUT, max(seconds, len(frames) / FPS)) * FPS)
        frames = frames[:need]
        return frames + [frames[-1]] * (need - len(frames))
    return [still(p, episode, assets)] * round(seconds * FPS)


def overlay_for(scene: dict, p: dict, characters: dict) -> Image.Image:
    ov = Image.new("RGBA", (AW, AH), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    if p.get("caption"):
        f = ny.font(26)
        w = f.getlength(p["caption"]) + 28
        d.rectangle((20, 20, 20 + w, 64), fill=(20, 20, 20, 220))
        d.text((34, 42), p["caption"], font=f, fill=(255, 255, 255), anchor="lm")
    text = p.get("text")
    if text and p["asset"] != "@screen" or (text and p.get("monologue")):
        mono = p.get("monologue", scene.get("type") == "monologue")
        who = characters["characters"][p.get("speaker", scene["speaker"])]
        color = ny.hex_rgb(who["telopColor"])
        f = ny.font(32)
        body = text.replace("\n", "")
        s = f"（{body}）" if mono else f"「{body}」"
        lines = ny.wrap(s, f, AW - 240)[:2]
        lh, bw = 44, max(f.getlength(x) for x in lines) + 48
        by1 = AH - 26
        by0 = by1 - lh * len(lines) - 22
        d.rounded_rectangle((AW / 2 - bw / 2, by0, AW / 2 + bw / 2, by1), radius=14,
                            fill=(255, 255, 255, 225) if mono else (20, 20, 20, 210), outline=color + (255,), width=3)
        for i, x in enumerate(lines):
            d.text((AW / 2, by0 + 11 + lh * i + lh / 2), x, font=f,
                   fill=(30, 30, 40) if mono else (255, 255, 255), anchor="mm")
    if p.get("sfx"):
        s = p["sfx"]
        s = dict(s) if isinstance(s, dict) else {"text": s}
        s["size"] = int(s.get("size", 96) * 0.7)
        if "at" in s and "pos" not in s:
            s["pos"] = s["at"]
        mg.sfx(ov, (0, 0, AW, AH), dict(p, sfx=s))
    return ov


def render(path: Path) -> Path:
    episode = ny.load_json(path)
    characters = ny.load_json(ny.CHARACTERS)
    assets = {a["id"]: a for a in ny.load_json(ny.LIBRARY)["assets"]}
    out_dir = ny.OUT_DIR / episode["id"]
    out_dir.mkdir(parents=True, exist_ok=True)
    video = out_dir / f"{episode['id']}_anime.mp4"
    proc = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{AW}x{AH}", "-r", str(FPS), "-i", "-",
         "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v", "-map", "1:a", "-shortest",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "18", "-c:a", "aac", "-b:a", "128k", str(video)],
        stdin=subprocess.PIPE)
    t = 0.0
    for key, scene, p in cut_list(episode):
        ov = overlay_for(scene, p, characters)
        frames = frames_for(key, p, episode, assets)
        for fr in frames:
            proc.stdin.write(Image.alpha_composite(fr.convert("RGBA"), ov).convert("RGB").tobytes())
        print(f"  {key}  {t:5.1f}秒〜  {len(frames) / FPS:.1f}秒  {p['asset']}")
        t += len(frames) / FPS
    proc.stdin.close()
    proc.wait()
    print(f"完成: {video.relative_to(ny.ROOT)}  {ny.probe_seconds(video):.1f}秒")
    return video


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["render"])
    ap.add_argument("episode", type=Path)
    a = ap.parse_args()
    render(a.episode)


if __name__ == "__main__":
    main()
