"""Upload the same tar format as actions/upload-pages-artifact with its official SDK."""
import os
from pathlib import Path
import subprocess
import tempfile


def upload(directory, name, environment):
    for variable in ('ACTIONS_RUNTIME_TOKEN', 'ACTIONS_RESULTS_URL'):
        if not environment.get(variable):
            raise ValueError(f'{variable} is supplied by the repo-local yml-driver action')
    if not directory.is_dir():
        raise ValueError('Pages output directory is missing')
    adapter = Path(__file__).parent / 'pages-artifact/upload.cjs'
    with tempfile.TemporaryDirectory(prefix='rss-pages-') as temporary:
        archive = Path(temporary) / 'artifact.tar'
        subprocess.run(['tar', '--dereference', '--hard-dereference', '--directory', str(directory),
                        '--create', '--file', str(archive), '--exclude=.git', '--exclude=.github', '.'], check=True)
        result = subprocess.run([environment.get('ARTIFACT_NODE', 'node'), str(adapter), str(archive), name],
                                check=True, text=True, capture_output=True, env=environment)
        print(result.stdout, end='')
        for line in result.stdout.splitlines():
            if line.startswith('DRIVER_ARTIFACT_ID='):
                return line.split('=', 1)[1]
    raise RuntimeError('Artifact upload returned no ID')
