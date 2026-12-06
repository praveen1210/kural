# Kural eval harness

Answers the judges' feedback with numbers: **does Kural respond in under a second, with the
right actions, under heavy construction noise?**

## 1. Record the clips (about 10 minutes)

Record each sentence in `cases.json` (the `say` field) as a separate WAV file:

- Phone voice recorder or Audacity, **mono, 16-bit PCM WAV** (any sample rate; the harness resamples).
- Speak naturally, the way a supervisor would. Get 2–3 different people if you can.
- Leave about half a second of silence at the start; trim long silence at the end.
- Save as the file named in `audio`, e.g. `clips/demo-tanglish.wav`.

## 2. Get real site noise

Record 1–2 minutes of real construction noise on site (mixer, cutter, hammering, generator)
with a phone and save it as `noise/site.wav`. This is what proves the "heavy construction
noise" claim, so use a real recording rather than a synthetic one.

## 3. Run

Start the server with `ALLOW_RESET=1` (see the main README), then from the project root:

```powershell
# clean audio
python eval/run_eval.py --server http://localhost:8080 --token <ENGINEER_TOKEN>

# heavy site noise, push-to-talk (supervisor taps the mic to finish)
python eval/run_eval.py --noise eval/noise/site.wav --snr 5 --ptt --token <ENGINEER_TOKEN>

# very heavy noise, 5 repeats per clip for stable latency numbers
python eval/run_eval.py --noise eval/noise/site.wav --snr 0 --ptt --repeat 5 --token <ENGINEER_TOKEN>
```

Each run writes `eval/results/<time>-<label>.csv` and a markdown summary with:

| Metric | Meaning |
|---|---|
| Intent accuracy | Kural called exactly the expected tools |
| Action accuracy | The right records are in the store (and no incident skipped approval) |
| Latency p50 / p90 | End of speech → first byte of Kural's voice, measured on the client |
| Sub-second responses | How many turns answered in under 1000 ms |
| Safety rule violations | Must always be 0 |

`--snr` is speech-to-noise ratio in dB: 10 = noticeable noise, 5 = loud site, 0 = very loud.

## Real-site baseline (judges' request)

Separately from this harness, time 2–3 supervisors writing today's daily report the current way
(paper or app), and note the minutes. Put those numbers next to Kural's in the demo video.
