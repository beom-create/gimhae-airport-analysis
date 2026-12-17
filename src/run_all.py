"""분석 전체를 한 번에 다시 돌린다 (데이터가 늘었을 때 이것만 실행).

순서: 전처리 → 지연 모델 → 소요시간 모델 → 연쇄 지연 → 당일 경보 검증 → 웹 데이터 → 최종 보고서
실행: .venv/bin/python src/run_all.py
"""
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent
STEPS = ["preprocess.py", "model.py", "process_model.py", "chain_delay.py", "alert_check.py", "build_web_data.py", "build_report.py"]

for step in STEPS:
    print(f"\n━━ {step} ━━", flush=True)
    r = subprocess.run([sys.executable, step], cwd=SRC)
    if r.returncode != 0:
        sys.exit(f"{step} 실패 (종료 코드 {r.returncode}). 뒤 단계는 실행하지 않음.")
print("\n완료: outputs/, web/data/, docs/final_report.md, docs/key_numbers.md 갱신. 보고서 3-6 문장이 여전히 맞는지 읽어볼 것.")
