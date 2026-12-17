"""자동 갱신(refresh.yml) 점검: 새로 만든 web/data를 올려도 되는지 직전 커밋과 비교한다.

- 새로 확정된 날짜가 없음 → "new=false" (올리지 않음, 정상)
- 편수·지연율이 이상하거나 JSON이 깨짐 → 종료 코드 1 (올리지 않음, 워크플로 실패로 표시)
- 정상 → "new=true"와 커밋 메시지용 label

실행: python src/check_refresh.py  (run_all.py 다음, 커밋 전)
"""
import json
import os
import subprocess
import sys

from common import ROOT

PER_DAY = (50, 250)   # 새 날짜 하루에 늘어나는 출발편 수의 정상 범위 (평소 약 155편, 임의 기준)
MAX_RATE_DIFF = 2.0   # 지연율이 직전과 이만큼(%p) 넘게 다르면 이상 신호 (임의 기준)
FILES = ("summary.json", "calculator.json", "dashboard.json", "business.json")


def bad_number(x):
    raise ValueError(f"JSON에 {x} 값이 있음")


def compare(old, new):
    """(새 날짜가 있는지, 문제 목록)"""
    if new["period"][1] < old["period"][1]:
        return False, [f"마지막 날짜가 뒤로 감: {old['period'][1]} → {new['period'][1]}"]
    days = new["days"] - old["days"]
    if new["period"][1] == old["period"][1] and days == 0:
        return False, []
    added, diff = new["departures"] - old["departures"], abs(new["delay_rate"] - old["delay_rate"])
    errs = []
    if days < 1 or not PER_DAY[0] * days <= added <= PER_DAY[1] * days:
        errs.append(f"날짜 {days}일, 출발편 {added}편 증가: 정상 범위를 벗어남")
    if diff > MAX_RATE_DIFF:
        errs.append(f"지연율이 {diff:.1f}%p 달라짐")
    return True, errs


def main():
    try:
        new = {f: json.loads((ROOT / "web" / "data" / f).read_text(encoding="utf-8"), parse_constant=bad_number) for f in FILES}
    except ValueError as e:
        sys.exit(f"점검 실패: {e}")
    old = json.loads(subprocess.run(["git", "show", "HEAD:web/data/summary.json"], cwd=ROOT, check=True, capture_output=True).stdout)
    s = new["summary.json"]
    is_new, errs = compare(old, s)
    label = f"{s['period'][1]}까지 ({s['days']}일, {s['departures']}편)"
    print(f"직전 {old['period'][1]}까지 {old['departures']}편 {old['delay_rate']}% → 이번 {label} {s['delay_rate']}%")
    if errs:
        sys.exit("점검 실패, 올리지 않음: " + " / ".join(errs))
    print("새로 확정된 날짜 있음" if is_new else "새로 확정된 날짜 없음")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"new={'true' if is_new else 'false'}\nlabel={label}\n")


if __name__ == "__main__":
    main()
