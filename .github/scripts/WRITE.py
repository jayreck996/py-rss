#!/usr/bin/env python3
"""Deploy the _site directory to the gh-pages branch of the Pages repository."""
import os
import shutil
import subprocess
import sys
from pathlib import Path


def deploy(environment):
    pages_token = environment['PAGES_TOKEN']
    pages_repo = environment.get('PAGES_REPOSITORY', 'jayreck996/py-rss')
    site_dir = Path(environment.get('SITE_DIR', '_site')).resolve()

    if not site_dir.exists():
        raise RuntimeError(f'Site directory not found: {site_dir}')

    repo_url = f'https://x-access-token:{pages_token}@github.com/{pages_repo}.git'
    deploy_dir = Path('/tmp/gh-pages-deploy')
    if deploy_dir.exists():
        shutil.rmtree(deploy_dir)

    subprocess.run(
        ['git', 'clone', '--branch', 'gh-pages', '--depth', '1', repo_url, str(deploy_dir)],
        check=True, capture_output=True,
    )

    for item in deploy_dir.iterdir():
        if item.name == '.git':
            continue
        shutil.rmtree(item) if item.is_dir() else item.unlink()

    for item in site_dir.iterdir():
        dest = deploy_dir / item.name
        shutil.copytree(item, dest) if item.is_dir() else shutil.copy2(item, dest)

    subprocess.run(['git', '-C', str(deploy_dir), 'config', 'user.email', 'actions@github.com'], check=True)
    subprocess.run(['git', '-C', str(deploy_dir), 'config', 'user.name', 'GitHub Actions'], check=True)
    subprocess.run(['git', '-C', str(deploy_dir), 'add', '-A'], check=True)
    result = subprocess.run(['git', '-C', str(deploy_dir), 'diff', '--cached', '--quiet'])
    if result.returncode == 0:
        print('No changes to deploy.')
        return
    subprocess.run(['git', '-C', str(deploy_dir), 'commit', '-m', 'Deploy Pages'], check=True)
    subprocess.run(['git', '-C', str(deploy_dir), 'push', 'origin', 'gh-pages'], check=True)

    page_url = f'https://{pages_repo.split("/")[0]}.github.io/{pages_repo.split("/")[1]}/'
    print(f'Pages deployed: {page_url}')
    if environment.get('GITHUB_OUTPUT'):
        with open(environment['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
            f.write(f'page_url={page_url}\n')


if __name__ == '__main__':
    deploy(os.environ)
