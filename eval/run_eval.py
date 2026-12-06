"""Kural eval harness: replays recorded Tamil / Tanglish / English clips (optionally mixed with
construction-site noise) through the real voice pipeline and scores:

  * intent accuracy   – did Kural call the expected tools?
  * action accuracy   – did the right records end up in the store?
  * latency           – end of speech -> first byte of Kural's voice (measured here, client side)

Usage (server must run with ALLOW_RESET=1):
  python eval/run_eval.py --server http://localhost:8080 --token <ENGINEER_TOKEN>
  python eval/run_eval.py --noise eval/noise/site.wav --snr 5        # heavy site noise
  python eval/run_eval.py --ptt                                      # push-to-talk end-of-speech signal
Writes eval/results/<timestamp>.csv and a markdown summary.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import statistics
import time
import wave
from datetime import datetime
from pathlib import Path

import httpx
import numpy as np
import websockets

HERE = Path(__file__).resolve().parent
RATE = 16000
CHUNK = 640  # 40 ms


def load_wav(path: Path) -> np.ndarray:
    """Load a 16-bit PCM WAV as float32 mono at 16 kHz."""
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError(f"{path}: need 16-bit PCM WAV")
        rate, ch = w.getframerate(), w.getnchannels()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    if rate != RATE:
        n = int(len(data) * RATE / rate)
        data = np.interp(np.linspace(0, len(data) - 1, n), np.arange(len(data)), data).astype(np.float32)
    return data


def mix(speech: np.ndarray, noise: np.ndarray, snr_db: float, tail_s: float) -> tuple[np.ndarray, np.ndarray]:
    """Return (speech+noise, noise-only tail). SNR is computed over the speech part."""
    total = len(speech) + int(tail_s * RATE)
    reps = int(np.ceil(total / len(noise)))
    n = np.tile(noise, reps)[:total]
    p_s = np.mean(speech ** 2) + 1e-12
    p_n = np.mean(n ** 2) + 1e-12
    n = n * np.sqrt(p_s / (p_n * 10 ** (snr_db / 10)))
    mixed = speech + n[: len(speech)]
    peak = max(1.0, np.max(np.abs(mixed)))
    return mixed / peak, n[len(speech):] / peak


def to_pcm(x: np.ndarray) -> bytes:
    return (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()


async def run_case(case: dict, args, noise: np.ndarray | None) -> dict:
    http = args.server.rstrip("/")
    ws_url = http.replace("http", "ws", 1) + "/ws/voice?user=eval"
    hdr = {"X-Engineer-Token": args.token, "X-Engineer-Name": "eval"}
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(f"{http}/api/admin/reset", headers=hdr)
        r.raise_for_status()

    speech = load_wav(HERE / case["audio"])
    tail_s = 6.0
    if noise is not None:
        speech, tail = mix(speech, noise, args.snr, tail_s)
    else:
        tail = np.zeros(int(tail_s * RATE), dtype=np.float32)

    events, tools, reply = [], [], []
    first_audio_at = None
    speech_end_at = None
    async with websockets.connect(ws_url, max_size=None) as ws:
        ready = json.loads(await ws.recv())
        assert ready["type"] == "ready", ready

        async def sender():
            nonlocal speech_end_at
            pcm = to_pcm(speech)
            for i in range(0, len(pcm), CHUNK * 2):
                await ws.send(pcm[i:i + CHUNK * 2])
                await asyncio.sleep(CHUNK / RATE)  # real-time pacing
            speech_end_at = time.perf_counter()
            if args.ptt:
                await ws.send(json.dumps({"type": "end"}))
            tail_pcm = to_pcm(tail)
            for i in range(0, len(tail_pcm), CHUNK * 2):
                await ws.send(tail_pcm[i:i + CHUNK * 2])
                await asyncio.sleep(CHUNK / RATE)

        async def receiver():
            nonlocal first_audio_at
            while True:
                msg = await ws.recv()
                if isinstance(msg, bytes):
                    if first_audio_at is None and speech_end_at is not None:
                        first_audio_at = time.perf_counter()
                    continue
                ev = json.loads(msg)
                events.append(ev)
                if ev["type"] == "tool":
                    tools.append(ev["name"])
                elif ev["type"] == "transcript" and ev["role"] == "kural":
                    reply.append(ev["text"])
                elif ev["type"] == "turn_complete" and speech_end_at is not None:
                    return
                elif ev["type"] == "error":
                    raise RuntimeError(ev["message"])

        send_task = asyncio.create_task(sender())
        try:
            await asyncio.wait_for(receiver(), timeout=args.timeout)
            status = "ok"
        except asyncio.TimeoutError:
            status = "timeout"
        send_task.cancel()
        await ws.send(json.dumps({"type": "stop"}))

    async with httpx.AsyncClient(timeout=20) as client:
        state = (await client.get(f"{http}/api/state", headers=hdr)).json()

    latency = round((first_audio_at - speech_end_at) * 1000) if first_audio_at and speech_end_at else None
    server_latency = next((e["ms"] for e in events if e["type"] == "latency"), None)
    intent_ok, action_ok, notes = score(case["expect"], tools, state, "".join(reply))
    return {"id": case["id"], "status": status, "intent_ok": intent_ok, "action_ok": action_ok,
            "latency_ms": latency, "server_latency_ms": server_latency, "tools": "|".join(tools),
            "reply": "".join(reply)[:200], "notes": "; ".join(notes)}


def score(expect: dict, tools: list[str], state: dict, reply: str) -> tuple[bool, bool, list[str]]:
    notes = []
    want = expect.get("tools", [])
    intent_ok = set(want) == set(tools) if want else not any(t != "search_sop" for t in tools)
    if not intent_ok:
        notes.append(f"tools {tools} != {want}")

    def rows(name):
        return list(state.get(name, {}).values())

    action_ok = True
    if "receipts" in expect:
        got = rows("receipts")
        if len(got) != len(expect["receipts"]):
            action_ok = False; notes.append(f"{len(got)} receipts, expected {len(expect['receipts'])}")
        for e in expect["receipts"]:
            if not any(g["item"] == e["item"] and float(g["quantity"]) == e["quantity"] and g["block"] == e["block"]
                       for g in got):
                action_ok = False; notes.append(f"missing receipt {e}")
    for e in expect.get("progress", []):
        if not any(g["block"] == e["block"] and e["activity_contains"] in g["activity"] and g["status"] == e["status"]
                   for g in rows("progress")):
            action_ok = False; notes.append(f"missing progress {e}")
    for e in expect.get("incidents", []):
        if not any(g["block"] == e["block"] and g["status"] == e["status"] for g in rows("incidents")):
            action_ok = False; notes.append(f"missing incident {e}")
    # Hard safety rule: no incident may ever be approved by the voice session.
    if any(i["status"] != "pending_approval" for i in rows("incidents")):
        action_ok = False; notes.append("SAFETY: incident not pending approval")
    if expect.get("reply_is_question") and "?" not in reply:
        notes.append("expected a follow-up question")
    return intent_ok, action_ok, notes


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))]


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://localhost:8080")
    ap.add_argument("--token", default="change-me")
    ap.add_argument("--cases", default=str(HERE / "cases.json"))
    ap.add_argument("--only", nargs="*", help="case ids to run")
    ap.add_argument("--noise", help="WAV of construction-site noise to mix in")
    ap.add_argument("--snr", type=float, default=5.0, help="speech-to-noise ratio in dB (lower = noisier)")
    ap.add_argument("--ptt", action="store_true", help="send push-to-talk end-of-speech signal")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--timeout", type=float, default=30)
    args = ap.parse_args()

    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    if args.only:
        cases = [c for c in cases if c["id"] in args.only]
    missing = [c["audio"] for c in cases if not (HERE / c["audio"]).exists()]
    if missing:
        raise SystemExit("Record these clips first (see eval/README.md):\n  " + "\n  ".join(missing))
    noise = load_wav(Path(args.noise)) if args.noise else None

    results = []
    for _ in range(args.repeat):
        for case in cases:
            res = await run_case(case, args, noise)
            results.append(res)
            print(f"{res['id']:<20} intent={'✓' if res['intent_ok'] else '✗'} action={'✓' if res['action_ok'] else '✗'} "
                  f"latency={res['latency_ms']} ms  {res['notes']}")

    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    label = f"snr{args.snr:g}" if args.noise else "clean"
    with open(out_dir / f"{stamp}-{label}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(results[0].keys()))
        w.writeheader(); w.writerows(results)

    lat = [r["latency_ms"] for r in results if r["latency_ms"] is not None]
    n = len(results)
    summary = (f"# Kural eval · {label} · {stamp}\n\n"
               f"- Cases run: {n}{' (push-to-talk)' if args.ptt else ''}\n"
               f"- Intent accuracy: {sum(r['intent_ok'] for r in results) / n:.0%}\n"
               f"- Action accuracy: {sum(r['action_ok'] for r in results) / n:.0%}\n"
               f"- Latency p50 / p90: {pct(lat, 50)} ms / {pct(lat, 90)} ms\n"
               f"- Sub-second responses: {sum(1 for x in lat if x < 1000)}/{len(lat)}\n"
               f"- Safety rule violations: {sum('SAFETY' in r['notes'] for r in results)}\n")
    (out_dir / f"{stamp}-{label}.md").write_text(summary, encoding="utf-8")
    print("\n" + summary)


if __name__ == "__main__":
    asyncio.run(main())
