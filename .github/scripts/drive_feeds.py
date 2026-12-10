#!/usr/bin/env python3
"""Drive a complete RSS cycle from individual feed YML files after repo authentication."""
import argparse
import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from driver_repositories import checkout_repository, git_environment, repository_path
import deploy_pages
from pages_upload import upload
import rss_config

HANDLERS = {'checkout', 'configure_pages', 'upload_pages'}


def load_driver(root):
    documents = {}
    common = None
    base_url = None
    optional = []
    for path in sorted((root / 'YML/PY-RSS').glob('*/YML.yml')):
        document = yaml.safe_load(path.read_text(encoding='utf-8'))
        if document.get('execution_version') != 2:
            raise ValueError(f'{path} needs execution_version: 2 for a full-cycle handoff')
        sources = document['config']['feeds']
        if len(sources) != 1:
            raise ValueError(f'{path} must define one feed')
        source = next(iter(sources))
        if source in documents:
            raise ValueError(f'Duplicate feed: {source}')
        ids = set()
        for step in document.get('steps', []):
            if step.get('id') in ids or step.get('handler') not in rss_config.VALID_STEP1_HANDLERS | rss_config.VALID_STEP2_HANDLERS:
                raise ValueError('Invalid or duplicate feed executor')
            if type(step.get('enabled', True)) is not bool:
                raise ValueError('Feed enabled flags must be booleans')
            ids.add(step.get('id'))
        driver = document.get('driver')
        if not isinstance(driver, dict) or not all(isinstance(driver.get(k), list) for k in ('before', 'after')):
            raise ValueError(f'{path} must declare driver.before and driver.after')
        if common is None:
            common = driver
        elif driver != common:
            raise ValueError('Feed lifecycle operations must agree for one aggregated Pages deployment')
        pages = document['config']['pages']
        if base_url is None:
            base_url = pages['base_url']
        elif pages['base_url'] != base_url:
            raise ValueError('Feeds must deploy to the same Pages site')
        if pages.get('optional', False):
            optional.append(source)
        documents[source] = document
    if not documents:
        raise ValueError('No independent feed configurations were found')
    seen = set()
    for step in [*common['before'], *common['after']]:
        if not isinstance(step.get('id'), str) or step['id'] in seen:
            raise ValueError('Lifecycle step IDs must be unique')
        seen.add(step['id'])
        if ('script' in step) == ('handler' in step):
            raise ValueError('Lifecycle steps need exactly one script or handler')
        if 'handler' in step and step['handler'] not in HANDLERS:
            raise ValueError('Unknown RSS lifecycle handler')
        if 'script' in step:
            path = (root / step['script']).resolve()
            if not path.is_relative_to(root) or path.suffix != '.py' or not path.is_file():
                raise ValueError(f'Invalid lifecycle script: {step["script"]}')
        if type(step.get('enabled', True)) is not bool:
            raise ValueError('Lifecycle enabled flags must be booleans')
        if any(mode not in ('daily', 'publish_existing') for mode in step.get('modes', ['daily', 'publish_existing'])):
            raise ValueError('Unknown RSS lifecycle mode')
        for key in step.get('repositories', []):
            for document in documents.values():
                repository_path(document['config']['repositories'][key], root)
    return documents, deepcopy(common), base_url, optional


async def fetch_feeds(documents, environment):
    import run_daily
    handlers = {**run_daily.STEP1_REGISTRY, **run_daily.STEP2_REGISTRY}
    failures = []
    for source, document in documents.items():
        try:
            meta = run_daily.configured_feed_meta(source)
            for step in document['steps']:
                if not step.get('enabled', True):
                    continue
                name = step['handler']
                if name not in handlers:
                    raise ValueError(f'Unknown feed executor: {name}')
                print(f'[feed {source}] {step["id"]}: {name}', flush=True)
                await handlers[name](source.upper(), meta, run_daily.DATA_DIR / source.upper(), None)
        except Exception as error:
            failures.append(source)
            print(f'[feed {source}] failed: {error}', file=sys.stderr)
    if len(failures) == len(documents):
        raise RuntimeError('Every feed failed')
    if failures:
        print(f'::warning::Failed feeds: {", ".join(failures)}')
    return failures


def driver_step(step, document, root, environment):
    if step.get('handler') == 'checkout':
        for key in step['repositories']:
            checkout_repository(document['config']['repositories'][key], root, environment)
    elif step.get('handler') == 'configure_pages':
        repository = environment['GITHUB_REPOSITORY']
        probe = subprocess.run(['gh', 'api', f'repos/{repository}/pages'], capture_output=True,
                               text=True, env=environment)
        if probe.returncode:
            if '404' not in probe.stderr:
                raise RuntimeError('Could not read the Pages configuration')
            deploy_pages.api(f'repos/{repository}/pages', {'build_type': 'workflow'})
    elif step.get('handler') == 'upload_pages':
        name = f"{step.get('artifact_prefix', 'github-pages')}-{environment.get('GITHUB_RUN_ATTEMPT', '1')}"
        environment['ARTIFACT_ID'] = upload(root / '_site', name, environment)
        environment['ARTIFACT_NAME'] = name
    else:
        child = dict(environment, STEP_ID=step['id'])
        if step.get('git_repository'):
            child = git_environment(document['config']['repositories'][step['git_repository']], child)
        subprocess.run([sys.executable, str(root / step['script'])], cwd=root, env=child, check=True)


def drive(root, mode, environment, dry_run=False):
    documents, lifecycle, base_url, optional = load_driver(root)
    context = dict(environment, BASE_URL=base_url, OPTIONAL_FEEDS=json.dumps(optional))
    context.update({key.upper(): value for key, value in rss_config.load_outputs().items()})
    sample = next(iter(documents.values()))
    results = []
    def run(step):
        if not step.get('enabled', True) or mode not in step.get('modes', ['daily', 'publish_existing']):
            return
        label = step.get('handler') or step['script']
        print(f'[driver] {step["id"]}: {label}', flush=True)
        if not dry_run:
            try:
                driver_step(step, sample, root, context)
                results.append({'id': step['id'], 'status': 'success'})
            except Exception:
                results.append({'id': step['id'], 'status': 'failed'})
                raise
    try:
        for step in lifecycle['before']:
            run(step)
        if mode == 'daily' and not dry_run:
            # Existing feed code uses environment variables, just as before the handoff.
            previous = dict(os.environ)
            try:
                os.environ.update(context)
                try:
                    failures = asyncio.run(fetch_feeds(documents, context))
                except Exception:
                    results.append({'id': 'feeds', 'status': 'failed'})
                    raise
                results.extend({'id': source, 'status': 'failed' if source in failures else 'success'} for source in documents)
            finally:
                os.environ.clear()
                os.environ.update(previous)
        for step in lifecycle['after']:
            run(step)
    finally:
        if context.get('GITHUB_STEP_SUMMARY') and not dry_run:
            with open(context['GITHUB_STEP_SUMMARY'], 'a') as summary:
                summary.write('### RSS YML driver results\n\n' + '\n'.join(f"- {r['id']}: {r['status']}" for r in results) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['daily', 'publish_existing', 'artifact_test'], required=True)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    if args.mode == 'artifact_test':
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / 'index.html').write_text('YML driver artifact protocol test')
            identifier = upload(path, f'driver-smoke-{os.environ.get("GITHUB_RUN_ATTEMPT", "1")}', os.environ)
            print(f'Artifact protocol test passed: {identifier}')
        return
    drive(Path.cwd().resolve(), args.mode, os.environ, args.dry_run)


if __name__ == '__main__':
    main()
