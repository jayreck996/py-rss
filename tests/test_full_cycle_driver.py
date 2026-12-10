"""RSS lifecycle order, failure boundaries and per-feed configuration are executable."""
import asyncio
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import yaml

SCRIPTS = Path(__file__).resolve().parents[1] / '.github/scripts'
sys.path.insert(0, str(SCRIPTS))
import drive_feeds


class FullCycleTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        previous = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previous)
        scripts = self.root / '.github/scripts'
        scripts.mkdir(parents=True)
        for name in ('test', 'publish', 'prepare', 'deploy', 'validate'):
            extra = 'Path("_site").mkdir(exist_ok=True)\n' if name == 'prepare' else ''
            if name == 'deploy': extra += 'assert os.environ["ARTIFACT_ID"] == "99"\n'
            (scripts / f'{name}.py').write_text('import os\nfrom pathlib import Path\n'+extra+
                'with open(os.environ["EVENTS"], "a") as stream: stream.write(os.environ["STEP_ID"]+"\\n")\n')
        self.lifecycle = {'before': [
            {'id': 'checkout', 'handler': 'checkout', 'repositories': ['xml']},
            {'id': 'test', 'script': '.github/scripts/test.py', 'modes': ['daily']}],
            'after': [
                {'id': 'publish', 'script': '.github/scripts/publish.py', 'modes': ['daily'], 'git_repository': 'xml'},
                {'id': 'prepare', 'script': '.github/scripts/prepare.py'},
                {'id': 'upload', 'handler': 'upload_pages'},
                {'id': 'deploy', 'script': '.github/scripts/deploy.py'},
                {'id': 'validate', 'script': '.github/scripts/validate.py'}]}
        self.events = self.root / 'events'
        self.environment = dict({k: v for k, v in os.environ.items() if k not in ('GITHUB_OUTPUT', 'GITHUB_STEP_SUMMARY')}, EVENTS=str(self.events), TEST_TOKEN='test-only')
        for source in ['openai', 'coinbase']:
            document = {'execution_version': 2, 'config': {
                'repositories': {'xml': {'name': 'owner/XML', 'checkout_path': 'XML', 'token_env': 'TEST_TOKEN'}},
                'pages': {'base_url': 'https://example.invalid/rss', 'optional': False},
                'feeds': {source: {'output': f'XML/{source}/feed.xml', 'pages_name': f'{source}.xml'}}},
                'steps': [{'id': 'step-1', 'handler': 'openai_rss'}, {'id': 'step-2', 'handler': 'generate_rss'}],
                'driver': self.lifecycle}
            path = self.root / f'YML/PY-RSS/{source}/YML.yml'
            path.parent.mkdir(parents=True)
            path.write_text(yaml.safe_dump(document))

    def event(self, name):
        with self.events.open('a') as stream: stream.write(name+'\n')

    def checkout(self, *args):
        (self.root / 'XML').mkdir(exist_ok=True)
        self.event('checkout')

    async def fetch(self, *args):
        self.event('fetch')
        return []

    def upload(self, directory, *args):
        self.assertTrue(directory.is_dir())
        self.event('upload')
        return '99'

    def test_daily_lifecycle_is_ordered_by_individual_feed_yml(self):
        with patch.object(drive_feeds, 'checkout_repository', side_effect=self.checkout), \
             patch.object(drive_feeds, 'fetch_feeds', side_effect=self.fetch), \
             patch.object(drive_feeds, 'upload', side_effect=self.upload):
            drive_feeds.drive(self.root, 'daily', self.environment)
        self.assertEqual(self.events.read_text().splitlines(),
                         ['checkout', 'test', 'fetch', 'publish', 'prepare', 'upload', 'deploy', 'validate'])

    def test_publish_existing_does_not_run_tests_fetch_or_publish(self):
        with patch.object(drive_feeds, 'checkout_repository', side_effect=self.checkout), \
             patch.object(drive_feeds, 'fetch_feeds') as fetch, \
             patch.object(drive_feeds, 'upload', side_effect=self.upload):
            drive_feeds.drive(self.root, 'publish_existing', self.environment)
        fetch.assert_not_called()
        self.assertEqual(self.events.read_text().splitlines(), ['checkout', 'prepare', 'upload', 'deploy', 'validate'])

    def test_conflicting_aggregate_lifecycles_fail_before_any_checkout(self):
        path = self.root / 'YML/PY-RSS/openai/YML.yml'
        doc = yaml.safe_load(path.read_text())
        doc['driver']['after'].reverse()
        path.write_text(yaml.safe_dump(doc))
        with patch.object(drive_feeds, 'checkout_repository') as checkout:
            with self.assertRaisesRegex(ValueError, 'must agree'):
                drive_feeds.drive(self.root, 'daily', self.environment)
        checkout.assert_not_called()

    def test_total_feed_failure_prevents_publishing_and_deployment(self):
        self.environment['GITHUB_STEP_SUMMARY'] = str(self.root / 'summary')
        with patch.object(drive_feeds, 'checkout_repository', side_effect=self.checkout), \
             patch.object(drive_feeds, 'fetch_feeds', side_effect=RuntimeError('all failed')), \
             patch.object(drive_feeds, 'upload') as upload:
            with self.assertRaisesRegex(RuntimeError, 'all failed'):
                drive_feeds.drive(self.root, 'daily', self.environment)
        upload.assert_not_called()
        self.assertEqual(self.events.read_text().splitlines(), ['checkout', 'test'])
        self.assertIn('feeds: failed', (self.root / 'summary').read_text())

    def test_dry_run_has_no_mutations_or_network_operations(self):
        with patch.object(drive_feeds, 'driver_step') as operation:
            drive_feeds.drive(self.root, 'daily', self.environment, dry_run=True)
        operation.assert_not_called()
        self.assertFalse(self.events.exists())

    def test_partial_feed_failure_retains_existing_isolation(self):
        import run_daily
        documents = drive_feeds.load_driver(self.root)[0]
        async def read(source, *args):
            if source == 'COINBASE': raise ValueError('source offline')
        async def write(*args): pass
        with patch.object(run_daily, 'STEP1_REGISTRY', {'openai_rss': read}), \
             patch.object(run_daily, 'STEP2_REGISTRY', {'generate_rss': write}), \
             patch.object(run_daily, 'configured_feed_meta', return_value={}):
            failures = asyncio.run(drive_feeds.fetch_feeds(documents, self.environment))
        self.assertEqual(failures, ['coinbase'])


if __name__ == '__main__':
    unittest.main()
