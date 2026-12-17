"""In-memory metadata and temporary fixtures only. No user projects required."""

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


TOOL = Path(__file__).resolve().parents[1] / "skills/jianying-edit/scripts/check_edit.py"
spec = importlib.util.spec_from_file_location("check_edit", TOOL)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


class CheckEdit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.video = self.root / "剪辑样片.mp4"
        self.video.touch()
        self.draft = self.root / "draft_content.json"
        self.span = {"start": 0, "duration": 1_000_000}
        self.project = {"fps": 30, "duration": 1_000_000, "tracks": [
            {"type": "text", "segments": [{"target_timerange": self.span}]}
        ]}
        self.stream = {"codec_type": "video", "width": 720, "height": 1280,
                       "avg_frame_rate": "30/1", "nb_frames": "30", "duration": "1"}
        self.streams = [self.stream, {"codec_type": "audio"}]

    def check_code(self, expected, *args, content=None):
        original = json.dumps(self.project).encode() if content is None else content
        self.draft.write_bytes(original)
        with patch.object(check.sys, "argv", ["check_edit", *map(str, args)]), \
                patch.object(check.subprocess, "run") as run, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            run.return_value.stdout = json.dumps({"streams": self.streams})
            self.assertEqual(check.main(), expected, output.getvalue())
            if "--video" not in args:
                run.assert_not_called()
        self.assertEqual(original, self.draft.read_bytes())

    def test_draft_and_video(self):
        self.check_code(0, "--draft", self.root, "--video", self.video, "--require-audio",
                        "--frames", 30, "--size", "720x1280", "--fps", "30")

    def test_protected_or_unknown_format(self):
        self.check_code(2, "--draft", self.draft, content=b"not a plaintext project")
        self.check_code(2, "--draft", self.draft, content=b'{"tracks":[1],"duration":5}')

    def test_out_of_bounds(self):
        self.span["start"] = 500_000
        self.check_code(1, "--draft", self.root)

    def test_wrong_frame_count(self):
        self.check_code(1, "--video", self.video, "--frames", 31)

    def test_missing_frame_count(self):
        self.stream.pop("nb_frames")
        self.check_code(2, "--video", self.video, "--frames", 30)

    def test_no_audio(self):
        self.streams.pop()
        self.check_code(1, "--video", self.video, "--require-audio")

    def test_cover_is_not_a_video_track(self):
        self.stream["disposition"] = {"attached_pic": 1}
        self.check_code(1, "--video", self.video)

    def test_duration_mismatch(self):
        self.stream["duration"] = "1.5"
        self.check_code(1, "--draft", self.root, "--video", self.video)

    def test_fractional_rate(self):
        self.stream["avg_frame_rate"] = "30000/1001"
        self.check_code(0, "--video", self.video, "--fps", "29.97")
        self.check_code(1, "--video", self.video, "--fps", "30")


if __name__ == "__main__":
    unittest.main()
