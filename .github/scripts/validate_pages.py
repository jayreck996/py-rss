#!/usr/bin/env python3
"""Check the home page and every feed included in this deployment."""
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen


def validate(base_url, manifest=Path('_site/feed-manifest.json')):
    files = json.loads(manifest.read_text())
    failures = []
    for name in ['', *files]:
        url = base_url.rstrip('/') + '/' + name
        try:
            with urlopen(Request(url, headers={'User-Agent': 'py-rss-pages-check'}), timeout=30) as response:
                if response.status != 200:
                    raise RuntimeError(f'HTTP {response.status}')
            print(f'OK {url}')
        except Exception as error:
            failures.append(f'{url}: {error}')
    if failures:
        raise RuntimeError('Pages validation failed: ' + '; '.join(failures))


if __name__ == '__main__':
    validate(os.environ['BASE_URL'])
