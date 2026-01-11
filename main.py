#!/usr/bin/env python3
"""
GitHub Organization Activity Tracker

Tracks your PR activity within a GitHub organization over time, including:
- Number of PRs opened per week
- Lines of code changed per week

On first run: fetches up to 3 years of history
On subsequent runs: fetches only new activity since last run

Requirements:
- GitHub CLI (gh) installed and authenticated
- Python packages: matplotlib, pandas

Usage:
    python github_activity_tracker.py --org <organization_name> [--user <username>]
"""

import argparse
import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import os

# Check for required packages
try:
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    import pandas as pd
except ImportError as e:
    print(f"Missing required package: {e.name}")
    print("Install with: pip install matplotlib pandas")
    sys.exit(1)


# Configuration
DATA_DIR = Path.home() / ".github_activity_tracker"
HISTORY_YEARS = 3
CHUNK_MONTHS = 3  # Fetch in 3-month chunks to avoid 1000 result limit
MAX_PARALLEL_REQUESTS = 10  # Parallel stats fetches


def ensure_data_dir():
    """Create data directory if it doesn't exist."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def get_data_file(org: str, user: str) -> Path:
    """Get the path to the data file for a specific org/user combination."""
    return DATA_DIR / f"{org}_{user}_activity.json"


def get_state_file(org: str, user: str) -> Path:
    """Get the path to the state file tracking last fetch time."""
    return DATA_DIR / f"{org}_{user}_state.json"


def run_gh_command(args: list) -> dict | list | None:
    """Run a GitHub CLI command and return parsed JSON output."""
    cmd = ["gh"] + args
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, check=True
        )
        if result.stdout.strip():
            return json.loads(result.stdout)
        return None
    except subprocess.CalledProcessError as e:
        print(f"GitHub CLI error: {e.stderr}")
        return None
    except json.JSONDecodeError:
        print(f"Failed to parse JSON from gh output")
        return None


def get_current_user() -> str | None:
    """Get the currently authenticated GitHub user."""
    try:
        result = subprocess.run(
            ["gh", "api", "user", "--jq", ".login"],
            capture_output=True, text=True, check=True
        )
        if result.stdout.strip():
            return result.stdout.strip()
    except subprocess.CalledProcessError:
        pass

    # Fallback: try without --jq
    try:
        result = subprocess.run(
            ["gh", "api", "user"], capture_output=True, text=True, check=True
        )
        data = json.loads(result.stdout)
        return data.get("login")
    except Exception:
        return None


def generate_time_chunks(start_date: datetime, end_date: datetime) -> list[tuple[datetime, datetime]]:
    """Generate time chunks to avoid the 1000 result limit."""
    chunks = []
    current = start_date

    while current < end_date:
        chunk_end = min(current + timedelta(days=CHUNK_MONTHS * 30), end_date)
        chunks.append((current, chunk_end))
        current = chunk_end + timedelta(days=1)

    return chunks


def fetch_prs_for_period(org: str, user: str, start: datetime, end: datetime) -> list[dict]:
    """Fetch PRs for a specific time period."""
    prs = []
    page = 1
    per_page = 100

    start_str = start.strftime("%Y-%m-%d")
    end_str = end.strftime("%Y-%m-%d")

    query = f"org:{org} author:{user} is:pr created:{start_str}..{end_str}"

    while True:
        result = run_gh_command([
            "api", "search/issues",
            "-X", "GET",
            "-f", f"q={query}",
            "-f", f"per_page={per_page}",
            "-f", f"page={page}",
            "-f", "sort=created",
            "-f", "order=desc"
        ])

        if not result or "items" not in result:
            break

        items = result["items"]
        if not items:
            break

        for item in items:
            prs.append({
                "number": item["number"],
                "title": item["title"],
                "created_at": item["created_at"],
                "html_url": item["html_url"],
                "repository_url": item.get("repository_url", ""),
            })

        if len(items) < per_page:
            break

        page += 1

        if page > 10:  # 1000 results max per chunk
            print(f"    Warning: Hit 1000 limit for {start_str} to {end_str}")
            break

    return prs


def fetch_prs(org: str, user: str, since: datetime | None = None) -> list[dict]:
    """
    Fetch PRs authored by user in the organization using time-chunked queries.

    Args:
        org: GitHub organization name
        user: GitHub username
        since: Only fetch PRs created after this date (optional)

    Returns:
        List of PR data dictionaries
    """
    if since:
        start_date = since
    else:
        start_date = datetime.now() - timedelta(days=HISTORY_YEARS * 365)

    end_date = datetime.now()
    chunks = generate_time_chunks(start_date, end_date)

    print(f"Fetching PRs in {len(chunks)} time chunks ({CHUNK_MONTHS}-month windows)...")

    all_prs = []
    for i, (chunk_start, chunk_end) in enumerate(chunks):
        period = f"{chunk_start.strftime('%b %Y')} - {chunk_end.strftime('%b %Y')}"
        print(f"  [{i+1}/{len(chunks)}] {period}...", end=" ", flush=True)

        chunk_prs = fetch_prs_for_period(org, user, chunk_start, chunk_end)
        print(f"found {len(chunk_prs)} PRs")
        all_prs.extend(chunk_prs)

    print(f"Total PRs found: {len(all_prs)}")
    return all_prs


def fetch_pr_stats(pr: dict) -> dict:
    """
    Fetch detailed stats (lines added/removed) for a single PR.

    Args:
        pr: PR data dictionary with repository_url and number

    Returns:
        PR data enriched with additions and deletions
    """
    # Extract owner/repo from repository_url
    # Format: https://api.github.com/repos/owner/repo
    repo_url = pr.get("repository_url", "")
    if not repo_url:
        # Try to extract from html_url
        # Format: https://github.com/owner/repo/pull/123
        html_url = pr.get("html_url", "")
        if "/pull/" in html_url:
            parts = html_url.replace("https://github.com/", "").split("/pull/")[0]
            owner_repo = parts
        else:
            return {**pr, "additions": 0, "deletions": 0}
    else:
        owner_repo = repo_url.replace("https://api.github.com/repos/", "")

    # Fetch PR details
    result = run_gh_command([
        "api", f"repos/{owner_repo}/pulls/{pr['number']}"
    ])

    if result and isinstance(result, dict):
        return {
            **pr,
            "additions": result.get("additions", 0),
            "deletions": result.get("deletions", 0),
        }

    return {**pr, "additions": 0, "deletions": 0}


def fetch_all_pr_stats(prs: list[dict]) -> list[dict]:
    """Fetch stats for all PRs in parallel."""
    enriched = []
    total = len(prs)
    completed = 0

    print(f"Fetching line stats for {total} PRs ({MAX_PARALLEL_REQUESTS} parallel requests)...")

    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_REQUESTS) as executor:
        futures = {executor.submit(fetch_pr_stats, pr): pr for pr in prs}

        for future in as_completed(futures):
            completed += 1
            if completed % 50 == 0 or completed == total:
                print(f"  Progress: {completed}/{total} ({100*completed//total}%)")

            try:
                enriched.append(future.result())
            except Exception as e:
                # On error, keep original PR without stats
                enriched.append({**futures[future], "additions": 0, "deletions": 0})

    return enriched


def load_existing_data(org: str, user: str) -> list[dict]:
    """Load existing PR data from disk."""
    data_file = get_data_file(org, user)
    if data_file.exists():
        with open(data_file) as f:
            return json.load(f)
    return []


def save_data(org: str, user: str, prs: list[dict]):
    """Save PR data to disk."""
    data_file = get_data_file(org, user)
    with open(data_file, "w") as f:
        json.dump(prs, f, indent=2)
    print(f"Data saved to {data_file}")


def load_state(org: str, user: str) -> dict:
    """Load state (last fetch time) from disk."""
    state_file = get_state_file(org, user)
    if state_file.exists():
        with open(state_file) as f:
            return json.load(f)
    return {}


def save_state(org: str, user: str, state: dict):
    """Save state to disk."""
    state_file = get_state_file(org, user)
    with open(state_file, "w") as f:
        json.dump(state, f, indent=2)


def merge_pr_data(existing: list[dict], new: list[dict]) -> list[dict]:
    """Merge new PR data with existing, avoiding duplicates."""
    # Create a set of existing PR identifiers
    existing_ids = {(pr.get("html_url"), pr.get("number")) for pr in existing}

    merged = existing.copy()
    for pr in new:
        pr_id = (pr.get("html_url"), pr.get("number"))
        if pr_id not in existing_ids:
            merged.append(pr)

    # Sort by created_at
    merged.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return merged


def aggregate_by_month(prs: list[dict]) -> pd.DataFrame:
    """
    Aggregate PR data by month.

    Returns DataFrame with columns: month, pr_count, additions, deletions, total_changes
    """
    monthly_data = defaultdict(lambda: {"pr_count": 0, "additions": 0, "deletions": 0})

    for pr in prs:
        created_at = pr.get("created_at", "")
        if not created_at:
            continue

        # Parse the date and get the start of the month
        try:
            dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
            month_key = dt.strftime("%Y-%m-01")
        except ValueError:
            continue

        monthly_data[month_key]["pr_count"] += 1
        monthly_data[month_key]["additions"] += pr.get("additions", 0)
        monthly_data[month_key]["deletions"] += pr.get("deletions", 0)

    # Convert to DataFrame
    rows = []
    for month, data in sorted(monthly_data.items()):
        rows.append({
            "month": datetime.strptime(month, "%Y-%m-%d"),
            "pr_count": data["pr_count"],
            "additions": data["additions"],
            "deletions": data["deletions"],
            "total_changes": data["additions"] + data["deletions"],
        })

    return pd.DataFrame(rows)


def plot_activity(df: pd.DataFrame, org: str, user: str, output_path: Path):
    """Generate and save activity plots."""
    if df.empty:
        print("No data to plot")
        return

    fig, axes = plt.subplots(2, 1, figsize=(14, 10))
    fig.suptitle(f"GitHub Activity for {user} in {org}", fontsize=14, fontweight="bold")

    # Determine current month for reduced opacity
    current_month = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    is_current = df["month"] >= current_month

    # Plot 1: PRs per month
    ax1 = axes[0]
    # Plot past months
    past_mask = ~is_current
    if past_mask.any():
        ax1.bar(df.loc[past_mask, "month"], df.loc[past_mask, "pr_count"],
                width=20, color="#2da44e", alpha=0.8, label="PRs Opened")
    # Plot current month with reduced opacity
    if is_current.any():
        ax1.bar(df.loc[is_current, "month"], df.loc[is_current, "pr_count"],
                width=20, color="#2da44e", alpha=0.3, label="Current month (partial)")

    ax1.set_ylabel("PRs Opened", fontsize=11)
    ax1.set_title("Pull Requests per Month", fontsize=12)
    ax1.grid(axis="y", alpha=0.3)

    # Add trend line for PRs
    if len(df) > 3:
        z = pd.Series(df["pr_count"]).rolling(window=3, min_periods=1).mean()
        ax1.plot(df["month"], z, color="#cf222e", linewidth=2, label="3-month moving avg")

    ax1.legend(loc="upper left")

    # Plot 2: Lines changed per month
    ax2 = axes[1]
    # Plot past months
    if past_mask.any():
        ax2.bar(df.loc[past_mask, "month"], df.loc[past_mask, "additions"],
                width=20, color="#2da44e", alpha=0.7, label="Additions")
        ax2.bar(df.loc[past_mask, "month"], -df.loc[past_mask, "deletions"],
                width=20, color="#cf222e", alpha=0.7, label="Deletions")
    # Plot current month with reduced opacity
    if is_current.any():
        ax2.bar(df.loc[is_current, "month"], df.loc[is_current, "additions"],
                width=20, color="#2da44e", alpha=0.25)
        ax2.bar(df.loc[is_current, "month"], -df.loc[is_current, "deletions"],
                width=20, color="#cf222e", alpha=0.25)

    ax2.axhline(y=0, color="black", linewidth=0.5)
    ax2.set_ylabel("Lines of Code", fontsize=11)
    ax2.set_xlabel("Month", fontsize=11)
    ax2.set_title("Lines of Code Changed per Month", fontsize=12)
    ax2.grid(axis="y", alpha=0.3)

    # Add trend line for LOC (net changes)
    if len(df) > 3:
        net_changes = df["additions"] - df["deletions"]
        z_loc = net_changes.rolling(window=3, min_periods=1).mean()
        ax2.plot(df["month"], z_loc, color="#0969da", linewidth=2, label="3-month moving avg (net)")

    ax2.legend(loc="upper left")

    # Format both axes
    for ax in axes:
        # Show every month on x-axis
        ax.xaxis.set_major_locator(mdates.MonthLocator(interval=1))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%b '%y"))
        plt.setp(ax.xaxis.get_majorticklabels(), rotation=45, ha="right", fontsize=8)

        # Format y-axis with comma separators
        ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, p: f'{x:,.0f}'))

        # Add vertical lines BEFORE January (at Dec 15 to appear between Dec and Jan bars)
        min_year = df["month"].min().year
        max_year = df["month"].max().year
        for year in range(min_year + 1, max_year + 2):
            # Position line at Dec 15 of previous year (visually between Dec and Jan)
            line_pos = datetime(year - 1, 12, 15)
            if df["month"].min() - timedelta(days=15) <= line_pos <= df["month"].max() + timedelta(days=15):
                ax.axvline(x=line_pos, color="#666666", linewidth=1.5, linestyle="--", alpha=0.7)
                # Add year label
                label_pos = datetime(year, 1, 15)
                ax.text(label_pos, ax.get_ylim()[1] * 0.95, str(year),
                       fontsize=10, fontweight="bold", color="#666666",
                       ha="left", va="top")

    # Add summary statistics
    total_prs = df["pr_count"].sum()
    total_additions = df["additions"].sum()
    total_deletions = df["deletions"].sum()
    date_range = f"{df['month'].min().strftime('%b %Y')} - {df['month'].max().strftime('%b %Y')}"

    stats_text = (
        f"Period: {date_range}\n"
        f"Total PRs: {total_prs:,}\n"
        f"Total Lines: +{total_additions:,} / -{total_deletions:,}"
    )
    fig.text(0.98, 0.98, stats_text, transform=fig.transFigure, fontsize=10,
             verticalalignment="top", horizontalalignment="right",
             bbox=dict(boxstyle="round", facecolor="wheat", alpha=0.5))

    plt.tight_layout()
    plt.savefig(output_path, dpi=150, bbox_inches="tight")
    print(f"Plot saved to {output_path}")

    # Also display if running interactively
    plt.show()


def main():
    parser = argparse.ArgumentParser(
        description="Track your GitHub activity within an organization",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    # First run - fetches 3 years of history
    python github_activity_tracker.py --org mycompany

    # Subsequent runs - only fetches new activity
    python github_activity_tracker.py --org mycompany

    # Specify a different user
    python github_activity_tracker.py --org mycompany --user octocat

    # Force refresh all data
    python github_activity_tracker.py --org mycompany --full-refresh

    # Skip fetching line stats (faster)
    python github_activity_tracker.py --org mycompany --skip-stats
        """
    )
    parser.add_argument("--org", required=True, help="GitHub organization name")
    parser.add_argument("--user", help="GitHub username (default: authenticated user)")
    parser.add_argument("--full-refresh", action="store_true",
                        help="Ignore cached data and fetch everything")
    parser.add_argument("--skip-stats", action="store_true",
                        help="Skip fetching line-of-code stats (faster)")
    parser.add_argument("--output", "-o", type=Path, default=None,
                        help="Output path for the plot (default: ./github_activity.png)")

    args = parser.parse_args()

    ensure_data_dir()

    # Get username
    user = args.user
    if not user:
        print("Detecting authenticated user...")
        user = get_current_user()
        if not user:
            print("Error: Could not determine GitHub user. Please specify --user")
            sys.exit(1)
        print(f"Using authenticated user: {user}")

    # Determine if this is an incremental fetch
    state = load_state(args.org, user)
    existing_data = load_existing_data(args.org, user)

    if args.full_refresh:
        print("Full refresh requested - fetching all data")
        since = None
        existing_data = []
    elif state.get("last_fetch"):
        since = datetime.fromisoformat(state["last_fetch"])
        print(f"Incremental fetch - getting PRs since {since.strftime('%Y-%m-%d')}")
    else:
        print(f"First run - fetching {HISTORY_YEARS} years of history")
        since = None

    # Fetch PRs
    new_prs = fetch_prs(args.org, user, since)

    # Fetch detailed stats for new PRs
    if not args.skip_stats and new_prs:
        new_prs = fetch_all_pr_stats(new_prs)

    # Merge with existing data
    all_prs = merge_pr_data(existing_data, new_prs)
    print(f"\nTotal PRs in dataset: {len(all_prs)}")

    # Save data and state
    save_data(args.org, user, all_prs)
    save_state(args.org, user, {"last_fetch": datetime.now().isoformat()})

    # Generate plot
    df = aggregate_by_month(all_prs)
    output_path = args.output or Path(f"github_activity_{args.org}_{user}.png")
    plot_activity(df, args.org, user, output_path)

    # Print summary
    print("\n" + "=" * 50)
    print("SUMMARY")
    print("=" * 50)
    if not df.empty:
        print(f"Date range: {df['month'].min().strftime('%Y-%m-%d')} to {df['month'].max().strftime('%Y-%m-%d')}")
        print(f"Total PRs: {df['pr_count'].sum():,}")
        print(f"Total additions: {df['additions'].sum():,} lines")
        print(f"Total deletions: {df['deletions'].sum():,} lines")
        print(f"Average PRs/month: {df['pr_count'].mean():.1f}")
    else:
        print("No PRs found for the specified criteria")


if __name__ == "__main__":
    main()
