# Repository Guidelines

## Project Structure & Module Organization

`app.py` is the Streamlit entry point. Python packages separate responsibilities: `broker/` wraps the read-only Kite CLI, `market_data/` normalizes quotes and builds candles, `strategies/` contains indicators and strategy runners, `risk/` enforces limits, `execution/` simulates paper fills, `backtesting/` runs historical simulations, `database/` persists SQLite data, and `config/` holds settings. Tests live in `tests/`; `data/` is runtime storage and should not be committed.

## Build, Test, and Development Commands

Use a Python virtual environment and install the pinned project requirements:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
streamlit run app.py
```

Run the full test suite with `\.venv\Scripts\python.exe -m unittest discover -s tests -v`. Tests mock CLI calls; `kite doctor` can check local CLI setup during development. No separate build or lint command is configured.

## Coding Style & Naming Conventions

Follow the existing Python style: four spaces, `snake_case` for modules, functions, and variables, `PascalCase` for classes, and uppercase names for constants. Keep modules focused by responsibility, use type annotations where they clarify interfaces, and prefer standard-library `unittest` and `unittest.mock` patterns already used in the repository.

## Testing Guidelines

Add regression tests in `tests/test_core.py` (or a clearly named `test_*.py` module) using `unittest.TestCase` and `test_*` methods. Mock external CLI and time-sensitive inputs so tests stay deterministic. Cover data normalization, persistence, strategy isolation, risk decisions, paper execution, and backtest behavior when changing those areas.

## Commit & Pull Request Guidelines

The checkout has no Git history to establish a commit-message convention. Use a short imperative summary, such as `Add stale quote regression test`. Pull requests should explain the behavior change, list validation performed, link related issues when applicable, and include a screenshot for visible dashboard changes.

## Security & Configuration

Keep credentials, tokens, TOTP codes, and local config files out of source control. Store only local runtime state under `data/`. Broker access must remain read-only and execution paper-only; do not add live order placement or expose secrets in logs.
