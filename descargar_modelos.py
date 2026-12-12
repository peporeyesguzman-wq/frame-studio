"""Install verified detector weights for a source checkout. Not needed in the ZIP."""
from pathlib import Path
import hashlib
import json
import shutil
import urllib.request

ROOT = Path(__file__).resolve().parent


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def main():
    target = ROOT / 'runtime' / 'models'
    target.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((ROOT / 'modelos.json').read_text(encoding='utf-8'))
    for model in manifest['models']:
        destination = target / model['file']
        if not destination.is_file() or digest(destination) != model['sha256']:
            temporary = destination.with_suffix('.download')
            print('Descargando ' + model['file'], flush=True)
            try:
                request = urllib.request.Request(model['url'], headers={'User-Agent': 'FRAME-STUDIO/0.3'})
                with urllib.request.urlopen(request, timeout=180) as response, temporary.open('wb') as output:
                    shutil.copyfileobj(response, output)
                if digest(temporary) != model['sha256']:
                    raise ValueError('SHA-256 incorrecto: ' + model['file'])
                temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)
        for notice in model['notices']:
            shutil.copyfile(ROOT / 'third_party' / notice, target / notice)
        print('Verificado: ' + model['file'], flush=True)


if __name__ == '__main__':
    main()
