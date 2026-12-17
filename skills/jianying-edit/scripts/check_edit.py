#!/usr/bin/env python3
"""Read-only structural checks for a local video or a plaintext Jianying timeline."""

import argparse
from collections import Counter
from fractions import Fraction
import json
from pathlib import Path
import re
import subprocess
import sys


def positive(value):
    try:
        rate = Fraction(str(value))
        if rate > 0:
            return rate
    except (ValueError, ZeroDivisionError):
        pass
    return None


def parse_rate(text):
    rate = positive(text)
    if not rate:
        raise argparse.ArgumentTypeError("帧率必须是正数或正分数")
    return rate


def local_path(path):
    if str(path).startswith(("\\\\", "//")) or not path.is_file():
        raise ValueError("请指定存在的本地文件")
    return path.resolve(strict=True)


def inspect_draft(path, problems):
    if str(path).startswith(("\\\\", "//")):
        raise ValueError("请指定本地草稿")
    if path.is_dir():
        path = path / "draft_content.json"
    try:
        obj = json.loads(local_path(path).read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, UnicodeError):
        raise ValueError("草稿不是可读的明文 JSON，请在剪映客户端核验") from None
    if not isinstance(obj, dict) or not isinstance(obj.get("tracks"), list):
        raise ValueError("没有找到支持的时间线结构")
    duration = obj.get("duration")
    if type(duration) is not int or duration <= 0:
        raise ValueError("缺少有效的草稿时长")
    types = Counter()
    clips = Counter()
    keyed = 0
    outside = 0
    for track in obj["tracks"]:
        if not isinstance(track, dict) or not isinstance(track.get("segments"), list):
            raise ValueError("无法识别轨道结构")
        kind = track.get("type")
        if not isinstance(kind, str):
            raise ValueError("缺少轨道类型")
        types[kind] += 1
        for seg in track["segments"]:
            if not isinstance(seg, dict) or not isinstance(seg.get("target_timerange"), dict):
                raise ValueError("无法识别片段时间范围")
            span = seg["target_timerange"]
            start, length = span.get("start"), span.get("duration")
            if type(start) is not int or type(length) is not int:
                raise ValueError("片段时间单位不明确")
            # Allow one microsecond for independent rounding of start and length.
            if start < 0 or length <= 0 or start + length > duration + 1:
                outside += 1
            clips[kind] += 1
            if seg.get("common_keyframes"):
                keyed += 1
    if not clips:
        problems.append("草稿没有时间线片段")
    if outside:
        problems.append(f"有 {outside} 个片段越界或长度无效")
    print(f"草稿共 {sum(types.values())} 条轨道，{sum(clips.values())} 个片段，"
          f"含通用关键帧的片段 {keyed} 个")
    for kind in sorted(types):
        print(f"  {kind} 轨道 {types[kind]}，片段 {clips[kind]}")
    return Fraction(duration, 1_000_000), positive(obj.get("fps"))


def inspect_video(path, args, problems, pending):
    cmd = [
        "ffprobe", "-v", "error", "-protocol_whitelist", "file",
        "-show_entries", "stream=codec_type,width,height,avg_frame_rate,nb_frames,duration"
        ":stream_disposition=attached_pic:format=duration", "-of", "json",
        "-i", str(local_path(path)),
    ]
    try:
        raw = subprocess.run(cmd, capture_output=True, timeout=60, check=True)
    except FileNotFoundError:
        raise ValueError("找不到 ffprobe，无法检查视频") from None
    except subprocess.SubprocessError:
        raise ValueError("ffprobe 无法读取文件或检查超时") from None
    obj = json.loads(raw.stdout)
    streams = obj.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        problems.append("找不到视频流")
        return None, None
    audios = sum(s.get("codec_type") == "audio" for s in streams)
    size = f"{video.get('width')}x{video.get('height')}"
    rate = positive(video.get("avg_frame_rate"))
    duration = positive(video.get("duration")) or positive(obj.get("format", {}).get("duration"))
    frames = video.get("nb_frames")
    print(f"编码尺寸 {size}，平均帧率 {rate or '未知'}，帧数 {frames or '未知'}，音频流 {audios}")
    if args.require_audio and not audios:
        problems.append("成片缺少要求的音频流")
    if args.size and size != args.size:
        problems.append(f"编码尺寸不符合目标 {args.size}")
    if args.frames:
        if not str(frames).isdigit():
            pending.append("流元数据缺少帧数，请另行逐帧核验")
        elif int(frames) != args.frames:
            problems.append(f"帧数不符合目标 {args.frames}")
    if not duration:
        pending.append("缺少有效的视频时长")
    if not rate:
        pending.append("缺少有效的视频平均帧率")
    elif args.fps and abs(rate - args.fps) > Fraction(1, 1000):
        problems.append(f"平均帧率不符合目标 {args.fps}")
    return duration, rate


def main():
    parser = argparse.ArgumentParser(description="只读检查草稿、成片或同一完整时间线的两者")
    parser.add_argument("--draft", type=Path, help="草稿目录或明文 draft_content.json")
    parser.add_argument("--video", type=Path, help="本地视频")
    parser.add_argument("--size", help="目标编码尺寸，例如 1080x1920")
    parser.add_argument("--fps", type=parse_rate, help="目标平均帧率，支持 30000/1001 等分数")
    parser.add_argument("--frames", type=int, help="目标帧数")
    parser.add_argument("--require-audio", action="store_true", help="要求存在音频流")
    args = parser.parse_args()
    if not args.video and not args.draft:
        parser.error("至少提供 --video 或 --draft")
    if not args.video and any(x is not None for x in (args.size, args.fps, args.frames)):
        parser.error("尺寸、帧率、帧数目标需搭配 --video")
    if not args.video and args.require_audio:
        parser.error("--require-audio 需搭配 --video")
    if args.size is not None and not re.fullmatch(r"[1-9][0-9]*x[1-9][0-9]*", args.size):
        parser.error("--size 形如 1080x1920")
    if any(x is not None and x <= 0 for x in (args.fps, args.frames)):
        parser.error("帧率和帧数必须为正")
    problems, pending, lengths = [], [], {}
    for label, path in (("草稿", args.draft), ("视频", args.video)):
        if path is None:
            continue
        try:
            if label == "草稿":
                seconds, rate = inspect_draft(path, problems)
            else:
                seconds, rate = inspect_video(path, args, problems, pending)
            if seconds:
                print(f"{label}时长 {float(seconds):.6f} 秒")
                lengths[label] = seconds, rate
        except (OSError, ValueError, RecursionError, OverflowError) as exc:
            pending.append(f"{label}未核验，{exc}")
    if len(lengths) == 2:
        draft_time, draft_rate = lengths["草稿"]
        video_time, video_rate = lengths["视频"]
        rate = args.fps or video_rate or draft_rate
        if not rate:
            pending.append("缺少帧率，无法比对时长")
        elif abs(video_time - draft_time) > 1 / rate + Fraction(1, 1_000_000):
            problems.append("成片与草稿时长相差超过一帧，请核对导出区间")
    for msg in problems:
        print("不符合  " + msg)
    for msg in pending:
        print("待核验  " + msg)
    if problems:
        return 1
    if pending:
        return 2
    print("所选结构检查通过。画面、声音及可编辑性仍需实际核验。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
