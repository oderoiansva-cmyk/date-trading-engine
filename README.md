# D.A.T.E. — Phase 1: Market Discovery

This project uses Deriv's current public Options WebSocket endpoint:

`wss://api.derivws.com/trading/v1/options/ws/public`

It uses public market-data requests only:
- `active_symbols`
- `contracts_for`
- `ticks_history`
- `ticks` (brief subscription for live tick sampling)

No account login, API token, password, proposal, buy, sell, balance, or portfolio request is used.

## Run locally

Python 3.10+ is recommended.

```bash
python -m pip install -r requirements.txt
python market_scanner.py
```

Optional settings:

```bash
python market_scanner.py --history-count 100 --max-symbols 60 --watch-count 3 --live-seconds 8
```

Reports are written to `reports/market_discovery_latest.json` and `.csv`.

## GitHub Actions

Run the workflow manually:
Actions → D.A.T.E. - Phase 1 Market Discovery → Run workflow.

After completion, download the `date-phase1-market-discovery` artifact from the workflow run summary.

## Safety

The public endpoint does not expose account-scoped trading actions. This scanner contains no trading code and requires no secrets.
