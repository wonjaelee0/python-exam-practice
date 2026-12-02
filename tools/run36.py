# -*- coding: utf-8 -*-
"""정답 코드를 elice 채점 방식으로 일괄 실행한다 (Python 3.6 호환 — python:3.6 컨테이너에서 실행).

입력(stdin):  {"jobs": [{"key": str, "code": str, "stdin": str, "timeout": float, "files": {이름: 내용}?}]}
  files가 있으면 새 임시 폴더에 써 두고 그 폴더에서 실행한다 (pd.read_csv('data.csv')처럼 읽을 수 있게)
출력(stdout): {"python": str, "results": [{"key", "status", "stdout", "error", "elapsed_ms"}]}
"""
import io
import json
import os
import shutil
import signal
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get('ELICE_PY') or os.path.join(HERE, '..', 'site', 'py'))

import elice_semantics as sem  # noqa: E402


class _Timeout(BaseException):
    pass


def _on_alarm(signum, frame):
    raise _Timeout()


def main():
    raw = sys.stdin.buffer.read().decode('utf-8')
    req = json.loads(raw)
    real_stdout = sys.stdout
    signal.signal(signal.SIGALRM, _on_alarm)
    results = []
    home = os.getcwd()
    # 무거운 패키지는 미리 import (첫 작업의 시간 측정에 import 시간이 섞이지 않게)
    codes = ' '.join(job['code'] for job in req['jobs'])
    for pkg in ('numpy', 'pandas'):
        if pkg in codes:
            try:
                __import__(pkg)
            except ImportError:
                pass
    for job in req['jobs']:
        workdir = None
        if job.get('files'):
            workdir = tempfile.mkdtemp(prefix='job-')
            for name, text in job['files'].items():
                with io.open(os.path.join(workdir, name), 'w', encoding='utf-8') as f:
                    f.write(text)
            os.chdir(workdir)
        t0 = time.time()
        signal.setitimer(signal.ITIMER_REAL, float(job.get('timeout', 5.0)))
        try:
            status, out, err = sem.run_graded(job['code'], job.get('stdin', ''), passthrough=(_Timeout,))
        except _Timeout:
            status, out, err = 'timeout', '', '시간 초과'
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            if workdir:
                os.chdir(home)
                shutil.rmtree(workdir, ignore_errors=True)
        results.append({'key': job['key'], 'status': status, 'stdout': out, 'error': err,
                        'elapsed_ms': int((time.time() - t0) * 1000)})
    version = sys.version.split()[0]
    try:
        import numpy
        version += ' · NumPy ' + numpy.__version__
    except ImportError:
        pass
    try:
        import pandas
        version += ' · pandas ' + pandas.__version__
    except ImportError:
        pass
    payload = json.dumps({'python': version, 'results': results}, ensure_ascii=False)
    out = io.TextIOWrapper(real_stdout.buffer, encoding='utf-8') if hasattr(real_stdout, 'buffer') else real_stdout
    out.write(payload)
    out.flush()


if __name__ == '__main__':
    main()
