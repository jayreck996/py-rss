"""Checkout/publish helpers using tokens supplied by the existing repo bootstrap."""
import base64
import os
from pathlib import Path
import re
import subprocess
import sys


def repository_path(definition, root):
    name = definition.get('name', '')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', name):
        raise ValueError('Repository name must be owner/repository')
    relative = Path(definition.get('checkout_path', ''))
    path = (root / relative).resolve()
    if relative.is_absolute() or '..' in relative.parts or path == root or not path.is_relative_to(root):
        raise ValueError('Checkout must be a directory inside the workspace')
    return path


def git_environment(definition, environment):
    result = dict(environment)
    variable = definition.get('token_env')
    if not isinstance(variable, str) or not environment.get(variable):
        raise ValueError(f'Repository token is missing: {variable or "token_env"}')
    credential = base64.b64encode(('x-access-token:' + environment[variable]).encode()).decode()
    if environment.get('GITHUB_ACTIONS') == 'true':
        print(f'::add-mask::{credential}', file=sys.stderr)
    count = int(result.get('GIT_CONFIG_COUNT', '0'))
    result[f'GIT_CONFIG_KEY_{count}'] = 'http.https://github.com/.extraheader'
    result[f'GIT_CONFIG_VALUE_{count}'] = f'AUTHORIZATION: basic {credential}'
    result['GIT_CONFIG_COUNT'] = str(count + 1)
    result['GIT_TERMINAL_PROMPT'] = '0'
    return result


def checkout_repository(definition, root, environment):
    path = repository_path(definition, root)
    expected = f"https://github.com/{definition['name']}.git"
    if path.exists():
        if not (path / '.git').exists():
            raise ValueError(f'Checkout directory is not a Git repository: {path.name}')
        actual = subprocess.run(['git', '-C', str(path), 'remote', 'get-url', 'origin'],
                                check=True, text=True, capture_output=True).stdout.strip().removesuffix('.git')
        if actual != expected.removesuffix('.git'):
            raise ValueError(f'Existing checkout points at a different repository: {path.name}')
        return path
    subprocess.run(['git', 'clone', '--single-branch', '--branch', definition.get('ref', 'main'),
                    expected, str(path)], check=True, env=git_environment(definition, environment))
    return path
