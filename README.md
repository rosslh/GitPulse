# GitPulse

Track your pull request activity within a GitHub organization over time.

GitPulse fetches your PR history and generates visualizations showing:

- Number of PRs opened per month
- Lines of code added and removed per month
- Trend lines for activity patterns

## Requirements

- [GitHub CLI](https://cli.github.com/) (`gh`) installed and authenticated
- Python 3.10+
- matplotlib
- pandas

## Installation

```bash
# Clone the repository
git clone https://github.com/yourusername/gitpulse.git
cd gitpulse

# Create a virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install matplotlib pandas
```

## Usage

```bash
# Basic usage - tracks your activity in an organization
python main.py --org <organization_name>

# Specify a different user
python main.py --org <organization_name> --user <username>

# Force refresh all data (ignore cache)
python main.py --org <organization_name> --full-refresh

# Skip fetching line stats (faster)
python main.py --org <organization_name> --skip-stats

# Specify output path for the plot
python main.py --org <organization_name> -o my_activity.png
```

## How It Works

**First run:** Fetches up to 3 years of PR history, broken into 3-month chunks to avoid GitHub API limits.

**Subsequent runs:** Only fetches new activity since the last run, merging with cached data.

Data is stored in `~/.github_activity_tracker/` for incremental updates.

## Example Output

The generated plot shows:

- Bar chart of PRs opened per month
- Bar chart of lines added (green) and removed (red) per month
- 3-month moving average trend lines
- Year separators for easy reading
- Summary statistics

## License

MIT
