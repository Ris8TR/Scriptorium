"""MiniMax voice clone / design requests (app/minimax_api.py), with a fake HTTP session. Stdlib only."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

import minimax_api  # noqa: E402
from minimax_api import MiniMaxClient, MiniMaxError  # noqa: E402


class FakeResponse:
    def __init__(self, data, status=200):
        self._data = data
        self.status_code = status
        self.reason = "OK" if status < 400 else "Error"

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kwargs):
        if "files" in kwargs:  # read the file now, as requests would
            name, f = kwargs["files"]["file"]
            kwargs["files"] = {"file": (name, f.read())}
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


OK = {"base_resp": {"status_code": 0, "status_msg": "success"}}


class MiniMaxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wav = os.path.join(self.tmp.name, "voice.wav")
        with open(self.wav, "wb") as f:
            f.write(b"RIFF....WAVE")

    def tearDown(self):
        self.tmp.cleanup()

    def client(self, *responses, region="global"):
        return MiniMaxClient("key-123", region, "speech-2.6-hd", session=FakeSession(*responses))

    def test_regions_and_auth(self):
        c = self.client(FakeResponse({"file": {"file_id": 42}, **OK}), region="china")
        self.assertEqual(c.upload_audio(self.wav), 42)
        url, kw = c.http.calls[0]
        self.assertEqual(url, "https://api.minimaxi.com/v1/files/upload")
        self.assertEqual(kw["headers"], {"Authorization": "Bearer key-123"})
        self.assertEqual(kw["data"], {"purpose": "voice_clone"})
        self.assertEqual(kw["files"]["file"], ("voice.wav", b"RIFF....WAVE"))
        self.assertEqual(minimax_api.base_url("global"), "https://api.minimax.io")
        with self.assertRaises(MiniMaxError):
            minimax_api.base_url("mars")

    def test_upload_checks(self):
        c = self.client()
        with self.assertRaises(MiniMaxError):
            c.upload_audio(self.wav, purpose="other")
        flac = os.path.join(self.tmp.name, "voice.flac")
        open(flac, "wb").close()
        with self.assertRaises(MiniMaxError):
            c.upload_audio(flac)
        self.assertEqual(c.http.calls, [])

    def test_clone_body(self):
        c = self.client(FakeResponse({"demo_audio": "https://x/demo.mp3", **OK}))
        out = c.clone_voice(42, "Narrator_01", preview_text="Hello.", prompt_file_id=7,
                            prompt_text="Hi there.", noise_reduction=True)
        url, kw = c.http.calls[0]
        self.assertEqual(url, "https://api.minimax.io/v1/voice_clone")
        self.assertEqual(kw["json"], {
            "file_id": 42, "voice_id": "Narrator_01",
            "need_noise_reduction": True, "need_volume_normalization": False,
            "clone_prompt": {"prompt_audio": 7, "prompt_text": "Hi there."},
            "text": "Hello.", "model": "speech-2.6-hd"})
        self.assertEqual(out["demo_audio"], "https://x/demo.mp3")

    def test_clone_without_preview_sends_no_model(self):
        c = self.client(FakeResponse(dict(OK)))
        c.clone_voice("42", "Narrator_01")
        body = c.http.calls[0][1]["json"]
        self.assertNotIn("model", body)
        self.assertNotIn("text", body)
        self.assertEqual(body["file_id"], 42)

    def test_voice_id_rules(self):
        for bad in ("short", "1starts_with_digit", "ends_with_", "has space", "x" * 257):
            with self.subTest(voice_id=bad), self.assertRaises(MiniMaxError):
                minimax_api.check_voice_id(bad)
        for good in ("Narrator", "voice-01_A", "a" * 256):
            minimax_api.check_voice_id(good)

    def test_api_error_is_raised(self):
        c = self.client(FakeResponse({"base_resp": {"status_code": 2038, "status_msg": "no permission"}}))
        with self.assertRaises(MiniMaxError) as ctx:
            c.clone_voice(1, "Narrator_01")
        self.assertEqual(ctx.exception.status_code, 2038)

    def test_voice_design_hex_audio(self):
        c = self.client(FakeResponse({"voice_id": "ttv-voice-1", "trial_audio": "49443303", **OK}))
        out = c.voice_design("A calm old man", "Good evening.")
        self.assertEqual(out, {"voice_id": "ttv-voice-1", "trial_audio": b"ID3\x03"})
        self.assertEqual(c.http.calls[0][1]["json"], {"prompt": "A calm old man", "preview_text": "Good evening."})

    def test_config(self):
        with self.assertRaises(MiniMaxError):
            MiniMaxClient.from_config({"minimax": {"provider": "none", "api_key": "k"}})
        with self.assertRaises(MiniMaxError):
            MiniMaxClient("k", "global", "speech-9", session=FakeSession())
        with self.assertRaises(MiniMaxError):
            MiniMaxClient("", session=FakeSession())


if __name__ == "__main__":
    unittest.main()
