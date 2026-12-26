"""Original Git bytes for historical migration tests, never current-code aliases."""
from pathlib import Path
import hashlib,json,types

ROOT=Path(__file__).parent/'fixtures/recipe-protocol-history-v1'
MANIFESTS={'af0a83df':'e32a1c9bab1c5a643f7e9fe19830869d89e2cfc9e1037bd65e24b4e0b532fd4e',
    'f43bf313':'e40b54e106f140955bdf76af70ecea0134803bda7f62f44d72f5d55b44697142'}

def manifest(revision):
    raw=(ROOT/(revision+'.json')).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=MANIFESTS[revision]:
        raise AssertionError('original Git protocol manifest changed')
    return json.loads(raw)

def historical(revision):
    saved=manifest(revision)
    path=ROOT/(revision+'-recipe_preparation_schedule.py.txt')
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=saved['files']['recipe_preparation_schedule.py']:
        raise AssertionError('original historical recipe reader bytes changed')
    module=types.ModuleType('original_recipe_'+revision);module.__file__=str(path)
    exec(compile(raw,str(path),'exec'),module.__dict__)
    return module,dict(schema=1,kind='pso-scheduling-protocols',files=saved['files'])

def original_source(revision,name):
    saved=manifest(revision)
    path=ROOT/(revision+'-'+name+'.txt');raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=saved['files'][name]:
        raise AssertionError('original historical compilation source bytes changed')
    return raw.decode()
