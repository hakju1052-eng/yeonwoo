# -*- coding: utf-8 -*-
"""팽이 포장실 종합보고 직접 판독 도우미 (v1.53.0) — 표가 그림인 PPT 를 Claude 가 읽어 app_cache\\close\\pack.json 에 넣을 때 쓰는 명령줄 도구.
표준 라이브러리만 쓴다. 메인PC 밖(Claude 작업 환경)에서 돌아감. 앱은 close_check.compare_pack 으로 이 값과 포장실 일지 집계를 견준다.

  python3 close_direct.py pending <listing.json> <pack.json>
      listing.json = 월간보고_팽이 폴더 목록(device_list_dir 결과). 'YYYY년 M월 팽이포장실 종합보고*.pptx' 가운데
      pack.json 에 없거나 크기가 달라진 것(같은 달 파일이 여럿이면 가장 나중에 고친 것, 복사본·결산 제외).
  python3 close_direct.py merge <pack.json> <new.json> <out.json>
      new.json = {"2026-11": {항목}} 을 검산해 합침.

항목 모양 (없는 값은 빼면 됨 — 숫자는 보고서에 적힌 그대로, 톤은 적힌 자릿수 그대로):
  {"file": "2026년 11월 팽이포장실 종합보고_261210.pptx", "size": 25238784,
   "prod":  {"수확병수": 570375, "생산kg": 223446.8, "생산박스": 43813.1, "병당g": 391.8, "근무일": 25},
   "ship":  {"합계톤": 232.51, "합계박스": 45590.3, "구분톤": {"시장": 220.7, "내수직거래": 4.35, "온라인판매": 0.01, "수출": 7.34, "기타": 0.11}},
   "sales": {"총매출": 323247100, "월평균단가": 7090.3, "구분": {"시장": 294562200, "내수직거래": 10594700, "온라인판매": 35200, "수출": 18000000, "기타": 55000}},
   "market": {"서울청과": [76800000, 11460], …, "합계": [294562200, 43319]},      # [금액(원), 수량(박스)]
   "market_price": 6799.8, "note": "읽은 쪽·특이사항"}
  생산 중량이 톤으로만 적혀 있으면 "생산kg" 대신 "생산톤": 246.2.
읽는 법: soffice --headless --convert-to pdf → pdftoppm -r 100~170 -png → 요약(2쪽)·시장 출고 및 매출(3쪽)·생산일지 합계 줄(5쪽).
사람 이름·전화·계좌는 옮기지 않는다(이 보고서에는 보통 없음).
"""
import os, re, sys, json, datetime as dt

PAT = re.compile(r"^(20\d{2})년\s*(\d{1,2})월\s*팽이포장실\s*종합보고.*\.pptx?$", re.I)


def _load(p):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return {"version": 1, "items": {}}


def cmd_pending(listing_json, pack_json):
    L = json.load(open(listing_json, encoding="utf-8"))
    ents = L.get("entries", L) if isinstance(L, dict) else L
    items = _load(pack_json).get("items", {})
    best = {}
    for e in ents:
        name = os.path.basename(str(e.get("name", "")).replace("\\", "/"))
        m = PAT.match(name)
        if not m or "복사본" in name or e.get("type", "file") != "file":
            continue
        k = f"{m.group(1)}-{int(m.group(2)):02d}"
        if k not in best or (e.get("mtimeMs") or 0) > (best[k].get("mtimeMs") or 0):
            best[k] = dict(e, name=name)
    out = []
    for k in sorted(best):
        e, cur = best[k], items.get(k)
        if not cur:
            why = "새 파일"
        elif cur.get("src_month") not in (None, k):
            why = "다른 달 보고의 전월 참조로만 읽음"
        elif cur.get("file") != e["name"] or cur.get("size") != e.get("size"):
            why = "파일이 바뀜"
        else:
            continue
        out.append((k, e["name"], e.get("size"), why))
    print(f"종합보고 {len(best)}달 · 읽은 것 {len(items)}달 · 읽을 것 {len(out)}개")
    for k, n, s, why in out:
        print(f"  {k}  {n}  {s:,}B  ({why})" if s else f"  {k}  {n}  ({why})")
    return out


def check(k, it):
    msgs = []
    mk = {n: v for n, v in (it.get("market") or {}).items() if isinstance(v, (list, tuple)) and len(v) >= 2}
    if "합계" in mk:
        a = sum(v[0] for n, v in mk.items() if n != "합계"); b = sum(v[1] for n, v in mk.items() if n != "합계")
        if abs(a - mk["합계"][0]) > 0.5:
            msgs.append(f"시장별 금액 합 {a:,.0f} ≠ 합계 {mk['합계'][0]:,.0f}")
        if abs(b - mk["합계"][1]) > 0.5:
            msgs.append(f"시장별 수량 합 {b:,.0f} ≠ 합계 {mk['합계'][1]:,.0f}")
    sa = it.get("sales") or {}
    if sa.get("총매출") is not None and sa.get("구분"):
        a = sum(sa["구분"].values())
        if abs(a - sa["총매출"]) > 0.5:
            msgs.append(f"매출 구분 합 {a:,.0f} ≠ 총매출 {sa['총매출']:,.0f}")
        if "합계" in mk and sa["구분"].get("시장") is not None and abs(sa["구분"]["시장"] - mk["합계"][0]) > 0.5:
            msgs.append(f"매출의 시장 {sa['구분']['시장']:,.0f} ≠ 시장별 표 합계 {mk['합계'][0]:,.0f}")
    sh = it.get("ship") or {}
    if sh.get("합계톤") is not None and sh.get("구분톤"):
        a = sum(sh["구분톤"].values())
        if abs(a - sh["합계톤"]) > 0.06:
            msgs.append(f"출하 구분 합 {a:,.2f}톤 ≠ 합계 {sh['합계톤']:,.2f}톤")
    return msgs


def cmd_merge(pack_json, new_json, out_json):
    P = _load(pack_json); P.setdefault("version", 1); P.setdefault("items", {})
    N = json.load(open(new_json, encoding="utf-8"))
    now = dt.datetime.now().strftime("%Y-%m-%dT%H:%M")
    bad = 0
    for k, it in N.items():
        if not re.fullmatch(r"20\d{2}-\d{2}", k):
            print(f"x {k}: 달 모양이 아님(YYYY-MM)"); bad += 1; continue
        msgs = check(k, it)
        it = dict(it); it.setdefault("by", "직접판독(예약)"); it["read_at"] = now
        if msgs:
            it["check"] = msgs; bad += 1
        P["items"][k] = it
        print(("! " if msgs else "o ") + f"{k} {it.get('file', '')} — " + ("; ".join(msgs) if msgs else "검산 맞음"))
    os.makedirs(os.path.dirname(os.path.abspath(out_json)), exist_ok=True)
    json.dump(P, open(out_json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"{now} 포장실 종합보고 판독: {len(N)}달 넣음, 검산 불일치 {bad}달 → {out_json}")
    return bad


def main(argv=None):
    a = argv or sys.argv[1:]
    if len(a) == 3 and a[0] == "pending":
        cmd_pending(a[1], a[2])
    elif len(a) == 4 and a[0] == "merge":
        cmd_merge(a[1], a[2], a[3])
    else:
        print(__doc__); return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
