"""teamweb-booker: single CLI entry point.

    python main.py                               # interactive: ask target, then book
    python main.py setup                         # install dependencies, create config.toml
    python main.py book                          # non-interactive (config.toml), wait for run_at
    python main.py book --now --dry-run          # run immediately without reserving
    python main.py courts TMHK Badminton         # list court IDs
"""
import sys

from teamweb_booker.entrypoint import run

if __name__ == "__main__":
    sys.exit(run())
