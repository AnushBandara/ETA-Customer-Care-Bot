# Model evaluation (plan S21)

**Version** 1.1 · **Date** 21 November 2026 · **Decision** Jev (`typesafe-ai/jev-1.14.0`), chosen by the user · **Status** approved (S21 done)

Aggregates only. No customer text.

## How it was measured

- **Cases:** 1,500 anonymized turns sampled from the October export with `app.evaluation.labels export` (balanced by language, openers and media capped at one in ten). The 746 in the held-out split are scored; the 754 tune turns are for tuning.
- **Labels (silver):**
  - The acceptable message is the template the staff actually sent next. `eval/prepare.py` keeps the Page's reply, and `eval/page_keys.yaml` maps its wording to a message.
  - Media and sensitive turns are labelled "staff required".
  - A free-written staff reply leaves the turn unlabelled, so it is not scored.
  - Held-out labels: 443 with a message, 67 staff required, 236 unlabelled.
  - Silver labels are strict: another template may also have been fine. A fluent reviewer's check of a sample gives the true numbers.
  - Since 21 November, `eval/also_right.yaml` adds a few messages that count as right with the staff's: the client's script asks "do you have the link?" before sending it, and staff sometimes skipped that step. Chosen from the tune split only, before the final held-out run (user, 2026-11-21).
- **Routes:** `app.evaluation.run_eval` runs the real routing code, in evaluation mode, against the 16 client messages: rules alone, rules plus Jev, and rules plus one cheap language model.
- **Settings:**
  - Model input limit 3,000 tokens.
  - Model answers accepted at suitability `high`, which for Jev now means a chosen-option probability of at least 0.90 (0.75 before 21 November).
  - The conversation's language beats the model's.

## Final results after tuning (held-out, 746 turns, run 13, 21 November)

Run once, after all tuning on the tune split. Cut-off 0.90, scoring with `eval/also_right.yaml`.

| | Rules + Jev |
| --- | --- |
| Turns answered automatically | 34.6% (258) |
| Answered and right (overall) | 96.2% (227 of 236 scored) |
| Right when the model chose | 94.8% (73 of 77 scored; 88 sent) |
| Sent when staff were required | 0 |
| Wrong language | 0 |
| Cost for the run | $0.028 |
| Model latency, median | 0.5 s |

By language (overall): Sinhala 96.6% right (188 answered of 384), Singlish 94.9% (66 of 287), English 2 of 2 scored. The four wrong model answers chose the minimum deposit or "registered" message where staff explained deposits or games.

The EVAL-03 target of at least 90% right when the model chooses is met on silver labels. A sample of the answers looked fine to the user (below).

## How tuning went (tune split only, 754 turns)

| Run | Change | Model answers | Right when the model chose |
| --- | --- | --- | --- |
| 10 | Baseline, cut-off 0.75 | 111 | 70.5% |
| 11 | Evaluation shows earlier bot replies to the model | 174 | 80.3% |
| 12 | Clearer GAMES_LIST description | 176 | 81.4% |
| 12, rescored | `also_right.yaml` | 176 | 93.8% (at 0.90: 108, 95.7%) |

1. **Evaluation did not match live.** The model never saw earlier bot replies in evaluation, only live, so it repeated the opening answer. Evaluation now stages a Page reply that matches a message as the bot's send.
2. **GAMES_LIST** was chosen for new customers asking "how do I play?" (meaning how to start). Its description now says it is for customers who have the app.
3. **Cut-off 0.90** (user's choice): fewer model answers, more of them right. Every model answer now saves its probability, so a higher cut-off can be scored from one run (a lower one needs a new run: below the cut-off the model's pick is not kept).
4. Evaluation must run from `worker-bg`: the `migrate` container has no internet, so every call failed (run 8).

## Translate first: the translator (S26.1, 21 November)

Checked with the eval key on made-up Sinhala and Singlish lines (no customer data), through the Gateway's chat API with a strict JSON schema:

| Model | Median time (5 calls) | Cost per call (3 short lines) | Notes |
| --- | --- | --- | --- |
| `google/gemini-2.5-flash-lite` | 1.3 s (first call 7.9 s) | $0.00002 | Good translations; kept `<NAME>`; ignored an instruction inside a message |
| `google/gemini-3.1-flash-lite` | 1.5 s | $0.00008 | Same quality |
| `google/gemini-3.5-flash-lite` | 1.5 s | $0.00009 | Same quality, slightly looser wording |

Pinned: `google/gemini-2.5-flash-lite` (cheapest, same quality), price row `gemini-2.5-flash-lite-2026-11` ($0.10 / $0.40 per million tokens). The Gateway reports the cost as `usage.cost`. A first call can be slow, so the 4 s limit with fallback to the original text stays.

## Translate first: with and without translation (S26.5, tune split, 754 turns)

Runs 14 (no translation) and 16 (`--translate`, Gemini 2.5 Flash-Lite), same code, cut-off 0.90, scoring with `also_right.yaml`.

| | Without translation | With translation |
| --- | --- | --- |
| AI answers | 113 | 146 (+29%) |
| Right when the AI chose | 95.8% | 93.3% |
| All automatic answers (rules + AI) | 253, 96.0% right | 286, 94.8% right |
| Sinhala: AI answers, right | 63, 94.5% | 81, 94.3% |
| Singlish: AI answers, right | 43, 100% | 57, 93.0% |
| Sent when staff were required | 0 | 0 |
| Cost for 754 turns | $0.029 | $0.041 |
| Median AI time | 0.5 s | 1.7 s |

Translation lets the AI answer about a third more questions, at a slightly lower rate of right answers that is still above the 90% target. For Sinhala it adds answers at the same quality; for Singlish it adds answers but loses some accuracy. Translation stays off; the user decides per Page and language on the Pages screen, where both numbers now show.

## First results (held-out, 746 turns, 11 November)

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

- **Fluent check:** the user looked at a sample of `eval/data/fluent-check-run13.csv` (100 held-out answers) and found them fine; a full check was not done. Shadow mode (S22) on the real Page gives reviewed numbers.
- **Approved** by the user on 21 November 2026 after looking at a sample of the sheet (not all 100): the model, the 0.90 cut-off, and this report.
- **Careful:** `also_right.yaml` is applied when labels are exported. Re-importing a fresh export overwrites reviewed labels, so after a fluent review edit the CSV instead.
- **Shadow mode (S22) on the real Page** before any live model replies to customers. The temporary test Page runs live with Jev for a demo only.
