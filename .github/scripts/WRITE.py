#!/usr/bin/env python3
"""Deploy the uploaded Pages artifact using the existing GitHub API flow."""
import json
import os
import subprocess
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def api(path, payload=None, token=None):
    command = ['gh', 'api', path]
    if payload is not None:
        command.extend(['--method', 'POST', '--input', '-'])
    env = {**os.environ, 'GH_TOKEN': token} if token else None
    result = subprocess.run(command, input=json.dumps(payload) if payload is not None else None,
                            capture_output=True, text=True, env=env)
    if result.returncode != 0:
        import sys
        print(f'API error for {path}:\n  stdout: {result.stdout[:500]}\n  stderr: {result.stderr[:500]}', file=sys.stderr)
        result.check_returncode()
    return json.loads(result.stdout)


def deploy(environment):
    run_repository = environment['GITHUB_REPOSITORY']
    pages_repository = environment.get('PAGES_REPOSITORY') or run_repository
    pages_token = environment.get('PAGES_TOKEN') or None
    artifact_name = environment['ARTIFACT_NAME']
    for attempt in range(12):
        result = api(f'repos/{run_repository}/actions/runs/{environment["GITHUB_RUN_ID"]}/artifacts?'
                     + urlencode({'name': artifact_name}))
        if result['total_count'] == 1:
            break
        if attempt == 11:
            raise RuntimeError('Pages artifact did not become available')
        time.sleep(5)
    token_request = Request(environment['ACTIONS_ID_TOKEN_REQUEST_URL'], headers={
        'Authorization': f'bearer {environment["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]}'})
    with urlopen(token_request, timeout=30) as response:
        oidc_token = json.load(response)['value']
    deployment = api(f'repos/{pages_repository}/pages/deployments', {
        'artifact_id': int(environment['ARTIFACT_ID']),
        'pages_build_version': environment['GITHUB_SHA'],
        'oidc_token': oidc_token,
    }, token=pages_token)
    if environment.get('GITHUB_OUTPUT'):
        with open(environment['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
            output.write(f'page_url={deployment["page_url"]}\n')
    for attempt in range(24):
        status = api(f'repos/{pages_repository}/pages/deployments/{deployment["id"]}', token=pages_token)['status']
        if status == 'succeed':
            print(f'Pages deployed: {deployment["page_url"]}')
            return
        if status in ('deployment_failed', 'deployment_cancelled', 'deployment_lost'):
            raise RuntimeError(f'Pages deployment reported {status}')
        if attempt < 23:
            time.sleep(5)
    raise RuntimeError(f'Pages deployment timed out: {status}')


if __name__ == '__main__':
    deploy(os.environ)
