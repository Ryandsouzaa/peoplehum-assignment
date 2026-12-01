# Running the model

The game talks to any OpenAI-compatible server at `LLM_BASE_URL`. The
default is Ollama on `http://localhost:11434/v1` with `qwen3:4b`.

## On your own machine

1. Install Ollama from <https://ollama.com> (Windows: `winget install Ollama.Ollama`).
2. **Open a new terminal** so `ollama` is on your PATH. On Windows, if it's
   still not found, run it by its full path:
   `& "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" --version`
3. Make sure the Ollama app is running (it starts a server on port 11434),
   then download the model and try it:
   ```bash
   ollama pull qwen3:4b
   ollama run qwen3:4b "Describe a damp cellar in one sentence."
   ```
4. Start the game with `make run`, or measure it with `make eval`.

On a CPU-only laptop each model call can take 10–60 seconds. Give turns more
time so they don't return 503, and label the hardware in the results:

```bash
# macOS / Linux / Git Bash
LLM_TIMEOUT_S=120 TURN_TIMEOUT_S=240 EVAL_HARDWARE="Windows 11 laptop, 16 GB RAM, CPU only" make eval
```
```powershell
# PowerShell
$env:LLM_TIMEOUT_S=120; $env:TURN_TIMEOUT_S=240; $env:EVAL_HARDWARE="Windows 11 laptop, 16 GB RAM, CPU only"; make eval
```

If `qwen3:4b` is too slow, `qwen3:1.7b` works the same way
(`LLM_MODEL=qwen3:1.7b`). Grading uses `qwen3:4b`, so report which you used.

## On a free Colab GPU

The graders run `qwen3:4b` on a GPU, so a Colab T4 gives latency closer to
theirs. The app and the model both run inside the Colab machine, so this
matches "local model, no cloud API". Upload the project zip, then run these
cells:

```bash
# 1. Install and start Ollama
!curl -fsSL https://ollama.com/install.sh | sh
!nohup ollama serve > ollama.log 2>&1 &
!sleep 5 && ollama pull qwen3:4b

# 2. Unpack the project and install it
!unzip -q your-project.zip -d game && cd game && pip install -q -r requirements.txt

# 3. Run the eval (it starts the app itself)
!cd game && EVAL_HARDWARE="Google Colab, NVIDIA T4 GPU" python eval/run_eval.py --out eval_results.json
```

Download `game/eval_results.json` afterwards and put it in the project root.
