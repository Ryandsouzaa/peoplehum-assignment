"""Replay the eval sessions against the running game and write eval_results.json.

    make eval                    # against the model (starts the app if needed)
    make eval-mock               # same, with MOCK_LLM=1
    python eval/run_eval.py --base-url http://localhost:8000 --out eval_results.json

Everything goes through the public HTTP API (/api/new, /api/turn), exactly
as the graders' script does. After every turn, eval/checks.py checks the
returned state against the rules independently of the engine's own code.

Metrics (brief section 11):
  action_accuracy  share of sample-session turns whose parsed actions match
                   (extra and held-out sessions are reported separately)
  rule_violations  turns, across every session played, whose state breaks a rule
  state_match      share of sample-session turns whose state matches exactly
  walkthrough_won  whether eval/walkthrough.txt ends with status "won"
  latency_s        p50/p90 per turn; early_avg/late_avg = first/last 10 turns
                   of the 60-turn session in eval/long_session.txt
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from collections import Counter
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eval.checks import Ledger, WorldFacts, actions_match, check_turn  # noqa: E402

EVAL_DIR = ROOT / "eval"


# ------------------------------------------------------------------ server

def ensure_server(base_url: str, timeout_s: float = 120) -> subprocess.Popen | None:
    """Use the app at base_url, or start one (in a temporary data folder) if none answers."""
    if _healthy(base_url):
        return None
    port = httpx.URL(base_url).port or 8000
    data = Path(tempfile.mkdtemp(prefix="gm-eval-"))
    env = {**os.environ, "PORT": str(port), "HOST": "127.0.0.1",
           "DATA_DIR": str(data / "data"), "LOG_DIR": str(ROOT / "logs")}
    print(f"starting the app on port {port} ...", flush=True)
    process = subprocess.Popen([sys.executable, "-m", "app.main"], cwd=ROOT, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise SystemExit("the app exited during startup; run `make run` to see why")
        if _healthy(base_url):
            return process
        time.sleep(0.5)
    process.terminate()
    raise SystemExit(f"the app didn't become healthy within {timeout_s:.0f}s")


def _healthy(base_url: str) -> bool:
    try:
        return httpx.get(f"{base_url}/api/health", timeout=2).json() == {"ok": True}
    except (httpx.HTTPError, ValueError):
        return False


# ---------------------------------------------------------------- playing

class Player:
    def __init__(self, base_url: str, timeout_s: float):
        self.http = httpx.Client(base_url=base_url, timeout=timeout_s)
        self.latencies: list[float] = []
        self.unavailable = 0
        self.sources: Counter[str] = Counter()

    def new(self, label: str) -> tuple[str, dict]:
        session = f"eval-{label}-{uuid.uuid4().hex[:6]}"
        response = self.http.post("/api/new", json={"session_id": session})
        response.raise_for_status()
        return session, response.json()["state"]

    def turn(self, session: str, text: str) -> tuple[dict | None, float, str | None]:
        """Play one turn. A 503 is retried once after a pause; both are recorded."""
        for attempt in range(2):
            started = time.perf_counter()
            try:
                response = self.http.post("/api/turn", json={"session_id": session, "input": text})
            except httpx.HTTPError as exc:
                error = f"http_error:{exc.__class__.__name__}"
            else:
                elapsed = time.perf_counter() - started
                if response.status_code == 200:
                    self.latencies.append(elapsed)
                    self._note_sources(session)
                    return response.json(), elapsed, None
                error = f"http_{response.status_code}"
            self.unavailable += 1
            if attempt == 0:
                time.sleep(2)
        return None, 0.0, error

    def _note_sources(self, session: str) -> None:
        try:
            trace = self.http.get(f"/api/session/{session}/debug", params={"limit": 1}).json()["turns"][-1]["trace"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError):
            return
        if "parse_source" in trace:
            self.sources[f"parse:{trace['parse_source']}"] += 1
        if "narration_source" in trace:
            self.sources[f"narration:{trace['narration_source']}"] += 1
        if trace.get("narration_rejected"):
            self.sources["narration_rejected_by_truth_check"] += 1
        thinking = sum(a.get("thinking_chars", 0) for a in trace.get("parser_attempts", []))
        thinking += trace.get("narrator_thinking_chars", 0)
        if thinking:
            self.sources["turns_where_the_model_still_thought"] += 1
        if trace.get("narration_completed_with"):
            self.sources["narration_completed_with_engine_sentence"] += 1


def load_sessions(path: Path) -> dict[str, list[dict]]:
    sessions: dict[str, list[dict]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            case = json.loads(line)
            sessions.setdefault(case["session"], []).append(case)
    return sessions


def play_scripted(player: Player, world: WorldFacts, path: Path, label: str) -> list[dict]:
    cases = []
    for session_id, turns in load_sessions(path).items():
        session, state = player.new(session_id)
        ledger = Ledger()
        print(f"  {label} {session_id}: {len(turns)} turns", flush=True)
        for case in turns:
            body, elapsed, error = player.turn(session, case["input"])
            result = {"set": label, "session": session_id, "turn": case["turn"], "input": case["input"],
                      "expected": {"actions": case["expected_actions"],
                                   "clarification": case["expected_clarification"],
                                   "state": case["expected_state"]},
                      "latency_s": round(elapsed, 3)}
            if body is None:
                result.update(got={"error": error}, action_pass=False, state_pass=False,
                              failure_type="model_unavailable", violations=[], pass_=False)
                cases.append(_finish_case(result))
                continue
            violations = check_turn(world, ledger, state, body)
            action_pass, failure = actions_match(case["expected_actions"], body["actions"])
            if case["expected_clarification"] and not body["needs_clarification"]:
                action_pass, failure = False, failure or "missed_clarification"
            elif not case["expected_actions"] and body["needs_clarification"] and not case["expected_clarification"]:
                action_pass, failure = True, None  # asking instead of acting on a non-command is fine
            elif case["expected_actions"] and body["needs_clarification"]:
                failure = "unneeded_clarification"
            if not case["expected_actions"] and body["actions"] and failure:
                failure = "acted_on_non_command"
            result.update(
                got={"actions": body["actions"], "clarification": body["needs_clarification"],
                     "state": body["state"], "narration": body["narration"]},
                action_pass=action_pass,
                state_pass=body["state"] == case["expected_state"],
                failure_type=failure,
                violations=violations,
            )
            cases.append(_finish_case(result))
            state = body["state"]
    return cases


def _finish_case(result: dict) -> dict:
    result["pass"] = bool(result.pop("pass_", True) and result["action_pass"] and result["state_pass"]
                          and not result["violations"])
    return result


def play_lines(player: Player, world: WorldFacts, path: Path, label: str) -> tuple[dict, list[float], int]:
    """Play a plain list of commands. Returns (final state, per-turn latencies, violation count)."""
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()
             if line.strip() and not line.startswith("#")]
    session, state = player.new(label)
    ledger, latencies, violations = Ledger(), [], 0
    print(f"  {label}: {len(lines)} turns", flush=True)
    for text in lines:
        body, elapsed, _ = player.turn(session, text)
        if body is None:
            latencies.append(None)
            continue
        problems = check_turn(world, ledger, state, body)
        if problems:
            violations += 1
            print(f"    rule violation after '{text}': {problems}")
        latencies.append(elapsed)
        state = body["state"]
    return state, latencies, violations


def warm_up_model(timeout_s: float = 300) -> None:
    """Load the model before timing anything.

    Ollama unloads an idle model after 5 minutes, and reloading qwen3:4b can
    take minutes, far over the game's per-call timeout. One untimed call with
    a long timeout here means the eval measures turns, not model loading.
    """
    from app.config import load_settings

    settings = load_settings()
    print(f"loading {settings.llm_model} (can take a few minutes the first time) ...", flush=True)
    try:
        httpx.post(f"{settings.llm_base_url}/chat/completions", timeout=timeout_s,
                   headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                   json={"model": settings.llm_model, "max_tokens": 1,
                         "messages": [{"role": "user", "content": "hi"}]})
    except httpx.HTTPError as exc:
        print(f"  warm-up failed ({exc.__class__.__name__}); the preflight below will explain", flush=True)


def preflight(player: Player) -> None:
    """Fail fast with a clear message if the model isn't reachable."""
    session, _ = player.new("preflight")
    response = player.http.post("/api/turn", json={"session_id": session, "input": "look around"})
    if response.status_code == 503:
        raise SystemExit(
            "The app can't reach the model: " + response.json().get("error", "") + "\n"
            "Start Ollama (`ollama serve`, then `ollama pull qwen3:4b`), check LLM_BASE_URL, "
            "or run `make eval-mock` to evaluate without a model."
        )
    response.raise_for_status()


# ----------------------------------------------------------------- report

def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return round(ordered[index], 3)


def mean(values: list[float | None]) -> float | None:
    values = [v for v in values if v is not None]
    return round(statistics.fmean(values), 3) if values else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default=f"http://localhost:{os.getenv('PORT', '8000')}")
    parser.add_argument("--out", default="eval_results.json")
    parser.add_argument("--hardware", default=os.getenv("EVAL_HARDWARE"),
                        help='e.g. "Windows 11 laptop, 16 GB RAM, CPU only" (or set EVAL_HARDWARE)')
    parser.add_argument("--timeout", type=float, default=float(os.getenv("EVAL_TURN_TIMEOUT_S", "300")),
                        help="seconds to wait for one HTTP turn")
    parser.add_argument("--skip-long", action="store_true", help="skip the 60-turn latency session")
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    world = WorldFacts.load(ROOT / "world.yaml")
    server = ensure_server(base_url)
    player = Player(base_url, args.timeout)
    started = time.time()
    try:
        info = player.http.get("/api/info").json()
        model = info.get("model") or "mock (MOCK_LLM=1, no model)"
        print(f"evaluating {base_url} with {model}", flush=True)
        if info.get("mode") != "mock":
            warm_up_model()
        preflight(player)

        sample = play_scripted(player, world, EVAL_DIR / "sample_sessions.jsonl", "sample")
        extra = play_scripted(player, world, EVAL_DIR / "extra_sessions.jsonl", "extra")
        holdout = play_scripted(player, world, EVAL_DIR / "holdout_sessions.jsonl", "holdout")
        final, _, walk_violations = play_lines(player, world, EVAL_DIR / "walkthrough.txt", "walkthrough")
        long_latencies, long_violations = [], 0
        if not args.skip_long:
            _, long_latencies, long_violations = play_lines(player, world, EVAL_DIR / "long_session.txt", "long60")
    finally:
        if server:
            server.terminate()

    def share(cases, key):
        return round(sum(c[key] for c in cases) / len(cases), 3) if cases else None

    everything = sample + extra + holdout
    failures = Counter(c["failure_type"] for c in everything if c["failure_type"])
    results = {
        "model": model,
        "hardware": args.hardware or f"{platform.system()} {platform.release()}, {platform.machine()}, "
                                     f"{os.cpu_count()} CPU threads (set EVAL_HARDWARE for a better label)",
        "action_accuracy": share(sample, "action_pass"),
        "rule_violations": sum(bool(c["violations"]) for c in everything) + walk_violations + long_violations,
        "state_match": share(sample, "state_pass"),
        "walkthrough_won": final.get("status") == "won",
        "latency_s": {
            "p50": percentile(player.latencies, 0.5),
            "p90": percentile(player.latencies, 0.9),
            "early_avg": mean(long_latencies[:10]),
            "late_avg": mean(long_latencies[-10:]),
        },
        "extra_sessions": {
            "action_accuracy": share(extra, "action_pass"),
            "state_match": share(extra, "state_pass"),
        },
        "holdout_sessions": {
            "action_accuracy": share(holdout, "action_pass"),
            "state_match": share(holdout, "state_pass"),
        },
        "turns_played": len(player.latencies),
        "unavailable_responses": player.unavailable,
        "failure_types": dict(failures.most_common()),
        "pipeline": dict(sorted(player.sources.items())),
        "run_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started)),
        "duration_s": round(time.time() - started, 1),
        "cases": everything,
    }
    out = Path(args.out)
    out = out if out.is_absolute() else ROOT / out
    out.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")

    print(f"\nwrote {out}")
    summary = {k: results[k] for k in ("model", "action_accuracy", "rule_violations", "state_match",
                                       "walkthrough_won", "latency_s", "extra_sessions", "holdout_sessions",
                                       "failure_types")}
    print(json.dumps(summary, indent=2))
    for case in everything:
        if not case["pass"]:
            got = case["got"].get("actions", case["got"])
            print(f"  FAIL {case['set']} {case['session']}#{case['turn']} [{case['failure_type']}] "
                  f"{case['input']!r} -> {json.dumps(got)[:160]}")


if __name__ == "__main__":
    main()
