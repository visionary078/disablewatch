"""Measure the actual local API against fixed images; never prints credentials."""
import argparse
import json
import os
import sys
import time
from pathlib import Path

SOURCE = Path(os.getenv('LATENCY_BENCH_SOURCE', str(Path(__file__).resolve().parents[1])))
sys.path.insert(0, str(SOURCE))
from fastapi.testclient import TestClient
from minicpmo_runner import MiniCPMOAccessibilityRunner
from server import create_app
from services.task_memory import TaskMemoryStore


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--images', required=True)
    parser.add_argument('--model', required=True)
    parser.add_argument('--review', choices=['0', '1'], default='0')
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    os.environ['RISK_SECOND_REVIEW'] = args.review
    os.environ['MODEL_NAME'] = args.model
    os.environ['MODEL_PROFILE'] = 'primary'
    os.environ['MODEL_API_TIMEOUT'] = '30' if args.review == '1' else '8'
    runner = MiniCPMOAccessibilityRunner(config_path=str(SOURCE / 'model_profiles.json'))
    runner.load()
    rows = []
    with TestClient(create_app(runner, app_token='', task_store=TaskMemoryStore())) as client:
        for run in range(args.rounds):
            for frame in sorted(Path(args.images).glob('*.jpg')):
                started = time.perf_counter()
                # Each run gets a fresh task; no previous frame or location can help.
                search = frame.name in {'coffee-scene.jpg', 'coffee-unlabelled.jpg', 'table-crop.jpg'}
                spoken = '帮我找咖啡' if search else ''
                response = client.post('/infer', data={'mode':'precise' if search else 'live',
                    'spoken_text':spoken, 'session_id':f'benchmark-{run}-{frame.stem}', 'client':'benchmark'},
                    files={'image':(frame.name,frame.read_bytes(),'image/jpeg')})
                payload = response.json()
                result = payload.get('result') or {}
                row = {'image':frame.name,'round':run,'model':args.model,'review':args.review,
                    'elapsed_ms':round((time.perf_counter()-started)*1000),'http_status':response.status_code,
                    'status':payload.get('status'),'expired':payload.get('expired',False),
                    'error':str(payload.get('error') or '')[:300],
                    'stage':payload.get('task',{}).get('stage'), 'speech':result.get('speech'),
                    'risk':result.get('risk_level'),'target_match':result.get('target_match'),
                    'safety':payload.get('safety_review'), 'timings':payload.get('timings')}
                rows.append(row)
                Path(args.output).write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
                print(json.dumps(row,ensure_ascii=True),flush=True)
                if payload.get('status') == 'error' and 'HTTP 4' in row['error']:
                    print('Provider rejected this configuration; skipping further paid calls.',flush=True)
                    return


if __name__ == '__main__':
    main()
