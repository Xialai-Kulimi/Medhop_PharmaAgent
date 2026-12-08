"""Exercise GraphRAG's child environment and settings without loading a model."""
import json
import os
from pathlib import Path
from string import Template
import subprocess
import sys
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agent_service


def probe():
    root = Path(sys.argv[sys.argv.index('--root') + 1])
    settings = yaml.safe_load((root / 'settings.yaml').read_text())
    scope = {}
    for kind in ('completion', 'embedding'):
        model = settings[kind + '_models']['default_' + kind + '_model']
        scope[kind] = [Template(model[k]).substitute(os.environ) for k in ('api_base', 'model', 'api_key')]
    scope['response_type'] = sys.argv[sys.argv.index('--response-type') + 1]
    Path(os.environ['MEDLINK_RESULT_FILE']).write_text(json.dumps({'scope':scope}))


class WorkerEnvironmentTest(unittest.TestCase):
    def test_child_settings(self):
        popen = subprocess.Popen

        def start_probe(command, **kwargs):
            self.assertEqual(Path(command[1]), ROOT / 'vendor/medhop/medhop_query.py')
            return popen([command[0], __file__, '--probe', *command[2:]], **kwargs)

        local = 'http://127.0.0.1:13305/api/v1'
        qwen, gemma = 'qwen3-it-4b-FLM', 'embed-gemma-300m-FLM'
        base = {'MEDHOP_PYTHON':sys.executable, 'MODEL':'agent-model'}
        cases = [
            ({}, [local, qwen, 'local-only'], [local, gemma, 'local-only']),
            ({'MODEL_URL':'http://main/v1', 'MODEL_API_KEY':'main-key'},
             ['http://main/v1', qwen, 'main-key'], ['http://main/v1', gemma, 'main-key']),
            ({'MODEL_URL':'http://main/v1', 'MEDHOP_MODEL_URL':'http://worker/v1'},
             ['http://worker/v1', qwen, 'local-only'], ['http://worker/v1', gemma, 'local-only']),
            ({'MODEL_URL':'http://main/v1', 'MODEL_API_KEY':'main-key', 'MEDHOP_API_KEY':'worker-key',
              'MEDHOP_MODEL_URL':'http://worker/v1', 'MEDHOP_COMPLETION_MODEL':'ornith',
              'MEDHOP_EMBED_URL':'http://embed/v1', 'MEDHOP_EMBED_MODEL':'embed'},
             ['http://worker/v1', 'ornith', 'worker-key'], ['http://embed/v1', 'embed', 'worker-key']),
        ]
        for env, completion, embedding in cases:
            with self.subTest(env=env), patch.dict(os.environ, {**base, **env}, clear=True):
                with patch.object(agent_service.subprocess, 'Popen', side_effect=start_probe):
                    result = agent_service.graphrag('測試')
                self.assertEqual(result['status'], 'completed', result)
                self.assertEqual(result['scope'], {'completion':completion, 'embedding':embedding,
                                                   'response_type':agent_service.RESPONSE_TYPE})


if __name__ == '__main__':
    if '--probe' in sys.argv:
        probe()
    else:
        unittest.main()
