"""Health check of a freshly built environment, run by the Windows installers and Pinokio.

    <new python> check_env.py [--like <old python>]

Imports everything Scriptorium needs and makes the GPU compute something. With
--like, it also fails when the old environment could use the GPU and the new
one cannot. Exit code 0 = the environment can be used.
"""
import subprocess
import sys

# Some GPU driver / runtime pairs see the card and then never answer: give up
# instead of leaving the installer waiting forever.
TIMEOUT_S = 180

MODULES = ("numpy", "soundfile", "librosa", "transformers", "peft", "fastapi", "uvicorn",
           "python_multipart", "aiofiles", "openai", "anthropic", "gradio_client",
           "torch", "torchaudio", "qwen_tts")


def old_python_had_gpu(python):
    try:
        out = subprocess.run([python, "-c", "import torch; print(torch.cuda.is_available())"],
                             capture_output=True, text=True, timeout=120)
        return out.stdout.strip().endswith("True")
    except (OSError, subprocess.SubprocessError):
        return False


def main():
    import importlib
    print("(warnings about SoX and flash-attn below are harmless: Scriptorium does not use them)", flush=True)
    failed = []
    for name in MODULES:
        try:
            importlib.import_module(name)
        except Exception as e:
            failed.append(f"{name}: {type(e).__name__}: {e}")
    if failed:
        print("[ERROR] These libraries do not work in the new environment:")
        for line in failed:
            print("  -", line)
        return 1

    import torch
    print(f"Python {sys.version.split()[0]} - PyTorch {torch.__version__}")
    if torch.cuda.is_available():
        print(f"GPU: {torch.cuda.get_device_name(0)}, testing it...", flush=True)
        x = torch.randn(256, 256, device="cuda")
        value = (x @ x).sum().item()
        if value != value:
            print("[ERROR] The GPU returned an invalid result.")
            return 1
        print("GPU OK")
        return 0
    if len(sys.argv) == 3 and sys.argv[1] == "--like" and old_python_had_gpu(sys.argv[2]):
        print("[ERROR] The old environment can use the GPU, the new one cannot: update the GPU driver.")
        return 1
    print("GPU: NOT FOUND, Scriptorium will run on the CPU (check the GPU driver)")
    return 0


def supervise(command, timeout):
    """Run the check in a process of its own: a hang or a crash in there is an error too."""
    try:
        code = subprocess.run(command, timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        print(f"[ERROR] No answer after {timeout} seconds: the GPU, its driver and this PyTorch do not work together.")
        return 1
    if code:
        print(f"[ERROR] The environment did not pass the check (exit code {code}).")
    return 1 if code else 0


if __name__ == "__main__":
    if "--child" in sys.argv:
        sys.argv.remove("--child")
        sys.exit(main())
    sys.exit(supervise([sys.executable, __file__, *sys.argv[1:], "--child"], TIMEOUT_S))
