# tfcost Developer README

This guide is for developers working on `tfcost`.

For end-user CLI usage, see [README.md](README.md).

## Project Structure

```text
tfcost/
├── tfcost/
│   ├── cli.py              # Typer CLI entry point
│   ├── config.py           # Settings, paths, disclaimer
│   ├── parser/             # HCL parsing and variable/module resolution
│   ├── pricing/            # AWS pricing engines and cache integration
│   ├── savings/            # RI / savings option calculations
│   ├── security/           # Security checks and YAML rules
│   ├── compliance/         # CIS, SOC2, GDPR mappings
│   ├── suggestions/        # Optimisation suggestions
│   ├── output/             # Terminal, JSON, HTML renderers
│   ├── db/                 # SQLite cache and SQLAlchemy models
│   └── licence/            # Tier-based feature gates
├── tests/
│   ├── fixtures/
│   ├── test_parser/
│   ├── test_pricing/
│   ├── test_security/
│   ├── test_compliance/
│   └── test_reports.py
├── pyproject.toml
└── README.md
```

## Setup

```cmd
python -m venv .venv
.\.venv\Scripts\activate
pip install -e .[dev]
```

If your shell has trouble with extras on Windows CMD:

```cmd
pip install -e .
pip install pytest pytest-cov pytest-httpx ruff mypy pyinstaller
```

## Running From Source

```cmd
.\.venv\Scripts\python.exe -m tfcost.cli analyse infra-1
.\.venv\Scripts\python.exe -m tfcost.cli analyse infra-1 --detailed
.\.venv\Scripts\python.exe -m tfcost.cli analyse infra-1 --output html
```

## Tests

Run everything:

```cmd
.\.venv\Scripts\python.exe -m pytest tests
```

Run by area:

```cmd
.\.venv\Scripts\python.exe -m pytest tests\test_parser
.\.venv\Scripts\python.exe -m pytest tests\test_pricing
.\.venv\Scripts\python.exe -m pytest tests\test_security
.\.venv\Scripts\python.exe -m pytest tests\test_compliance
.\.venv\Scripts\python.exe -m pytest tests\test_reports.py
```

Coverage:

```cmd
.\.venv\Scripts\python.exe -m pytest tests --cov=tfcost --cov-report=term-missing
```

## Pricing Cache

The SQLite cache defaults to:

```text
C:\Users\<user>\.tfcost\tfcost.db
```

The path is controlled by:

```python
TFCOST_DB_PATH
```

Clear the cache:

```cmd
.\.venv\Scripts\python.exe -m tfcost.cli update-db
```

## Licence Tiers

Current tiers are configured in:

```text
tfcost/licence/gate.py
```

Development tier can be changed with:

```cmd
set TFCOST_TIER=sme
```

Current tiers:

- `free`
- `sme`
- `mid`

Important: `TFCOST_TIER` is suitable for development only. For paid releases, use a real licence key flow, such as online validation or signed offline licence files.

## Build Windows EXE

Create a wrapper if it does not exist:

```python
# scripts/tfcost_entry.py
from tfcost.cli import app

if __name__ == "__main__":
    app()
```

Install PyInstaller:

```cmd
.\.venv\Scripts\python.exe -m pip install pyinstaller
```

Build:

```cmd
.\.venv\Scripts\pyinstaller.exe --onefile --name tfcost --collect-data hcl2 --collect-data tfcost scripts\tfcost_entry.py
```

Output:

```text
dist\tfcost.exe
```

Smoke test:

```cmd
dist\tfcost.exe version
dist\tfcost.exe analyse infra-1
dist\tfcost.exe analyse infra-1 --detailed
dist\tfcost.exe analyse infra-1 --output html
```

## GitHub CI/CD Recommendation

Use a private GitHub repository initially.

Recommended pipeline steps:

```text
1. checkout
2. setup-python
3. pip install -e .[dev]
4. python -m pytest tests
5. pyinstaller --onefile --name tfcost --collect-data hcl2 --collect-data tfcost scripts/tfcost_entry.py
6. upload dist/tfcost.exe as an artifact
```

Build per OS. A Windows `.exe` will not run on Linux or macOS. For cross-platform releases, create separate artifacts:

- Windows: `tfcost.exe`
- Linux: `tfcost`
- macOS: `tfcost`

## Suggested Git Ignore

Do not commit:

```text
.venv/
__pycache__/
.pytest_cache/
dist/
build/
*.spec
reports/
*.html
.env
```

## Release Checklist

```text
1. Run tests
2. Build executable
3. Smoke test executable
4. Update README files if CLI changed
5. Commit and push
6. Create GitHub Release
7. Attach OS-specific artifact
```
