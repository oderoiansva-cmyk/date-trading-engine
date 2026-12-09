import csv
import gzip
import json
import os
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ARCHIVE_ROOT = Path(
    os.environ.get("DATE_TICK_ARCHIVE_ROOT", "../archive/tick_data")
).resolve()

GIT_ROOT = Path(
    os.environ.get("DATE_TICK_GIT_ROOT", str(ARCHIVE_ROOT.parent))
).resolve()

REPORT_DIR = Path("reports")
JSON_REPORT = REPORT_DIR / "tick_archive_storage_latest.json"
CSV_REPORT = REPORT_DIR / "tick_archive_storage_projection_latest.csv"

EXPECTED_SYMBOLS = {
    "1HZ25V", "1HZ50V", "1HZ75V", "1HZ90V",
    "BOOM300N", "JD100", "JD75", "RDBEAR", "R_25", "R_50",
}

PROJECTION_DAYS = [30, 60, 90, 180]
RECOMMENDED_REPOSITORY_LIMIT = 1_000_000_000
STRONG_RECOMMENDED_LIMIT = 5_000_000_000


def run_git(*args):
    result = subprocess.run(
        ["git", "-C", str(GIT_ROOT), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def directory_size(path):
    total = 0
    if not path.exists():
        return total

    for item in path.rglob("*"):
        if item.is_file():
            try:
                total += item.stat().st_size
            except OSError:
                pass

    return total


def format_bytes(value):
    value = float(value)
    units = ["B", "KB", "MB", "GB", "TB"]

    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.2f} {unit}"
        value /= 1024

    return f"{value:.2f} TB"


def main():
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    report = {
        "engine": "D.A.T.E. Tick Archive Storage Audit",
        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "archive_root": str(ARCHIVE_ROOT),
        "git_root": str(GIT_ROOT),
        "read_only": True,
        "authenticated": False,
        "trading_enabled": False,
        "errors": [],
        "warnings": [],
    }

    if not ARCHIVE_ROOT.exists():
        raise FileNotFoundError(
            f"Tick archive directory not found: {ARCHIVE_ROOT}"
        )

    batch_files = sorted(
        ARCHIVE_ROOT.glob("*/ticks_*.csv.gz")
    )

    if not batch_files:
        raise RuntimeError("No compressed tick archive batches found.")

    symbol_counts = Counter()
    total_records = 0
    invalid_rows = 0
    min_epoch = None
    max_epoch = None
    compressed_bytes = 0

    for batch in batch_files:
        compressed_bytes += batch.stat().st_size

        try:
            with gzip.open(
                batch,
                "rt",
                encoding="utf-8",
                newline=""
            ) as file:
                reader = csv.DictReader(file)

                if reader.fieldnames != [
                    "symbol", "epoch", "price"
                ]:
                    raise ValueError(
                        f"Unexpected CSV header in {batch.name}"
                    )

                for row in reader:
                    try:
                        symbol = row["symbol"]
                        epoch = int(row["epoch"])
                        price = float(row["price"])

                        if (
                            symbol not in EXPECTED_SYMBOLS
                            or epoch <= 0
                            or price <= 0
                        ):
                            raise ValueError("Invalid tick row")

                        symbol_counts[symbol] += 1
                        total_records += 1

                        min_epoch = (
                            epoch if min_epoch is None
                            else min(min_epoch, epoch)
                        )
                        max_epoch = (
                            epoch if max_epoch is None
                            else max(max_epoch, epoch)
                        )

                    except (ValueError, TypeError, KeyError):
                        invalid_rows += 1

        except Exception as error:
            report["errors"].append({
                "file": batch.name,
                "error": str(error),
            })

    if total_records == 0 or min_epoch is None or max_epoch is None:
        raise RuntimeError("No valid tick records were found.")

    elapsed_seconds = max(1, max_epoch - min_epoch + 1)
    elapsed_days = elapsed_seconds / 86400

    bytes_per_day = compressed_bytes / elapsed_days

    git_dir_text = run_git("rev-parse", "--git-dir")
    git_dir = Path(git_dir_text)

    if not git_dir.is_absolute():
        git_dir = (GIT_ROOT / git_dir).resolve()

    git_directory_bytes = directory_size(git_dir)
    commit_count = int(run_git("rev-list", "--count", "HEAD"))

    missing_symbols = sorted(
        EXPECTED_SYMBOLS - set(symbol_counts)
    )

    if invalid_rows:
        report["warnings"].append(
            f"{invalid_rows} invalid rows were excluded from sizing."
        )

    if missing_symbols:
        report["warnings"].append(
            "Some expected symbols have no valid records."
        )

    projections = []

    for days in PROJECTION_DAYS:
        projected_archive = bytes_per_day * days
        projected_git = git_directory_bytes + projected_archive

        projections.append({
            "days": days,
            "projected_archive_bytes": int(projected_archive),
            "projected_archive": format_bytes(projected_archive),
            "projected_git_bytes": int(projected_git),
            "projected_git_size": format_bytes(projected_git),
            "exceeds_1gb_recommendation": (
                projected_git > RECOMMENDED_REPOSITORY_LIMIT
            ),
            "exceeds_5gb_strong_recommendation": (
                projected_git > STRONG_RECOMMENDED_LIMIT
            ),
        })

    report.update({
        "status": (
            "REVIEW_REQUIRED"
            if report["errors"] or invalid_rows or missing_symbols
            else "PASS"
        ),
        "expected_symbols": len(EXPECTED_SYMBOLS),
        "symbols_with_data": len(symbol_counts),
        "missing_symbols": missing_symbols,
        "batch_files": len(batch_files),
        "total_records": total_records,
        "invalid_rows": invalid_rows,
        "archive_compressed_bytes": compressed_bytes,
        "archive_compressed_size": format_bytes(compressed_bytes),
        "first_tick_utc": datetime.fromtimestamp(
            min_epoch, timezone.utc
        ).isoformat(),
        "last_tick_utc": datetime.fromtimestamp(
            max_epoch, timezone.utc
        ).isoformat(),
        "observed_elapsed_days": round(elapsed_days, 6),
        "estimated_compressed_bytes_per_day": int(bytes_per_day),
        "estimated_compressed_size_per_day": format_bytes(
            bytes_per_day
        ),
        "git_directory_bytes": git_directory_bytes,
        "git_directory_size": format_bytes(git_directory_bytes),
        "branch_commit_count": commit_count,
        "projections": projections,
        "symbol_record_counts": dict(sorted(symbol_counts.items())),
        "repository_size_guidance": {
            "recommended_maximum_bytes": RECOMMENDED_REPOSITORY_LIMIT,
            "strongly_recommended_maximum_bytes": STRONG_RECOMMENDED_LIMIT,
            "note": (
                "Projections are estimates based on the observed archive "
                "rate. Actual Git growth can differ."
            ),
        },
    })

    with open(JSON_REPORT, "w", encoding="utf-8") as file:
        json.dump(report, file, indent=2, allow_nan=False)

    with open(CSV_REPORT, "w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=[
                "days",
                "projected_archive_bytes",
                "projected_archive",
                "projected_git_bytes",
                "projected_git_size",
                "exceeds_1gb_recommendation",
                "exceeds_5gb_strong_recommendation",
            ],
        )
        writer.writeheader()
        writer.writerows(projections)

    print("D.A.T.E. TICK ARCHIVE STORAGE AUDIT")
    print(json.dumps(report, indent=2))

    if report["status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
