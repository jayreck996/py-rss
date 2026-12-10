#!/usr/bin/env python3
"""Build the Pages artifact from configured feeds and record its published files."""
import json
import os
from pathlib import Path
import shutil


def prepare(environment, destination=Path('_site')):
    sources = environment['FEED_SOURCES'].split()
    if not sources:
        raise ValueError('FEED_SOURCES must not be empty')
    optional = set(json.loads(environment.get('OPTIONAL_FEEDS', '[]')))
    files = []
    for source in sources:
        path = Path(environment[f'{source.upper()}_FEED_PATH'])
        name = environment[f'{source.upper()}_PAGES_NAME']
        if Path(name).name != name or not name.endswith('.xml'):
            raise ValueError(f'Invalid Pages filename: {name}')
        if not path.is_file():
            if source in optional:
                continue
            raise FileNotFoundError(f'Missing required feed: {path}')
        files.append((path, name))
    destination.mkdir(parents=True, exist_ok=True)
    names = [name for _, name in files]
    if len(names) != len(set(names)):
        raise ValueError('Feeds must use unique Pages filenames')
    for path, name in files:
        shutil.copyfile(path, destination / name)
    shutil.copyfile('.github/assets/index.html', destination / 'index.html')
    (destination / '.nojekyll').touch()
    (destination / 'feed-manifest.json').write_text(json.dumps(names))
    print(f'Prepared {len(files)} configured feeds for Pages')


if __name__ == '__main__':
    prepare(os.environ)
