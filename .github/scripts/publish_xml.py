#!/usr/bin/env python3
"""Publish every configured feed using the existing conflict-aware Git publisher."""
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess


def main():
    paths = os.environ['FEED_PATHS'].split()
    if not paths:
        raise ValueError('FEED_PATHS must contain at least one feed')
    subprocess.run(['bash', str(Path(__file__).with_suffix('.sh')),
                    f'chore: daily fetch {datetime.now(timezone.utc):%Y-%m-%d}', *paths], check=True)


if __name__ == '__main__':
    main()
