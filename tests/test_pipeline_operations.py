"""Test RSS publishing/deployment operations without network calls or Git pushes."""
import importlib.util
import io
import json
import os
import shutil
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

SCRIPTS = Path(__file__).resolve().parents[1] / '.github/scripts'


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


prepare = load('prepare_pages')
deploy = load('WRITE')
validate = load('validate_pages')
publish = load('publish_xml')


class OperationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.previous = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, self.previous)
        assets = self.root / '.github/assets'
        assets.mkdir(parents=True)
        (assets / 'index.html').write_text('RSS home')
        feed = self.root / 'XML/OPENAI/feed.xml'
        feed.parent.mkdir(parents=True)
        feed.write_text('<rss/>')
        self.environment = {
            'FEED_SOURCES': 'openai binance',
            'OPENAI_FEED_PATH': str(feed), 'OPENAI_PAGES_NAME': 'openai.xml',
            'BINANCE_FEED_PATH': str(self.root / 'missing.xml'), 'BINANCE_PAGES_NAME': 'binance.xml',
            'OPTIONAL_FEEDS': '["binance"]',
        }

    def test_artifact_uses_all_available_configured_feeds(self):
        prepare.prepare(self.environment)
        self.assertEqual((self.root / '_site/openai.xml').read_text(), '<rss/>')
        self.assertEqual(json.loads((self.root / '_site/feed-manifest.json').read_text()), ['openai.xml'])
        self.assertEqual((self.root / '_site/index.html').read_text(), 'RSS home')
        self.assertTrue((self.root / '_site/.nojekyll').exists())

    def test_missing_required_feed_and_filename_traversal_fail(self):
        with self.assertRaises(FileNotFoundError):
            prepare.prepare(dict(self.environment, OPTIONAL_FEEDS='[]'))
        with self.assertRaises(ValueError):
            prepare.prepare(dict(self.environment, OPENAI_PAGES_NAME='../outside.xml'))

    def test_publisher_passes_all_configured_feeds_as_arguments(self):
        environment = {'FEED_PATHS': 'XML/ONE.xml XML/TWO.xml'}
        with patch.dict(os.environ, environment), patch.object(publish.subprocess, 'run') as command:
            publish.main()
        args = command.call_args.args[0]
        self.assertEqual(args[-2:], ['XML/ONE.xml', 'XML/TWO.xml'])
        self.assertTrue(args[1].endswith('publish_xml.sh'))
        self.assertTrue(command.call_args.kwargs['check'])

    def test_deploy_pushes_site_to_gh_pages_and_outputs_url(self):
        site_dir = self.root / '_site'
        site_dir.mkdir()
        (site_dir / 'openai.xml').write_text('<rss/>')
        deploy_dir = Path('/tmp/gh-pages-deploy')
        self.addCleanup(shutil.rmtree, deploy_dir, True)
        output_file = self.root / 'outputs'
        environment = {
            'PAGES_TOKEN': 'test-token',
            'PAGES_REPOSITORY': 'owner/py-rss',
            'SITE_DIR': str(site_dir),
            'GITHUB_OUTPUT': str(output_file),
        }

        all_calls = []

        def fake_run(cmd, **kwargs):
            all_calls.append(list(cmd))
            result = MagicMock()
            result.returncode = 1  # diff → changes detected
            if cmd[1] == 'clone':
                deploy_dir.mkdir(parents=True, exist_ok=True)
                (deploy_dir / '.git').mkdir(exist_ok=True)
            return result

        with patch.object(deploy.subprocess, 'run', side_effect=fake_run):
            deploy.deploy(environment)

        subcmds = [c[1] if c[1] != '-C' else c[3] for c in all_calls]
        self.assertIn('clone', subcmds)
        self.assertIn('commit', subcmds)
        self.assertIn('push', subcmds)
        self.assertIn('page_url=https://owner.github.io/py-rss/', output_file.read_text())

    def test_deploy_skips_commit_when_no_changes(self):
        site_dir = self.root / '_site'
        site_dir.mkdir()
        deploy_dir = Path('/tmp/gh-pages-deploy')
        self.addCleanup(shutil.rmtree, deploy_dir, True)
        environment = {
            'PAGES_TOKEN': 'test-token',
            'PAGES_REPOSITORY': 'owner/py-rss',
            'SITE_DIR': str(site_dir),
        }

        all_calls = []

        def fake_run(cmd, **kwargs):
            all_calls.append(list(cmd))
            result = MagicMock()
            result.returncode = 0  # diff → no changes
            if cmd[1] == 'clone':
                deploy_dir.mkdir(parents=True, exist_ok=True)
                (deploy_dir / '.git').mkdir(exist_ok=True)
            return result

        with patch.object(deploy.subprocess, 'run', side_effect=fake_run):
            deploy.deploy(environment)

        subcmds = [c[1] if c[1] != '-C' else c[3] for c in all_calls]
        self.assertNotIn('commit', subcmds)
        self.assertNotIn('push', subcmds)

    def test_validation_checks_exactly_the_published_manifest(self):
        manifest = self.root / 'manifest.json'
        manifest.write_text('["openai.xml", "another.xml"]')
        with patch.object(validate, 'urlopen') as network:
            network.return_value.__enter__.return_value.status = 200
            validate.validate('https://example.invalid/rss', manifest)
            urls = [call.args[0].full_url for call in network.call_args_list]
        self.assertEqual(urls, ['https://example.invalid/rss/', 'https://example.invalid/rss/openai.xml',
                                'https://example.invalid/rss/another.xml'])
        with patch.object(validate, 'urlopen', side_effect=OSError('offline')):
            with self.assertRaisesRegex(RuntimeError, 'Pages validation failed'):
                validate.validate('https://example.invalid/rss', manifest)


if __name__ == '__main__':
    unittest.main()
