# -*- coding: utf-8 -*-
"""주간회의록 직접 판독 도우미 (팩스 fax_direct.py 와 같은 역할).

  python3 meeting_direct.py pending listing.json index.json      # 아직 안 읽었거나 크기가 바뀐 PDF 이름을 찍는다
  python3 meeting_direct.py merge index.json new.json listing.json out.json [YYYY-MM-DD HH:MM]

listing.json = device_list_dir(C:\\Users\\phj\\Downloads\\unifarm\\기타일지\\주간회의) 결과 그대로.
new.json     = {파일이름: {d, time, place, kind, agenda, n, attend[], attend_note, sections[{name, lines[]}], plan[], pages, note}}
               lines 의 원소는 글자열 또는 {"t": 글, "sub": 1}(딸린 줄).
index.json   = app_cache\\meeting\\index.json  →  {"updated": "...", "items": {파일이름: 위 내용 + size, mtime, read}}

판독 규칙: 직원 외 개인 이름은 소속·직함으로만 / 전화·계좌·주소·차량번호 옮기지 않음 / 직원 개인 사유(건강·가족 등)는 '인원 변동'으로만.
부서 이름은 배양실 · 팽이 · 팽이 포장실 · 새송이 · 반가공 · 기타 로 맞춘다. 향후계획은 plan 에 — sections 와 같은 [{name, lines[]}] 형식(글자열 목록 아님).
"""
import sys, json, datetime as dt


def _files(listing):
    L = json.load(open(listing, encoding="utf-8"))
    return {e["name"]: e for e in L.get("entries", []) if e.get("type") == "file" and e["name"].lower().endswith(".pdf") and not e["name"].startswith("~$")}


def _index(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return {"updated": "", "items": {}}


def pending(listing, index):
    F, I = _files(listing), _index(index).get("items", {})
    out = [n for n, e in sorted(F.items()) if n not in I or (I[n].get("size") and I[n]["size"] != e.get("size"))]
    print(json.dumps(out, ensure_ascii=False))
    print(f"폴더 {len(F)}개 · 읽은 것 {len(I)}개 · 읽을 것 {len(out)}개", file=sys.stderr)


def merge(index, new, listing, out, now=None):
    I, N, F = _index(index), json.load(open(new, encoding="utf-8")), _files(listing) if listing != "-" else {}
    now = now or (dt.datetime.utcnow() + dt.timedelta(hours=9)).strftime("%Y-%m-%d %H:%M")
    for name, r in N.items():
        for k in ("d", "sections", "attend"):
            assert k in r, f"{name}: {k} 없음"
        for k in ("sections", "plan"):          # 둘 다 [{name, lines[]}] — 글자열만 넣으면 화면이 멈춘다(2026-12-17)
            for s_ in r.get(k) or []:
                assert isinstance(s_, dict) and isinstance(s_.get("lines"), list), f"{name}: {k} 는 [{{name, lines[]}}] 형식이어야 함"
        e = F.get(name, {})
        r = dict(r)
        if e.get("size"):
            r["size"] = e["size"]
        if e.get("mtimeMs"):
            r["mtime"] = int(e["mtimeMs"] // 1000)
        r["read"] = now[:10]
        I.setdefault("items", {})[name] = r
    I["updated"] = now
    I["items"] = dict(sorted(I["items"].items(), key=lambda kv: kv[1].get("d", "")))
    json.dump(I, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"색인 {len(I['items'])}건 (이번에 {len(N)}건)")


if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "pending":
        pending(a[1], a[2])
    elif a and a[0] == "merge":
        merge(*a[1:6])
    else:
        print(__doc__)
