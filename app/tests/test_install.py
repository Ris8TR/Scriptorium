"""The installers: same libraries everywhere, and every one ends with the environment check."""
import contextlib
import io
import os
import re
import sys
import unittest

PROJECT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

QWEN = "qwen-tts==0.1.1"
# What qwen-tts 0.1.1 declares, without gradio: only its demo page uses it
QWEN_NEEDS = {"transformers": "4.57.3", "accelerate": "1.12.0", "librosa": None, "soundfile": None,
              "sox": None, "onnxruntime": None, "einops": None}
INSTALLERS = ("install/windows_cuda.bat", "install/windows_rocm.bat", "install/docker/Dockerfile",
              "pinokio/install.js", "README.md")


def read(path):
    with open(os.path.join(PROJECT, *path.split("/")), encoding="utf-8") as f:
        return f.read()


def requirements():
    """[(name, specifier, marker)] of install/requirements.txt and the file it includes."""
    install, app = read("install/requirements.txt"), read("app/requirements.txt")
    found = []
    for line in (install + "\n" + app).splitlines():
        line = line.split("#")[0].strip()
        if line and not line.startswith("-r"):
            spec, _, marker = line.partition(";")
            name, rest = re.match(r"([A-Za-z0-9_.-]+)(.*)", spec.strip()).groups()
            found.append((name.lower().replace("_", "-"), rest.strip(), marker.strip()))
    return found


class LibrariesTest(unittest.TestCase):
    def test_everything_qwen_tts_needs_is_listed(self):
        """qwen-tts is installed without its dependencies: they must be ours, at the versions it accepts."""
        ours = {name: spec for name, spec, _ in requirements()}
        for name, version in QWEN_NEEDS.items():
            self.assertIn(name, ours)
            if version:
                self.assertEqual(ours[name], f"=={version}", f"qwen-tts 0.1.1 only works with {name} {version}")

    def test_the_demo_page_of_qwen_tts_is_not_installed(self):
        names = {name for name, _, _ in requirements()}
        self.assertNotIn("gradio", names)
        self.assertNotIn("qwen-tts", names, "a requirements file would also install gradio")
        for path in INSTALLERS:
            commands = [line for line in read(path).splitlines() if QWEN in line]
            self.assertTrue(commands, f"{path} does not install {QWEN}")
            for line in commands:
                self.assertIn("--no-deps", line, path)

    def test_pillow_is_listed(self):
        """transformers cannot load qwen-tts if torchvision lacks it, and Pinokio installs torchvision alone."""
        self.assertIn("torchvision", read("pinokio/torch.js"))
        self.assertIn("pillow", {name for name, _, _ in requirements()})

    def test_librosa_fits_the_python_version(self):
        """librosa 1.x needs Python 3.13; AMD on Windows uses 3.12."""
        found = {marker.replace("'", '"'): spec for name, spec, marker in requirements() if name == "librosa"}
        self.assertEqual(found, {'python_version >= "3.13"': "==1.1.0", 'python_version < "3.13"': "==0.11.0"})

    def test_old_environments_get_the_security_fixes(self):
        ours = {name: spec for name, spec, _ in requirements()}
        for name in ("certifi", "urllib3", "anyio", "msgpack", "fsspec"):
            self.assertRegex(ours.get(name, ""), r"^>=\d")
        # PyTorch 2.11 needs setuptools < 82
        self.assertNotIn("setuptools", ours)


class InstallersTest(unittest.TestCase):
    def test_every_installer_checks_the_environment(self):
        self.assertIn("check_env.py", read("install/activate_env.bat"))
        for path in ("install/windows_cuda.bat", "install/windows_rocm.bat"):
            self.assertIn("activate_env.bat", read(path))
        self.assertIn("import qwen_tts", read("install/docker/Dockerfile"))
        self.assertIn("python install/check_env.py", read("README.md"))
        pinokio = read("pinokio/install.js")
        self.assertIn("check_env.py", pinokio)
        self.assertGreater(pinokio.index("check_env.py"), pinokio.index("torch.js"), "PyTorch comes first")

    def test_pinokio_on_amd_windows_installs_what_the_windows_installer_does(self):
        self.assertNotIn("directml", read("pinokio/torch.js").lower())
        bat = read("install/windows_rocm.bat")
        base = re.search(r'set "ROCM_URL=(.+?)"', bat).group(1)
        wanted = {base + name.replace("%%", "%") for name in re.findall(r"%ROCM_URL%(/\S+)", bat)}
        listed = {line for line in read("install/rocm_windows.txt").splitlines() if line.startswith("https://")}
        self.assertEqual(len(wanted), 7)
        self.assertEqual(listed, wanted)
        self.assertIn("rocm_windows.txt", read("pinokio/torch.js"))


class CheckTest(unittest.TestCase):
    """Pinokio stops the installation when it reads [ERROR]: a check that dies silently would look fine."""

    def supervise(self, code, timeout=60):
        sys.path.insert(0, os.path.join(PROJECT, "install"))
        self.addCleanup(sys.path.pop, 0)
        import check_env
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = check_env.supervise([sys.executable, "-c", code], timeout)
        return result, out.getvalue()

    def test_a_check_that_hangs_is_an_error(self):
        code, out = self.supervise("import time; time.sleep(60)", timeout=1)
        self.assertEqual(code, 1)
        self.assertIn("[ERROR]", out)

    def test_a_check_that_crashes_is_an_error(self):
        for crash in ("import os; os._exit(3)", "import os; os._exit(1)"):
            code, out = self.supervise(crash)
            self.assertEqual(code, 1)
            self.assertIn("[ERROR]", out)

    def test_a_check_that_passes_is_quiet(self):
        self.assertEqual(self.supervise("pass"), (0, ""))


if __name__ == "__main__":
    unittest.main()
