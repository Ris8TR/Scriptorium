module.exports = {
  run: [{
    method: "shell.run",
    params: {
      message: "uv cache clean"
    }
  }, {
    method: "shell.run",
    params: {
      path: "../app",
      // Python 3.14; 3.12 where PyTorch has no 3.14 build (AMD, Intel Mac)
      env: { UV_VENV_CLEAR: "1" },
      message: "uv venv --python {{gpu === 'amd' || (platform === 'darwin' && arch !== 'arm64') ? '3.12' : '3.14'}} --python-preference only-managed env"
    }
  }, {
    method: "shell.run",
    params: {
      venv: "env",
      path: "../app",
      message: [
        "uv pip uninstall google-genai",
        "uv pip install -r requirements.txt",
        "uv pip install qwen-tts==0.1.1"
      ]
    }
  }, {
    method: "script.start",
    params: {
      uri: "torch.js",
      params: {
        path: "../app",
        venv: "env"
      }
    }
  }, {
    method: "notify",
    params: {
      html: "Installation Complete! Click 'Start' to launch the application."
    }
  }]
}
