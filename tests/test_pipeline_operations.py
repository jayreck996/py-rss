"""Test RSS publishing/deployment operations without network calls or Git pushes."""
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / '.github/scripts'


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


prepare = load('prepare_pages')
deploy = load('deploy_pages')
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

    def test_deployment_preserves_artifact_wait_oidc_and_page_output(self):
        environment = {
            'GITHUB_REPOSITORY': 'owner/py-rss', 'GITHUB_RUN_ID': '12', 'GITHUB_SHA': 'abc123',
            'ARTIFACT_NAME': 'github-pages-1', 'ARTIFACT_ID': '99',
            'ACTIONS_ID_TOKEN_REQUEST_URL': 'https://example.invalid/oidc',
            'ACTIONS_ID_TOKEN_REQUEST_TOKEN': 'test-request-token',
            'GITHUB_OUTPUT': str(self.root / 'outputs'),
        }
        responses = [
            {'total_count': 0}, {'total_count': 1},
            {'id': 'deployment-1', 'page_url': 'https://owner.github.io/py-rss/'},
            {'status': 'queued'}, {'status': 'succeed'},
        ]
        with patch.object(deploy, 'api', side_effect=responses) as api, \
             patch.object(deploy, 'urlopen') as network, patch.object(deploy.time, 'sleep'):
            network.return_value.__enter__.return_value = io.BytesIO(b'{"value":"test-oidc"}')
            deploy.deploy(environment)
        payload = api.call_args_list[2].args[1]
        self.assertEqual(payload, {'artifact_id': 99, 'pages_build_version': 'abc123', 'oidc_token': 'test-oidc'})
        self.assertIn('page_url=https://owner.github.io/py-rss/', (self.root / 'outputs').read_text())

    def test_failed_pages_deployment_stops(self):
        environment = {
            'GITHUB_REPOSITORY': 'owner/py-rss', 'GITHUB_RUN_ID': '1', 'GITHUB_SHA': 'abc',
            'ARTIFACT_NAME': 'artifact', 'ARTIFACT_ID': '1',
            'ACTIONS_ID_TOKEN_REQUEST_URL': 'https://example.invalid/oidc',
            'ACTIONS_ID_TOKEN_REQUEST_TOKEN': 'test-token',
        }
        with patch.object(deploy, 'api', side_effect=[{'total_count': 1}, {'id': '1'}, {'status': 'deployment_failed'}]), \
             patch.object(deploy, 'urlopen') as network:
            network.return_value.__enter__.return_value = io.BytesIO(b'{"value":"test-oidc"}')
            with self.assertRaisesRegex(RuntimeError, 'deployment_failed'):
                deploy.deploy(environment)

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
