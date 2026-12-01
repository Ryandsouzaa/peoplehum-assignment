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
theirs. The app and the model both run inside the Colab machine, so this is
still a local model, not a cloud API.

1. Open <https://colab.research.google.com>, create a new notebook, then
   **Runtime → Change runtime type → T4 GPU → Save**.
2. Upload the project zip with the folder icon on the left (drag the zip in).
3. Run these cells one at a time:

```bash
# Install and start Ollama, then download the model (~3 minutes)
!apt-get -qq install -y zstd pciutils > /dev/null
!curl -fsSL https://ollama.com/install.sh | sh
!nohup ollama serve > ollama.log 2>&1 &
!sleep 5 && ollama pull qwen3:4b
```
```bash
# Unpack the project and install it
!unzip -q -o ai-game-master.zip
%cd ai-game-master
!pip install -q -r requirements.txt
```
```bash
# Check the model, then run the eval (it starts the app itself)
!python scripts/check_model.py --quick
!EVAL_HARDWARE="Google Colab, NVIDIA T4 GPU" python eval/run_eval.py --out eval_results.json
```

4. Download `eval_results.json` and `logs/turns.jsonl` from the file panel
   (right-click → Download) and put them in the project folder on your laptop.
