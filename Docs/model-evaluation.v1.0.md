# Model evaluation (plan S21)

**Date** 11 November 2026 · **Decision** Jev (`typesafe-ai/jev-1.14.0`), chosen by the user · **Status** tuning open

Aggregates only. No customer text.

## How it was measured

- **Cases:** 1,500 anonymized turns sampled from the October export with `app.evaluation.labels export` (balanced by language, openers and media capped at one in ten). The 746 in the held-out split are scored; the 754 tune turns are for tuning.
- **Labels (silver):**
  - The acceptable message is the template the staff actually sent next. `eval/prepare.py` keeps the Page's reply, and `eval/page_keys.yaml` maps its wording to a message.
  - Media and sensitive turns are labelled "staff required".
  - A free-written staff reply leaves the turn unlabelled, so it is not scored.
  - Held-out labels: 443 with a message, 67 staff required, 236 unlabelled.
  - Silver labels are strict: another template may also have been fine. A fluent reviewer's check of a sample gives the true numbers.
- **Routes:** `app.evaluation.run_eval` runs the real routing code, in evaluation mode, against the 16 client messages: rules alone, rules plus Jev, and rules plus one cheap language model.
- **Settings:**
  - Model input limit 3,000 tokens.
  - Model answers accepted at suitability `high`, which for Jev means a chosen-option probability of at least 0.75.
  - The conversation's language beats the model's.

## Results (held-out, 746 turns)

| | Rules alone | Rules + Jev | Rules + Gemini 2.5 Flash-Lite |
| --- | --- | --- | --- |
| Turns answered automatically | 22.8% | 37.3% | 76.1% |
| Answered and right (overall) | 93.1% | 83.8% | 49.6% |
| Right when the model chose | — | 65.4% | 21.5% |
| Sent when staff were required | 0 | 0 | 0 |
| Wrong language | 0 | 0 | 0 |
| Cost for the run | $0 | $0.027 | $0.054 |
| Model latency, median | — | 0.5 s | 1.5 s |

Estimated live cost with Jev: well under $1 a month at the export's volume.

## Earlier runs and what they changed

1. **Jev through the chat endpoint** was refused (HTTP 400): a decision model needs the Decisions API (design §10.1).
2. **First Jev run:**
   - Results: 35.9% answered, 86.8% right, 15 sends in the wrong language.
   - The input limit (1,500 tokens) cut earlier turns away, because the 16 descriptions alone took about 1,500. The limit is now 3,000.
   - The model's language beat the conversation's, and it called short Sinhala turns English. The conversation's language now wins.
3. **Second Jev run, with clearer descriptions:**
   - No wrong language.
   - "How do I earn with this?", asked again after the opening answer, got the opening answer a second time (17 cases); the staff had offered the link. Both descriptions now say so. Not yet measured.

## Next

- **Tune on the tune split only:**
  - descriptions
  - the suitability cut-off (for example 0.85)
- **Measure on held-out once,** against a target of at least 90% right when the model chooses.
- **A fluent reviewer checks about 100 held-out labels.**
- **Shadow mode (S22) on the real Page** before any live model replies to customers. The temporary test Page runs live with Jev for a demo only.
