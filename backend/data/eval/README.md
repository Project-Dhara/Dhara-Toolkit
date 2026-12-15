# NIC calibration / eval

## Gold set

[`NIC_Calibration_400.csv`](NIC_Calibration_400.csv) — labelled inputs for NIC matching (not NCO).

## Runner

Prefer running **inside the backend container** (has deps + DB network):

```bash
# from repo root, with make dev up
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec backend \
  python -m scripts.run_nic_calibration \
  --input data/eval/NIC_Calibration_400.csv \
  --standard nic_2025 \
  --run-id hybrid_v2
```

Smoke test (3–20 rows):

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec backend \
  python -m scripts.run_nic_calibration --limit 20 --run-id smoke
```

Host `backend/` venv also works if `DATABASE_URL` points at Postgres and deps are installed.

Outputs under `data/eval/runs/{run_id}/`:

| File | Contents |
|------|----------|
| `eval_summary_{run_id}.csv` | One row per input: outcomes, primary, gold@k |
| `eval_candidates_{run_id}.csv` | One row per suggestion (full list) |
| `eval_{run_id}.jsonl` | Nested record + `top_k_candidates` |
| `eval_metrics_{run_id}.json` | Confusion matrix + accuracy headline |

`--standard` accepts only `nic_2025` or `nic_2008` (NCO refused).
