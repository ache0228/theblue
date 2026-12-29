#!/usr/bin/env python3
"""data.json, updates.json, acts/*.json에 틀린 곳이 없는지 점검한다.

사용법: python3 scripts/check_data.py [점검할 폴더]
오류가 하나라도 있으면 종료 코드 1, 경고만 있거나 문제가 없으면 0으로 끝난다.
"""
import json
import os
import re
import sys
from pathlib import Path

REQUIRED = {"n": "이름", "c": "의회", "p": "정당", "d": "선거구"}
DETAIL_LEN = 7  # app.html의 fillDet()이 읽는 칸 수
URL_COL, VERIFY_COL = 3, 5
MAX_SHOWN = 100  # 같은 실수가 수천 건일 때 화면이 넘치지 않게 함

errors = []
warnings = []


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def in_range(value, items):
    return is_int(value) and 0 <= value < len(items)


def is_blank(value):
    return not isinstance(value, str) or not value.strip()


def load(root, name):
    """JSON 파일을 읽는다. 읽을 수 없으면 오류를 남기고 None을 돌려준다."""

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                errors.append(f"{name}: '{key}' 항목이 두 번 들어 있습니다. 하나만 남겨 주세요.")
            result[key] = value
        return result

    def constant(value):
        raise ValueError(f"사용할 수 없는 값 {value}이(가) 있습니다.")

    try:
        text = (root / name).read_text(encoding="utf-8-sig")
        return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except FileNotFoundError:
        errors.append(f"{name}: 파일이 없습니다.")
    except UnicodeDecodeError:
        errors.append(f"{name}: 글자 형식이 UTF-8이 아니어서 읽을 수 없습니다.")
    except json.JSONDecodeError as e:
        errors.append(
            f"{name}: {e.lineno}번째 줄 {e.colno}번째 글자 근처에서 파일 형식이 깨졌습니다. "
            "쉼표, 따옴표, 괄호가 빠지거나 남지 않았는지 확인해 주세요."
        )
    except ValueError as e:
        errors.append(f"{name}: {e}")
    return None


def load_councils(root):
    """app.html의 의회 목록에서 의회 코드별 이름을 읽는다(메시지 표시용)."""
    try:
        html = (root / "app.html").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {}
    q = r"""["']"""
    found = re.findall(
        rf"\{{{q}?id{q}?: *{q}(\w+){q}, *{q}?name{q}?: *{q}([^\"']+){q}, *"
        rf"{q}?type{q}?: *{q}[^\"']+{q}, *{q}?region{q}?: *{q}([^\"']+){q}",
        html,
    )
    names = [name for _, name, _ in found]
    # 고성군의회처럼 이름이 같은 의회는 지역을 붙여 구분한다.
    return {
        code: f"{region} {name}" if names.count(name) > 1 else name
        for code, name, region in found
    }


def list_of(data, key, kind):
    """data[key]가 목록이면 그대로, 아니면 오류를 남기고 빈 목록을 돌려준다."""
    value = data.get(key)
    if isinstance(value, list):
        return value
    errors.append(f"data.json: {kind} 목록({key})이 없거나 형식이 다릅니다.")
    return []


def check_members(members, who):
    first = {}
    for i, m in enumerate(members, 1):
        if not isinstance(m, dict):
            errors.append(f"data.json: 의원 목록 {i}번째 항목의 형식이 다릅니다.")
            continue
        missing = [label for key, label in REQUIRED.items() if is_blank(m.get(key))]
        if missing:
            errors.append(f"{who(m)}: {', '.join(missing)} 정보가 비어 있습니다.")
        mid = m.get("id")
        if is_blank(mid):
            errors.append(f"{who(m)}: 의원 고유번호(id)가 비어 있습니다.")
        elif mid in first:
            errors.append(f"{who(m)}: 의원 고유번호 '{mid}'가 {who(first[mid])}와 겹칩니다.")
        else:
            first[mid] = m
        if is_blank(m.get("u")):
            warnings.append(f"{who(m)}: 의원 페이지 주소가 비어 있습니다.")
    return first


def check_attend(attend, by_id, who):
    seen = set()
    for i, a in enumerate(attend, 1):
        if not isinstance(a, dict):
            errors.append(f"data.json: 출석 목록 {i}번째 항목의 형식이 다릅니다.")
            continue
        mid = a.get("m")
        if not isinstance(mid, str) or mid not in by_id:
            errors.append(f"출석 기록 {i}번째: 의원 고유번호 '{mid}'가 의원 목록에 없습니다.")
            label = f"출석 기록 {i}번째('{mid}')"
        else:
            label = who(by_id[mid])
            if mid in seen:
                errors.append(f"{label}: 출석 기록이 두 번 이상 들어 있습니다.")
            seen.add(mid)
        days, present = a.get("days"), a.get("present")
        if not is_int(days) or not is_int(present) or days < 1 or present < 0:
            errors.append(
                f"{label}: 출석 숫자가 올바르지 않습니다(전체 {days}일, 출석 {present}일). "
                "전체는 1 이상, 출석은 0 이상의 정수여야 합니다."
            )
        elif present > days:
            errors.append(
                f"{label}: 출석한 날({present}일)이 전체 회의 날({days}일)보다 많습니다. "
                "두 숫자가 바뀌지 않았는지 확인해 주세요."
            )


def check_attend_sources(root, data, by_id, council_of):
    """출석 자료의 출처 표시(app.html)와 링크가 출석 기록의 설명과 맞는지 점검한다."""
    try:
        html = (root / "app.html").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return
    labels = {}
    for name in ("ATT_FOI", "ATT_FOI_PUB", "ATT_MIN"):
        found = re.search(rf"const {name} = \{{(.*?)\}};", html)
        if not found:
            return
        for code in re.findall(r"(\w+):1", found.group(1)):
            labels.setdefault(code, set()).add("회의록 집계" if name == "ATT_MIN" else "정보공개청구 회신")
    urls = data.get("U") if isinstance(data.get("U"), list) else []
    wrong, links = {}, {}
    for a in data.get("attend") if isinstance(data.get("attend"), list) else []:
        member = by_id.get(a.get("m")) if isinstance(a, dict) and isinstance(a.get("m"), str) else None
        if not member:
            continue
        code, note = member.get("c"), str(a.get("note") or "")
        if "회의록" in note and "집계" in note:
            source = "회의록 집계"
        elif "정보공개청구 회신" in note and "같은 자료 수령" not in note:
            source = "정보공개청구 회신"
        else:
            source = "의회 공개 자료"
        if labels.get(code, {"의회 공개 자료"}) != {source}:
            wrong[code] = source
        base = urls[a["up"]] if in_range(a.get("up"), urls) else ""
        url = base + str(a.get("u") or "")
        if not url or ("clik.nanet.go.kr" in url and source != "회의록 집계"):
            links[code] = links.get(code, 0) + 1
    for code, source in wrong.items():
        errors.append(
            f"{council_of(code)}: 출석 기록의 출처는 '{source}'인데 app.html의 표시가 다릅니다. "
            "ATT_FOI, ATT_FOI_PUB, ATT_MIN 목록을 확인해 주세요."
        )
    for code, count in links.items():
        errors.append(f"{council_of(code)}: 출석 자료 링크가 비었거나 출처와 다른 곳을 가리킵니다({count}명).")


def check_unconfirmed_bills(root, details):
    """대표발의자를 확인 중이라 점수에서 빼는 의안(UNCONF)의 활동 번호가 그대로인지 점검한다."""
    try:
        html = (root / "app.html").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return
    found = re.search(r"const UNCONF = \{(.*?)\};", html)
    if not found:
        return
    rows = {}
    for content in details.values():
        if isinstance(content, dict):
            rows.update(content)
    for aid, bill in re.findall(r"(\w+):'(\d+)'", found.group(1)):
        row = rows.get(aid)
        if not isinstance(row, list) or len(row) != DETAIL_LEN or str(row[2]) != bill:
            errors.append(
                f"app.html: 점수에서 빼는 의안 {bill}번의 활동 번호가 '{aid}'가 아닙니다. "
                "자료를 추가하며 번호가 바뀌었는지 확인하고 UNCONF를 고쳐 주세요."
            )


# 이름에 의회 이름이 있어도 점수에 넣는 조례: 의원·직원 규율, 의회 돈의 쓰임, 집행부 견제
SCORED_COUNCIL_WORDS = (
    "윤리강령|윤리실천|행동강령|청렴|부패방지|갑질|괴롭힘|성희롱|성폭력"
    "|국외출장|국외활동|업무추진비"
    "|행정사무감사|행정사무조사|인사청문|서류제출"
)


def check_council_ordinances(data, details):
    """의회 운영 조례 표시(활동 목록 7번째 칸)가 조례 이름과 맞는지 점검한다. 표시된 조례는 0점이다."""
    types = data.get("T") if isinstance(data.get("T"), list) else []
    bills = details.get("acts/_bills.json")
    if not isinstance(bills, dict):
        return
    for row in data.get("A") if isinstance(data.get("A"), list) else []:
        if not isinstance(row, list) or len(row) < 4 or not in_range(row[2], types):
            continue
        detail = bills.get(row[0])
        if not isinstance(detail, list) or len(detail) != DETAIL_LEN:
            continue
        title = re.sub(r"[\s·ㆍ.]+", "", str(detail[1]))
        ordinance = types[row[2]] in ("bill_new", "bill_amend", "bill_repeal")
        expected = ordinance and bool(re.search("(시|군|구|도)의회|의정비심의", title)) and not re.search(SCORED_COUNCIL_WORDS, title)
        if expected != bool(len(row) > 6 and row[6]):
            errors.append(
                f"활동 '{row[0]}': 의회 운영 조례 표시가 조례 이름과 맞지 않습니다({detail[1]}). "
                "data.json 활동 목록의 7번째 칸을 확인해 주세요."
            )


def check_activities(data, members, who):
    """활동 목록(A)이 가리키는 의원과 활동 종류를 점검하고, 활동별 의원을 돌려준다."""
    owners = {}
    types = list_of(data, "T", "활동 종류")
    for i, row in enumerate(list_of(data, "A", "활동"), 1):
        if not isinstance(row, list) or len(row) < 4 or is_blank(row[0]):
            errors.append(f"data.json: 활동 목록 {i}번째 항목의 형식이 다릅니다.")
            continue
        aid = row[0]
        if aid in owners:
            errors.append(f"활동 '{aid}': 같은 활동 번호가 두 번 이상 쓰였습니다.")
            continue
        owner = members[row[1]] if in_range(row[1], members) else None
        owners[aid] = owner if isinstance(owner, dict) else None
        if owners[aid] is None:
            errors.append(f"활동 '{aid}': 연결된 의원이 의원 목록에 없습니다.")
            continue
        if not in_range(row[2], types):
            errors.append(f"{who(owner)}: 활동 '{aid}'의 종류가 활동 종류 목록에 없습니다.")
    return owners


def check_details(name, details, owners, data, council_of, who):
    """acts 파일 하나의 활동 상세가 data.json과 이어지는지 점검한다."""
    if not isinstance(details, dict):
        errors.append(f"{name}: 파일 전체의 형식이 다릅니다.")
        return
    urls = data.get("U") if isinstance(data.get("U"), list) else []
    verify = data.get("V") if isinstance(data.get("V"), list) else []
    code = Path(name).stem
    for aid, row in details.items():
        if aid not in owners:
            errors.append(f"{name}: 활동 '{aid}'가 data.json의 활동 목록에 없습니다.")
            continue
        owner = owners[aid]
        label = f"{who(owner)}, {name}" if owner else name
        if owner and code != "_bills" and owner.get("c") != code:
            errors.append(f"{label}: 활동 '{aid}'가 다른 의회({council_of(code)}) 파일에 들어 있습니다.")
        if not isinstance(row, list) or len(row) != DETAIL_LEN:
            errors.append(f"{label}: 활동 '{aid}'의 내용이 {DETAIL_LEN}칸이 아닙니다.")
            continue
        # 앱은 주소 번호가 음수이면 앞부분 없이 주소를 그대로 쓴다.
        if not is_int(row[URL_COL]) or row[URL_COL] >= len(urls):
            errors.append(f"{label}: 활동 '{aid}'의 원문 주소 번호가 주소 목록에 없습니다.")
        if not in_range(row[VERIFY_COL], verify):
            errors.append(f"{label}: 활동 '{aid}'의 확인 상태 번호가 확인 상태 목록에 없습니다.")


def check_reference(root, by_id):
    """행정사무감사·예산 참고 자료(ref/*.json)를 점검한다. 점수에는 쓰지 않는다."""
    councils = {str(m.get("c")) for m in by_id.values()}
    for council in sorted(councils - {p.stem for p in (root / "ref").glob("*.json")}):
        errors.append(f"ref/{council}.json: 파일이 없습니다. 자료가 없는 의회도 '미수집' 파일이 필요합니다.")
    for path in sorted((root / "ref").glob("*.json")):
        name = f"ref/{path.name}"
        ref = load(root, name)
        if ref is None:
            continue
        if not isinstance(ref, dict) or not all(k in ref for k in ("asof", "st", "w", "m", "hold")):
            errors.append(f"{name}: 파일 형식이 다릅니다.")
            continue
        for member in [*ref["m"], *ref["hold"]]:
            if by_id.get(member, {}).get("c") != path.stem:
                errors.append(f"{name}: '{member}'은(는) 이 의회 의원이 아닙니다.")
        for member, kinds in ref["m"].items():
            if member in ref["hold"]:
                errors.append(f"{name}: '{member}'은(는) 확인 중인데 값이 들어 있습니다.")
            for state, days in zip(ref["st"], kinds):
                if days and state != 1:
                    errors.append(f"{name}: '{member}'에 미수집·확인 중 항목의 값이 들어 있습니다.")
                if len({day[0] for day in days}) != len(days):
                    errors.append(f"{name}: '{member}'의 같은 날짜가 두 번 들어 있습니다.")
                for day in days:
                    if not (re.fullmatch(r"20\d\d-\d\d-\d\d", day[0]) and in_range(day[1], ref["w"]) and day[2] in (0, 1, 2, 3) and re.fullmatch(r"CLIK\w+", day[3])):
                        errors.append(f"{name}: '{member}'의 {day[0]} 값이 잘못되었습니다.")


def check(root):
    councils = load_councils(root)

    def council_of(code):
        return councils.get(code, code) if not is_blank(code) else "의회 미기재"

    def who(member):
        name = member.get("n")
        label = "이름 미기재" if is_blank(name) else f"{name} 의원"
        return f"{label}({council_of(member.get('c'))})"

    load(root, "updates.json")
    details = {}
    for path in sorted((root / "acts").glob("*.json")):
        name = f"acts/{path.name}"
        details[name] = load(root, name)
    if not details:
        errors.append("acts: 활동 상세 파일이 하나도 없습니다.")

    check_unconfirmed_bills(root, details)

    data = load(root, "data.json")
    if data is None:
        return
    if not isinstance(data, dict):
        errors.append("data.json: 파일 전체의 형식이 다릅니다.")
        return

    members = list_of(data, "members", "의원")
    by_id = check_members(members, who)
    check_attend(list_of(data, "attend", "출석"), by_id, who)
    check_reference(root, by_id)

    check_attend_sources(root, data, by_id, council_of)

    urls = list_of(data, "U", "주소")
    for kind, key in (("의원 페이지", "members"), ("출석 출처", "attend")):
        for row in data.get(key) if isinstance(data.get(key), list) else []:
            if isinstance(row, dict) and row.get("up") is not None and not in_range(row["up"], urls):
                member = row if key == "members" else by_id.get(str(row.get("m")), {})
                errors.append(f"{who(member)}: {kind} 주소 번호가 주소 목록에 없습니다.")

    check_council_ordinances(data, details)
    owners = check_activities(data, members, who)
    for name, content in details.items():
        if content is not None:
            check_details(name, content, owners, data, council_of, who)


def section(title, items):
    if not items:
        return []
    lines = [f"{title} {len(items)}건"] + [f"- {item}" for item in items[:MAX_SHOWN]]
    if len(items) > MAX_SHOWN:
        lines.append(f"- 그 밖에 {len(items) - MAX_SHOWN}건이 더 있습니다.")
    return lines + [""]


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
    check(root)

    lines = section("❌ 고쳐야 할 오류", errors) + section("⚠️ 참고할 경고(실패 아님)", warnings)
    lines.append("결과: 오류를 고친 뒤 다시 올려 주세요." if errors else "결과: 데이터 점검을 통과했습니다.")
    print("\n".join(lines))

    # GitHub Actions에서는 실행 결과 첫 화면에도 같은 내용을 보여준다.
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("## 데이터 점검 결과\n\n" + "\n".join(
                line if line.startswith("- ") else f"\n{line}\n" for line in lines) + "\n")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
