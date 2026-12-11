# -*- coding: utf-8 -*-
"""월 마감 대조 (v1.52.0) — 자료실의 월 마감보고(PPT)를 읽어 앱(일지에서 집계한 값)과 견준다.

읽는 문서
  · 배양센터 월 마감보고 (Z:\\배양센터\\26년 월 마감보고\\<월>\\*.pptx|pptm) — 입병·접종·손실, 균긁기·불량, 권지·불량, 날짜별 불량 그래프, 원인·대책 글
  · 재배 월말 보고 (Z:\\권석현\\월말보고\\26년11월 월말보고.pptx) — 병당 원가, LPG, 원재료 (돈 자료 → 관리자만)
PPT 는 표준 라이브러리(zipfile + xml)로 읽는다(python-pptx 없이). 사람이 만든 PPT 라 양식이 달라질 수 있으니 표는 머리글로 찾고,
못 찾은 것은 비워 두며 예외는 호출 쪽에서 화면에 '읽지 못함'으로만 보인다. 읽은 결과는 app_cache\\close\\ 에 파일 크기·수정시각 기준으로 저장한다.

주요 함수
  parse_pptx(path)            → [{"n", "items":[{"k":"text"|"table"|"chart", …}]}]
  find_reports()              → {"cult": {(연,월): path}, "kwon": {(연,월): path}}
  culture(path)               → 배양센터 보고에서 뽑은 월별 표·그래프·원인 글
  system_monthly(year)        → 앱(일지) 쪽 월별 값
  compare_culture(year, R, S) → 대조 표(DataFrame)
  self_check(R, year, month)  → 보고서 안에서 서로 다른 숫자 목록
  daily_compare(R, month)     → 그 달 날짜별 불량: 보고 그래프 ↔ 앱
  causes_system(month)        → 앱 기록으로 본 불량 집중 날·방·탱크
  cost_compare(month)         → 병당 원가 대조(관리자)
"""
import os, re, json, glob, zipfile, hashlib, posixpath, datetime as dt
import xml.etree.ElementTree as ET

import pandas as pd

from mushroom_app import config as C

NS = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main",
      "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
      "c": "http://schemas.openxmlformats.org/drawingml/2006/chart"}
_A, _P, _R, _C = ("{%s}" % NS[k] for k in ("a", "p", "r", "c"))
PARSER_VER = 5
CLOSE_DIR = os.path.join(C.CACHE_DIR, "close")


# ───────────────────────── PPT 읽기 ─────────────────────────
def _rels(z, part):
    d, f = posixpath.split(part)
    rp = f"{d}/_rels/{f}.rels"
    out = {}
    if rp in z.namelist():
        for r in ET.fromstring(z.read(rp)):
            t = r.get("Target") or ""
            if r.get("TargetMode") == "External":
                continue
            out[r.get("Id")] = posixpath.normpath(posixpath.join(d, t)) if not t.startswith("/") else t.lstrip("/")
    return out


def _para_text(tx):
    ps = []
    for p in tx.iter(_A + "p"):
        s = ""
        for e in p.iter():
            if e.tag == _A + "t":
                s += e.text or ""
            elif e.tag == _A + "br":
                s += " "
        ps.append(s)
    return "\n".join(ps).strip()


def _chart(z, part):
    root = ET.fromstring(z.read(part))
    title = ""
    t = root.find(".//c:chart/c:title", NS)
    if t is not None:
        title = "".join(x.text or "" for x in t.iter(_A + "t")).strip()
    series = []
    for ser in root.iter(_C + "ser"):
        nm = ser.find("c:tx", NS)
        name = "".join(v.text or "" for v in nm.iter(_C + "v")).strip() if nm is not None else ""

        def pts(tag):
            e = ser.find(tag, NS)
            d = {}
            if e is not None:
                for pt in e.iter(_C + "pt"):
                    v = pt.find("c:v", NS)
                    d[int(pt.get("idx"))] = v.text if v is not None else None
            return d
        cats, vals = pts("c:cat"), pts("c:val")
        n = max(list(cats) + list(vals) + [-1]) + 1
        series.append({"name": name, "cats": [cats.get(i) for i in range(n)], "vals": [_f(vals.get(i)) for i in range(n)]})
    return {"k": "chart", "title": title, "series": series}


def _f(v):
    try:
        return float(v)
    except Exception:
        return None


def parse_pptx(path):
    """슬라이드 순서대로 글·표·그래프. 그림은 건너뛴다."""
    out = []
    with zipfile.ZipFile(path) as z:
        pres = "ppt/presentation.xml"
        rel = _rels(z, pres)
        root = ET.fromstring(z.read(pres))
        ids = [s.get(_R + "id") for s in root.iter(_P + "sldId")]
        for n, rid in enumerate(ids, 1):
            part = rel.get(rid)
            if not part or part not in z.namelist():
                continue
            srel = _rels(z, part)
            sroot = ET.fromstring(z.read(part))
            items = []

            def walk(node):
                for sh in node:
                    if sh.tag == _P + "grpSp":
                        walk(sh)
                    elif sh.tag == _P + "sp":
                        tx = sh.find("p:txBody", NS)
                        if tx is not None:
                            t = _para_text(tx)
                            if t:
                                items.append({"k": "text", "t": t})
                    elif sh.tag == _P + "graphicFrame":
                        off = sh.find("p:xfrm/a:off", NS)
                        x = int(off.get("x")) if off is not None and off.get("x") else 0
                        tbl = sh.find(".//a:tbl", NS)
                        if tbl is not None:
                            rows = []
                            for tr in tbl.findall("a:tr", NS):
                                rows.append([_para_text(tc).replace("\n", " / ") for tc in tr.findall("a:tc", NS)])
                            items.append({"k": "table", "x": x, "rows": rows})
                        ch = sh.find(".//c:chart", NS)
                        if ch is not None:
                            cp = srel.get(ch.get(_R + "id"))
                            if cp and cp in z.namelist():
                                try:
                                    items.append(_chart(z, cp))
                                except Exception:
                                    pass
            tree = sroot.find("p:cSld/p:spTree", NS)
            if tree is not None:
                walk(tree)
            out.append({"n": n, "items": items})
    return out


def parsed(path):
    """parse_pptx 결과를 캐시에서(파일 크기·수정시각이 같으면)."""
    st = os.stat(path)
    key = hashlib.md5(f"{path}|{st.st_size}|{int(st.st_mtime)}|{PARSER_VER}".encode("utf-8")).hexdigest()
    cp = os.path.join(CLOSE_DIR, key + ".json")
    if os.path.exists(cp):
        try:
            return json.load(open(cp, encoding="utf-8"))
        except Exception:
            pass
    data = parse_pptx(path)
    try:
        os.makedirs(CLOSE_DIR, exist_ok=True)
        json.dump(data, open(cp, "w", encoding="utf-8"), ensure_ascii=False)
    except Exception:
        pass
    return data


# ───────────────────────── 보고서 찾기 ─────────────────────────
def _first_dir(paths):
    for d in paths:
        if os.path.isdir(d):
            return d
    return None


def _ppts(d, depth=2):
    out = []
    for k in range(depth + 1):
        for f in glob.glob(os.path.join(d, *(["*"] * k), "*")):
            b = os.path.basename(f)
            if os.path.isfile(f) and b.lower().endswith((".pptx", ".pptm")) and not b.startswith("~$") and "복사본" not in b:
                out.append(f)
    return out


def find_reports():
    """{"cult": {(연,월): 경로}, "kwon": {(연,월): 경로}} — 같은 달 파일이 여럿이면 가장 나중에 고친 것."""
    res = {"cult": {}, "kwon": {}}

    def put(kind, key, f):
        cur = res[kind].get(key)
        if cur is None or os.path.getmtime(f) > os.path.getmtime(cur):
            res[kind][key] = f
    for label, paths in C.DOC_SOURCES.items():
        d = _first_dir(paths)
        if not d:
            continue
        if "배양센터" in label:
            ym = re.search(r"(\d{2})년", label)
            for f in _ppts(d):
                rel = os.path.relpath(f, d)
                if "분기 마감" in os.path.basename(f) or "분기 결산" in os.path.basename(f) and "월" not in os.path.basename(f).split("분기")[0]:
                    continue
                if re.search(r"결산 마감보고|\d분기 마감보고", os.path.basename(f)) and not re.search(r"\d{1,2}월", os.path.basename(f)):
                    continue
                m = re.search(r"(\d{1,2})\s*월", rel)
                y = re.search(r"(\d{2})년", rel) or ym
                if m and y:
                    put("cult", (2000 + int(y.group(1)), int(m.group(1))), f)
        elif "월말 보고" in label:
            for f in _ppts(d, 0):
                m = re.search(r"(\d{2})년\s*(\d{1,2})\s*월", os.path.basename(f))
                if m:
                    put("kwon", (2000 + int(m.group(1)), int(m.group(2))), f)
    return res


# ───────────────────────── 숫자·머리글 도우미 ─────────────────────────
def num(s):
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    m = re.search(r"-?\d[\d,]*\.?\d*", str(s))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except Exception:
        return None


def _mon(s):
    m = re.fullmatch(r"\s*(\d{1,2})\s*월\s*", str(s or ""))
    return int(m.group(1)) if m else None


def _hdr(row):
    return [re.sub(r"\s+", "", c or "") for c in row]


def _texts(slide):
    return [i["t"] for i in slide["items"] if i["k"] == "text"]


def _tables(slide):
    return sorted([i for i in slide["items"] if i["k"] == "table"], key=lambda t: t.get("x", 0))


def _month_table(rows, cols):
    """머리글 다음 줄부터 '1월'… 줄을 {월: {이름: 값}} 으로, 누계 줄은 '누계' 키."""
    out = {}
    for r in rows[1:]:
        if not r:
            continue
        m = _mon(r[0])
        key = m if m else ("누계" if "누계" in re.sub(r"\s+", "", r[0] or "") else None)
        if key is None:
            continue
        vals = {nm: num(r[i]) if i < len(r) and (r[i] or "").strip() else None for nm, i in cols.items()}
        if key == "누계" or any(v is not None for v in vals.values()):
            out[key] = vals
    return out


SIG = {  # 종류: (머리글 조각 → 이름)
    "inoc": {"입병량": "입병", "접종량": "접종", "손실": "손실"},
    "scrape": {"균긁량": "균긁기", "불량": "불량", "배양출고": "배양출고"},
    "kwonji": {"권지작업량": "권지", "불량": "불량", "균긁기량": "입상"},
    "loss": {"접종손실": "접종손실", "균긁기불량": "균긁기불량", "발이불량": "발이불량", "계": "계"},
}


def _kind_of(h):
    """표 머리글 → (종류, {이름: 칸}). 머리글 오타(균긁기 표의 첫 칸이 '입병량'으로 적힌 달이 있음)를 견디게 핵심 칸으로만 가린다."""
    has = lambda k: k in h
    if has("접종손실") and has("발이불량"):
        return "loss", {nm: h.index(k) for k, nm in SIG["loss"].items() if k in h}
    if has("권지작업량") and has("불량"):
        return "kwonji", {"권지": h.index("권지작업량"), "불량": h.index("불량"), **({"입상": h.index("균긁기량")} if has("균긁기량") else {})}
    if has("배양출고") and has("불량") and len(h) >= 4:
        return "scrape", {"균긁기": 1, "불량": h.index("불량"), "배양출고": h.index("배양출고")}
    if has("접종량") and has("손실") and has("입병량"):
        return "inoc", {nm: h.index(k) for k, nm in SIG["inoc"].items()}
    return None, None


def _crop_of(txt):
    t = re.sub(r"\s+", "", txt)
    if "[팽이]" in t or "(팽이)" in t:
        return "팽이"
    if "[새송이]" in t or "(새송이)" in t:
        return "새송이"
    return "전체"


def _excel_day(v, year, month):
    """그래프 가로축 값 → 날짜(YYYY-MM-DD). 엑셀 날짜 번호(46327 …)면 그 날짜, 1~31 이면 그 달의 그 날."""
    x = num(v)
    if x is None:
        return None
    try:
        if x > 40000:
            return (dt.date(1899, 12, 30) + dt.timedelta(days=int(x))).isoformat()
        return dt.date(year, month, int(x)).isoformat() if 1 <= x <= 31 else None
    except Exception:
        return None


def _key_lines(R, lines):
    """원인·대책 쪽의 글에서 알맹이 문장만 — R['cause_lines'], R['plan_lines'] 에 (겹치지 않게)."""
    def add(key, x):
        x = re.sub(r"\s+", " ", x).strip(" .") 
        if x and x not in R[key]:
            R[key].append(x)
    isnum = lambda x: re.fullmatch(r"[\d,]+\s*병", x) is not None
    i = 0
    while i < len(lines):
        x = lines[i]
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if x == "주요 원인" and nxt and not isnum(nxt):
            add("cause_lines", nxt)
        elif x == "개선 대책" and nxt and not isnum(nxt):
            add("plan_lines", nxt)
        elif x.startswith("종합 분석"):
            add("cause_lines", x)
        elif x.startswith("실행 계획"):
            add("plan_lines", x.replace("▶", " — "))
        elif "영향" in x and len(x) <= 40 and "감소" not in x and "증가" not in x:
            add("cause_lines", x)
        elif "주요 손실 원인" in x:
            j, parts = i + 1, []
            while j < len(lines) and not lines[j].startswith("총") and "합계" not in lines[j]:
                if isnum(lines[j]) and parts and not parts[-1][1]:
                    parts[-1][1] = lines[j]
                elif not isnum(lines[j]):
                    parts.append([lines[j], ""])
                j += 1
            got = [f"{t} {n}".strip() for t, n in parts if n]
            if got:
                add("cause_lines", "접종 손실: " + " · ".join(got))
            i = j - 1
        i += 1


def culture(path, year=None, month=None):
    """배양센터 마감보고 한 권에서: 월별 표(올해·작년), 그래프 값, 그 달 날짜별 불량, 원인·대책 글."""
    S = parsed(path)
    R = {"path": path, "inoc": {}, "scrape": {}, "kwonji": {}, "loss": {}, "chart": {}, "daily": {}, "causes": [], "plans": [], "cause_lines": [], "plan_lines": [], "head": {}, "notes": []}
    for sl in S:
        txt = " ".join(_texts(sl))
        yrs = [int(y) for y in re.findall(r"(20\d{2})년", txt)]
        m2 = re.search(r"(20\d{2})년\s*&\s*(20\d{2})년", txt)
        ys = (int(m2.group(1)), int(m2.group(2))) if m2 else None
        crop = _crop_of(txt)
        tabs = _tables(sl)
        kinds = []
        for t in tabs:
            if not t["rows"]:
                continue
            k, cols = _kind_of(_hdr(t["rows"][0]))
            if k:
                kinds.append((k, cols, t))
        for idx, (k, cols, t) in enumerate(kinds):
            same = [x for x in kinds if x[0] == k]
            if ys and len(same) == 2:
                y = ys[[id(x[2]) for x in same].index(id(t))]
            elif ys and len(same) == 1:
                y = ys[0] if t.get("x", 0) < 3000000 else ys[1]      # 왼쪽 = 앞 해, 오른쪽 = 뒤 해
            elif len(same) == 1 and year:
                y = year
            else:
                R["notes"].append(f"{sl['n']}쪽 표의 연도를 알 수 없어 건너뜀"); continue
            data = _month_table(t["rows"], cols)
            if k in ("inoc", "scrape"):
                R[k].setdefault(crop, {})[y] = data
            else:
                R[k][y] = data
        for ch in [i for i in sl["items"] if i["k"] == "chart"]:
            for se in ch["series"]:
                nm = re.sub(r"\s+", "", se["name"] or "")
                m3 = re.fullmatch(r"(\d{2})년(입병량|손실량|균긁기량|불량|권지작업량)", nm)
                if m3 and all(_mon(c) for c in se["cats"] if c):
                    kind = "inoc" if "입병·접종" in txt or "입병량" in txt else ("kwonji" if "권지" in txt else "scrape")
                    key = (kind, crop if kind != "kwonji" else "전체", 2000 + int(m3.group(1)), m3.group(2))
                    R["chart"][key] = {_mon(c): v for c, v in zip(se["cats"], se["vals"]) if _mon(c)}
                elif year and month and (nm in ("불량",) or nm.endswith("월손실")):
                    kind = "접종손실" if nm.endswith("월손실") else ("권지불량" if "권지" in txt else "균긁기불량")
                    d = {}
                    for c, v in zip(se["cats"], se["vals"]):
                        day = _excel_day(c, year, month)
                        if day and v is not None:
                            d[day] = d.get(day, 0) + v
                    if d:
                        R["daily"][kind] = d
        # 원인·대책 글 (그 달 것만 — 예전 달 글이 겹쳐 남은 쪽이 있다)
        T = _texts(sl)
        flat = [x.strip() for t in T for x in t.split("\n") if x.strip()]
        if any("원인 분석" in x or "주요 불량 이슈" in x or "주요 손실 원인" in x for x in flat) or any("개선 대책" in x for x in flat):
            segs, cur = [], []
            for x in flat:
                cur.append(x)
                if x.startswith("종합 분석") or x.startswith("실행 계획"):
                    segs.append(cur); cur = []
            if cur:
                segs.append(cur)
            for sg in segs:
                last = sg[-1]
                mm = re.search(r"종합 분석\s*(\d{1,2})월", last)
                if mm and month and int(mm.group(1)) != month:
                    continue
                if not mm and len(segs) > 1 and not last.startswith("실행 계획") and any(re.search(r"종합 분석\s*\d{1,2}월", s[-1]) for s in segs):
                    # 꼬리 조각(날짜·제목)만 남은 것
                    sg = [x for x in sg if not re.fullmatch(r"20\d{2}\.\s*\d{1,2}\.\s*\d{1,2}", x)]
                    if len(sg) <= 3:
                        continue
                dest = R["plans"] if any("개선 대책" in x for x in sg) or last.startswith("실행 계획") else R["causes"]
                lines = [x for x in sg if not re.fullmatch(r"20\d{2}\.\s*\d{1,2}\.\s*\d{1,2}", x) and len(x) > 1]
                if len(lines) >= 4:
                    dest.append({"n": sl["n"], "lines": lines})
                    _key_lines(R, lines)
        # 글 안의 숫자 (합계·증감률·표 머리글의 달) — self_check 에서 쓴다
        if month:
            kind = "접종손실" if any("접종 손실 현황" in x or "주요 손실 원인" in x for x in flat) else \
                   "권지불량" if any("권지 발이 불량 현황" in x for x in flat) else \
                   "균긁기불량" if any("균긁기 불량 현황" in x for x in flat) else None
            if kind:
                for i, x in enumerate(flat):
                    mm = re.fullmatch(r"([\d,]+)\s*병", x)
                    if mm and i and any(("합계" in y or "총" in y) for y in flat[max(0, i - 2):i]):
                        R["head"].setdefault(kind, []).append((sl["n"], flat[i - 1], num(mm.group(1))))
            if any("전월 대비 증감" in x for x in flat):
                for x in flat:
                    mm = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(증가|감소)", x)
                    if mm and "평균" not in x:
                        R["head"]["증감률"] = (sl["n"], float(mm.group(1)) * (1 if mm.group(2) == "증가" else -1)); break
            for t in tabs:
                for c in (t["rows"][0] if t["rows"] else []):
                    mm = re.search(r"(\d{2})년\s*(\d{1,2})월\s*\(병\)", c or "")
                    if mm and (2000 + int(mm.group(1)), int(mm.group(2))) != (year, month):
                        R["notes"].append(f"{sl['n']}쪽 표 머리글이 '{c.strip()}'로 남아 있습니다(이번 보고는 {month}월).")
    return R


# ───────────────────────── 앱(일지) 쪽 월별 값 ─────────────────────────
def system_monthly(year, shift=False):
    """{(종류, 작물, 이름): {월: 값}} — 배양소관리 일지를 읽어 앱이 집계한 값.
    shift=True 면 입병·접종만 '마감 기준'(입병한 날 기준 = 접종일로 2일~다음 달 1일, 1월은 1일부터)으로 센다."""
    from mushroom_app import etl_logs
    out = {}

    def put(kind, crop, name, ser):
        out[(kind, crop, name)] = {int(k): float(v) for k, v in ser.items()}
    J = etl_logs.load("cult_inoc")
    if not J.empty:
        if shift:
            J = J.copy(); d0 = J["일자"] - pd.Timedelta(days=1)
            keep = (d0.dt.year == year) | ((J["일자"].dt.year == year) & (J["일자"].dt.month == 1) & (J["일자"].dt.day == 1))
            J["m"] = d0.dt.month.where(d0.dt.year == year, 1)
            J = J[keep]
        else:
            J = J[J["일자"].dt.year == year].copy(); J["m"] = J["일자"].dt.month
        for crop in ("팽이", "새송이"):
            g = J[J["품목"] == crop].groupby("m")[["접종량", "손실"]].sum()
            put("inoc", crop, "접종", g["접종량"]); put("inoc", crop, "손실", g["손실"]); put("inoc", crop, "입병", g["접종량"] + g["손실"])
        g = J.groupby("m")[["접종량", "손실"]].sum()
        put("inoc", "전체", "접종", g["접종량"]); put("inoc", "전체", "손실", g["손실"]); put("inoc", "전체", "입병", g["접종량"] + g["손실"])
    for crop, nm in (("팽이", "cult_scrape_paengi"), ("새송이", "cult_scrape_ss")):
        P = etl_logs.load(nm)
        if not P.empty:
            P = P[P["긁기일"].dt.year == year].copy(); P["m"] = P["긁기일"].dt.month
            g = P.groupby("m")[["배양출고", "불량", "균긁기량"]].sum()
            put("scrape", crop, "배양출고", g["배양출고"]); put("scrape", crop, "불량", g["불량"]); put("scrape", crop, "균긁기", g["균긁기량"])
    K = etl_logs.load("cult_kwonji")
    if not K.empty:
        K = K[K["권지일"].dt.year == year].copy(); K["m"] = K["권지일"].dt.month
        g = K.groupby("m")[["입상량", "불량", "권지작업량"]].sum()
        put("kwonji", "전체", "입상", g["입상량"]); put("kwonji", "전체", "불량", g["불량"]); put("kwonji", "전체", "권지", g["권지작업량"])
    return out


LABEL = {("inoc", "입병"): "입병량", ("inoc", "접종"): "접종량", ("inoc", "손실"): "접종 손실",
         ("scrape", "배양출고"): "배양 출고", ("scrape", "균긁기"): "균긁기량", ("scrape", "불량"): "균긁기 불량",
         ("kwonji", "입상"): "권지 대상(균긁기량)", ("kwonji", "권지"): "권지 작업량", ("kwonji", "불량"): "권지(발이) 불량"}
ORDER = [("inoc", "팽이", "입병"), ("inoc", "팽이", "접종"), ("inoc", "팽이", "손실"),
         ("inoc", "새송이", "입병"), ("inoc", "새송이", "접종"), ("inoc", "새송이", "손실"),
         ("scrape", "팽이", "배양출고"), ("scrape", "팽이", "균긁기"), ("scrape", "팽이", "불량"),
         ("scrape", "새송이", "배양출고"), ("scrape", "새송이", "균긁기"), ("scrape", "새송이", "불량"),
         ("kwonji", "전체", "입상"), ("kwonji", "전체", "권지"), ("kwonji", "전체", "불량")]


def _rep(R, kind, crop, name, year):
    if kind == "kwonji":
        d = R["kwonji"].get(year, {})
    else:
        d = R[kind].get(crop, {}).get(year, {})
    return {m: v.get(name) for m, v in d.items() if isinstance(m, int) and v.get(name) is not None}


def judge(rep, sysv, small=False):
    if rep is None or sysv is None:
        return "자료 없음"
    d = sysv - rep
    if d == 0:
        return "일치"
    if small:
        return "근소" if abs(d) <= 30 else "차이"
    return "근소" if abs(d) <= max(abs(rep) * 0.001, 30) else "차이"


def pick_basis(year, R):
    """입병·접종을 어느 기준으로 견줄지 — 마감 보고 숫자와 더 많이 맞는 쪽. 반환 ('달력'|'마감', 달력 값, 마감 값)"""
    S0, S1 = system_monthly(year), system_monthly(year, shift=True)

    def hits(S):
        n = 0
        for crop in ("팽이", "새송이"):
            rep = _rep(R, "inoc", crop, "접종", year)
            n += sum(1 for m, v in rep.items() if v and S.get(("inoc", crop, "접종"), {}).get(m) == v)
        return n
    return ("마감" if hits(S1) > hits(S0) else "달력"), S0, S1


def _one_day(kind, crop, name, year, month, d):
    """차이가 달 처음·끝 무렵 어느 하루치와 같은가 — 같으면 그 날짜(문자열)."""
    from mushroom_app import etl_logs
    if kind != "inoc" or crop == "전체" or abs(d) < 1000 and name != "손실" or abs(d) < 15:
        return None
    J = etl_logs.load("cult_inoc")
    if J.empty:
        return None
    col = {"접종": "접종량", "손실": "손실", "입병": None}[name]
    a = pd.Timestamp(year, month, 1) - pd.Timedelta(days=3)
    b = pd.Timestamp(year, month, 1) + pd.offsets.MonthBegin(1) + pd.Timedelta(days=3)
    X = J[(J["품목"] == crop) & (J["일자"] >= a) & (J["일자"] <= b)]
    for _, r in X.iterrows():
        v = (r["접종량"] + r["손실"]) if col is None else r[col]
        if v and abs(abs(d) - v) < 0.5 and (r["일자"].day <= 3 or r["일자"].day >= 27):
            return f"{r['일자']:%m/%d}"
    return None


def compare_culture(year, R, S=None):
    """월별 대조 표: 구분·작물·항목·월·마감 보고·앱·차이·판정·메모 (+ 앱(달력) — 입병·접종을 마감 기준으로 견줄 때).
    D.attrs['basis'] = '달력' | '마감'"""
    basis, S0, S1 = pick_basis(year, R)
    S = S or (S1 if basis == "마감" else S0)
    rows = []
    for kind, crop, name in ORDER:
        rep, sy = _rep(R, kind, crop, name, year), S.get((kind, crop, name), {})
        for m in sorted(set(rep) | {k for k in sy if k in rep}):
            a, b = rep.get(m), sy.get(m)
            if a is None or (a == 0 and not b):
                continue
            rows.append({"구분": {"inoc": "입병·접종", "scrape": "균긁기", "kwonji": "권지"}[kind], "작물": crop if kind != "kwonji" else "팽이",
                         "항목": LABEL[(kind, name)], "월": m, "마감 보고": a, "앱": b,
                         "차이": (b - a) if b is not None else None, "판정": judge(a, b, small=name in ("손실", "불량")), "메모": "",
                         "앱(달력)": S0.get((kind, crop, name), {}).get(m), "_k": (kind, crop, name)})
    D = pd.DataFrame(rows)
    D.attrs["basis"] = basis
    if D.empty:
        return D
    for i, r in D.iterrows():
        kind, crop, name = r["_k"]
        d = r["차이"]
        if r["판정"] == "일치" or d is None or pd.isna(d):
            continue
        day = _one_day(kind, crop, name, year, r["월"], d)
        if day:
            memo = f"차이가 {day} 하루치와 같음 — 그날 치가 마감 숫자에 {'빠져' if d > 0 else '더 들어가'} 있는 것으로 보임"
        elif r["판정"] == "근소":
            memo = "일지와 마감 숫자가 조금 다름 — 마감 뒤에 일지를 고쳤거나 마감 때 따로 센 값"
        else:
            memo = "확인 필요"
        D.at[i, "메모"] = memo
    return D


def self_check(R, year, month=None):
    """보고서 안에서 서로 다른 숫자 — [(쪽 구분, 설명)]."""
    out = []
    eq = lambda a, b: a is not None and b is not None and abs(a - b) < 0.5
    for y in (year - 1, year):
        for crop in ("전체", "팽이", "새송이"):
            d = R["inoc"].get(crop, {}).get(y, {})
            for m, v in d.items():
                if isinstance(m, int) and None not in (v.get("입병"), v.get("접종"), v.get("손실")) and not eq(v["입병"], v["접종"] + v["손실"]):
                    out.append((f"입병·접종 표({crop}) {y}년 {m}월", f"입병량 {v['입병']:,.0f} ≠ 접종량 {v['접종']:,.0f} + 손실 {v['손실']:,.0f} (= {v['접종'] + v['손실']:,.0f})"))
            ch = R["chart"].get(("inoc", crop, y, "입병량"), {})
            for m, v in d.items():
                if isinstance(m, int) and v.get("입병") is not None and ch.get(m) is not None and not eq(v["입병"], ch[m]) and ch[m] != 0:
                    out.append((f"입병·접종({crop}) {y}년 {m}월", f"표의 입병량 {v['입병']:,.0f} ≠ 그래프 {ch[m]:,.0f}"))
            ch = R["chart"].get(("inoc", crop, y, "손실량"), {})
            for m, v in d.items():
                if isinstance(m, int) and v.get("손실") is not None and ch.get(m) is not None and not eq(v["손실"], ch[m]):
                    out.append((f"입병·접종({crop}) {y}년 {m}월", f"표의 손실 {v['손실']:,.0f} ≠ 그래프 {ch[m]:,.0f}"))
        A, P_, S_ = (R["inoc"].get(c, {}).get(y, {}) for c in ("전체", "팽이", "새송이"))
        for m in A:
            if isinstance(m, int) and m in P_ and m in S_:
                for nm in ("입병", "접종", "손실"):
                    a, p, s = A[m].get(nm), P_[m].get(nm), S_[m].get(nm)
                    if None not in (a, p, s) and not eq(a, p + s):
                        out.append((f"입병·접종 {y}년 {m}월", f"전체 {LABEL[('inoc', nm)]} {a:,.0f} ≠ 팽이 {p:,.0f} + 새송이 {s:,.0f} (= {p + s:,.0f})"))
        for crop in ("팽이", "새송이"):
            d = R["scrape"].get(crop, {}).get(y, {})
            for m, v in d.items():
                if isinstance(m, int) and None not in (v.get("균긁기"), v.get("불량"), v.get("배양출고")) and not eq(v["배양출고"], v["균긁기"] + v["불량"]):
                    out.append((f"균긁기 표({crop}) {y}년 {m}월", f"배양출고 {v['배양출고']:,.0f} ≠ 균긁량 {v['균긁기']:,.0f} + 불량 {v['불량']:,.0f} (= {v['균긁기'] + v['불량']:,.0f})"))
            for nm, cn in (("균긁기", "균긁기량"), ("불량", "불량")):
                ch = R["chart"].get(("scrape", crop, y, cn), {})
                for m, v in d.items():
                    if isinstance(m, int) and v.get(nm) is not None and ch.get(m) is not None and not eq(v[nm], ch[m]) and ch[m] != 0:
                        out.append((f"균긁기({crop}) {y}년 {m}월", f"표의 {cn} {v[nm]:,.0f} ≠ 그래프 {ch[m]:,.0f}"))
        d = R["kwonji"].get(y, {})
        for m, v in d.items():
            if isinstance(m, int) and None not in (v.get("권지"), v.get("불량"), v.get("입상")) and not eq(v["입상"], v["권지"] + v["불량"]):
                out.append((f"권지 표 {y}년 {m}월", f"균긁기량 {v['입상']:,.0f} ≠ 권지작업량 {v['권지']:,.0f} + 불량 {v['불량']:,.0f} (= {v['권지'] + v['불량']:,.0f})"))
        for nm, cn in (("권지", "권지작업량"), ("불량", "불량")):
            ch = R["chart"].get(("kwonji", "전체", y, cn), {})
            for m, v in d.items():
                if isinstance(m, int) and v.get(nm) is not None and ch.get(m) is not None and not eq(v[nm], ch[m]) and ch[m] != 0:
                    out.append((f"권지 {y}년 {m}월", f"표의 {cn} {v[nm]:,.0f} ≠ 그래프 {ch[m]:,.0f}"))
        L = R["loss"].get(y, {})
        for m, v in L.items():
            if not isinstance(m, int):
                continue
            parts = [v.get("접종손실"), v.get("균긁기불량"), v.get("발이불량")]
            if None not in parts and v.get("계") is not None and not eq(v["계"], sum(parts)):
                out.append((f"손실·불량 표 {y}년 {m}월", f"계 {v['계']:,.0f} ≠ 세 항목 합 {sum(parts):,.0f}"))
            a = A.get(m, {}).get("손실")
            if a is not None and v.get("접종손실") is not None and not eq(a, v["접종손실"]):
                out.append((f"손실·불량 표 {y}년 {m}월", f"접종손실 {v['접종손실']:,.0f} ≠ 입병·접종 표의 손실 {a:,.0f}"))
            sc = [R["scrape"].get(c, {}).get(y, {}).get(m, {}).get("불량") for c in ("팽이", "새송이")]
            if None not in sc and v.get("균긁기불량") is not None and not eq(sum(sc), v["균긁기불량"]):
                out.append((f"손실·불량 표 {y}년 {m}월", f"균긁기불량 {v['균긁기불량']:,.0f} ≠ 균긁기 표의 팽이+새송이 불량 {sum(sc):,.0f}"))
            kb = d.get(m, {}).get("불량")
            if kb is not None and v.get("발이불량") is not None and not eq(kb, v["발이불량"]):
                out.append((f"손실·불량 표 {y}년 {m}월", f"발이불량 {v['발이불량']:,.0f} ≠ 권지 표의 불량 {kb:,.0f}"))
    if month:
        tots = {"접종손실": R["inoc"].get("전체", {}).get(year, {}).get(month, {}).get("손실"),
                "균긁기불량": R["scrape"].get("팽이", {}).get(year, {}).get(month, {}).get("불량"),
                "권지불량": R["kwonji"].get(year, {}).get(month, {}).get("불량")}
        for kind, tot in tots.items():
            dd = R["daily"].get(kind)
            if dd and tot is not None and not eq(sum(dd.values()), tot):
                out.append((f"{month}월 {kind} 그래프", f"날짜별 값의 합 {sum(dd.values()):,.0f} ≠ 표의 {month}월 값 {tot:,.0f}"))
            prev = {"접종손실": R["inoc"].get("전체", {}).get(year, {}).get(month - 1, {}).get("손실"),
                    "균긁기불량": R["scrape"].get("팽이", {}).get(year, {}).get(month - 1, {}).get("불량"),
                    "권지불량": R["kwonji"].get(year, {}).get(month - 1, {}).get("불량")}[kind]
            for n, label, v in R["head"].get(kind, []):
                if tot is not None and v is not None and not eq(v, tot):
                    tail = " — 지난달 숫자가 그대로 남음" if eq(v, prev) else ""
                    out.append((f"{n}쪽 글", f"'{label}' {v:,.0f}병 ≠ 표의 {month}월 {kind} {tot:,.0f}병{tail}"))
        L = R["loss"].get(year, {})
        if "증감률" in R["head"] and month > 1 and L.get(month, {}).get("계") and L.get(month - 1, {}).get("계"):
            n, pct = R["head"]["증감률"]
            real = 100 * (L[month]["계"] - L[month - 1]["계"]) / L[month - 1]["계"]
            if abs(real - pct) > 1.5:
                out.append((f"{n}쪽 글", f"전월 대비 증감률이 {pct:+.0f}%로 적혀 있으나 표로 계산하면(전월 기준) {real:+.0f}% ({L[month - 1]['계']:,.0f} → {L[month]['계']:,.0f}병)"))
        for x in R["notes"]:
            if "머리글" in x:
                out.append(("표 머리글", x))
    seen, res = set(), []
    for x in out:
        if x not in seen:
            seen.add(x); res.append(x)
    return res


def daily_compare(R, year, month):
    """그 달 날짜별 불량: 보고서 그래프 ↔ 앱. 반환 {종류: DataFrame[날짜, 마감 보고, 앱, 차이]} — 보고서 그래프에 있는 날짜 범위로."""
    from mushroom_app import etl_logs
    out = {}
    src = {"접종손실": ("cult_inoc", "일자", "손실"), "균긁기불량": ("cult_scrape_paengi", "긁기일", "불량"), "권지불량": ("cult_kwonji", "권지일", "불량")}
    for kind, dd in R["daily"].items():
        nm, dcol, vcol = src[kind]
        X = etl_logs.load(nm)
        sy = {}
        if not X.empty and dd:
            lo, hi = pd.Timestamp(min(dd)), pd.Timestamp(max(dd))
            lo, hi = min(lo, pd.Timestamp(year, month, 2 if kind == "접종손실" else 1)), max(hi, pd.Timestamp(year, month, 1) + pd.offsets.MonthEnd(0))
            X = X[(X[dcol] >= lo) & (X[dcol] <= hi)]
            sy = {k.date().isoformat(): float(v) for k, v in X.groupby(X[dcol].dt.normalize())[vcol].sum().items()}
        days = sorted(set(dd) | {k for k, v in sy.items() if v})
        rows = [{"날짜": d[5:].replace("-", "/"), "마감 보고": dd.get(d), "앱": sy.get(d), "차이": (sy.get(d) or 0) - (dd.get(d) or 0)} for d in days]
        out[kind] = pd.DataFrame(rows)
    return out


def causes_system(year, month):
    """앱 기록으로 본 그 달 불량 집중 — {'권지': DataFrame, '균긁기': DataFrame, '접종': DataFrame, 'text': [문장]}"""
    from mushroom_app import analysis as A, etl_logs
    res, text = {}, []
    for kind in ("권지", "균긁기"):
        try:
            D = A.defect_rows(kind)
        except Exception:
            D = pd.DataFrame()
        if D.empty:
            continue
        D = D[(D["날짜"].dt.year == year) & (D["날짜"].dt.month == month)].copy()
        if D.empty:
            continue
        tot, qty = D["불량"].sum(), D["처리"].sum()
        T = D.sort_values("불량", ascending=False).head(5)
        cols = ["날짜", "방", "처리", "불량", "불량률%"] + (["균긁기일", "긁기불량률%"] if kind == "권지" else ["접종일", "탱크"])
        t = T[cols].copy()
        t["날짜"] = t["날짜"].dt.strftime("%m/%d")
        for c in ("균긁기일", "접종일"):
            if c in t:
                t[c] = pd.to_datetime(t[c], errors="coerce").dt.strftime("%m/%d")
        t["몫%"] = (100 * T["불량"] / tot).round(1).values if tot else 0
        res[kind] = t
        if tot and len(T):
            top2 = T.head(2)
            share = 100 * top2["불량"].sum() / tot
            who = " · ".join(f"{d:%m/%d} {r}({b:,.0f}병, {p:.1f}%)" for d, r, b, p in zip(top2["날짜"], top2["방"], top2["불량"], top2["불량률%"]))
            s = f"{kind} 불량 {tot:,.0f}병({100 * tot / qty:.2f}%) 가운데 {share:.0f}%가 {who}에서 나왔습니다."
            if kind == "권지":
                gd = [pd.to_datetime(x) for x in top2["균긁기일"] if pd.notna(x)]
                gb = [x for x in top2["긁기불량률%"] if pd.notna(x)]
                if gd:
                    rates = ", ".join("%.1f%%" % x for x in gb)
                    s += " 그 병의 균긁기일은 " + "·".join(x.strftime("%m/%d") for x in gd) + (f"(균긁기 때 불량률 {rates})" if gb else "") + "입니다."
            else:
                tk = [str(x) for x in top2["탱크"] if pd.notna(x) and str(x).strip()]
                if tk:
                    s += " 탱크는 " + " / ".join(tk) + "번입니다."
            text.append(s)
    J = etl_logs.load("cult_inoc")
    if not J.empty:
        J = J[(J["일자"].dt.year == year) & (J["일자"].dt.month == month)]
        g = J.groupby(J["일자"].dt.strftime("%m/%d"))["손실"].sum().sort_values(ascending=False).head(3)
        if len(g) and g.sum():
            res["접종"] = g.reset_index().rename(columns={"일자": "날짜"})
            tot = J["손실"].sum()
            text.append(f"접종 손실(달력 기준) {tot:,.0f}병 가운데 {g.index[0]} 하루가 {g.iloc[0]:,.0f}병({100 * g.iloc[0] / tot:.0f}%)입니다.")
    res["text"] = text
    return res


def repeat_check(F, year, month, R):
    """원인·대책 문장이 지난달 보고와 얼마나 같은가 — {'prev': (연,월), 'cause': (같은 수, 전체), 'plan': (같은 수, 전체)} 또는 None."""
    py, pm = (year, month - 1) if month > 1 else (year - 1, 12)
    path = F.get("cult", {}).get((py, pm))
    if not path:
        return None
    try:
        P = culture(path, py, pm)
    except Exception:
        return None
    strip = lambda x: re.sub(r"\d{1,2}월|\d[\d,/]*\s*병?|\s+", "", x)
    out = {"prev": (py, pm)}
    for key, nm in (("cause_lines", "cause"), ("plan_lines", "plan")):
        cur = [x for x in R.get(key, []) if not x.startswith("접종 손실:")]
        old = {strip(x) for x in P.get(key, [])}
        out[nm] = (sum(1 for x in cur if strip(x) in old), len(cur))
    return out


# ───────────────────────── 원가(재배 월말 보고) — 관리자만 ─────────────────────────
def _col_for(hdr, year, month):
    """머리글에서 그 달 칸 번호(같은 달이 두 번 적힌 보고가 있어 맨 뒤 것)."""
    pat = re.compile(rf"{year}년\(?\s*{month}월")
    idx = [i for i, h in enumerate(hdr) if pat.search(re.sub(r"\s+", "", h or ""))]
    return idx[-1] if idx else None


def kwon_cost(path, year, month):
    """재배 월말 보고에서 그 달 병당 원가·LPG·원재료. {'팽이': {...}, '새송이': {...}, 'lpg_kg', 'lpg_won', 'mat_won'}"""
    S = parsed(path)
    out = {"팽이": {}, "새송이": {}}
    for sl in S:
        for t in _tables(sl):
            rows = t["rows"]
            if len(rows) < 3:
                continue
            title = re.sub(r"\s+", "", rows[0][0] or "")
            hdr = rows[0] if _col_for(rows[0], year, month) is not None else rows[1]
            ci = _col_for(hdr, year, month)
            if ci is None:
                continue
            get = lambda key: next((num(r[ci]) for r in rows if re.sub(r"\s+", "", r[0] or "").startswith(key) and ci < len(r) and (r[ci] or "").strip()), None)
            if title.startswith("팽이원가") or title.startswith("새송이원가"):
                crop = "팽이" if title.startswith("팽이") else "새송이"
                out[crop].update({"원재료비": get("원재료비"), "연료비": get("L.P.G"), "배양전기": get("배양전기"), "생육전기": get("생육전기"), "합계": get("합계")})
            elif title == "병당원가":
                for crop in ("팽이", "새송이"):
                    v = get(crop)
                    if v is not None:
                        out[crop].setdefault("원재료비", v)
            elif title == "전기요금":
                out["elec_won"] = {c: get(c) for c in ("팽이", "새송이")}
            elif title.startswith("단위(원)") and any("팽이 원재료" in x for x in _texts(sl)):
                out["mat_won"] = get("계")
            elif title.startswith("L.P.G경유사용량"):
                out["lpg_kg"] = get("L.P.G")
            elif title.startswith("L.P.G경유사용요금"):
                out["lpg_won"] = get("L.P.G")
    return out


def cost_compare(year, month):
    """병당 원가: 월말 보고 ↔ 앱. DataFrame[작물, 항목, 월말 보고, 앱, 차이] 와 보고서 경로."""
    from mushroom_app import analysis as A, etl_logs
    path = find_reports()["kwon"].get((year, month))
    if not path:
        return pd.DataFrame(), None
    K = kwon_cost(path, year, month)
    cm, _ = A.cost_monthly()
    rows = []
    ym = f"{year}-{month:02d}"
    for crop in ("팽이", "새송이"):
        r = cm[(cm["월"] == ym) & (cm["작물"] == crop)] if not cm.empty else pd.DataFrame()
        for nm in ("원재료비", "연료비", "배양전기", "생육전기", "합계"):
            a = K[crop].get(nm)
            b = float(r[nm].iloc[0]) if len(r) and nm in r and pd.notna(r[nm].iloc[0]) else None
            if a is None and b is None:
                continue
            memo = ""
            if nm in ("연료비", "합계") and a is not None and b is None:
                memo = "가스 사용량 엑셀에 이 달 단가가 없어 앱이 아직 계산하지 못함"
            elif nm in ("배양전기", "생육전기") and None not in (a, b) and abs(b - a) > 0.5:
                memo = "병수로 나누는 기준이 다름(아래 전기요금 금액을 볼 것)"
            rows.append({"작물": crop, "항목": nm + " (원/병)", "월말 보고": a, "앱": b, "차이": (b - a) if None not in (a, b) else None, "메모": memo})
    r = cm[(cm["월"] == ym) & (cm["작물"] == "팽이")] if not cm.empty else pd.DataFrame()
    g = lambda c: float(r[c].iloc[0]) if len(r) and c in r and pd.notna(r[c].iloc[0]) else None
    if K.get("mat_won") is not None:
        b = g("원재료비_원")
        rows.append({"작물": "팽이", "항목": "원재료 사용 금액 (원)", "월말 보고": K["mat_won"], "앱": b, "차이": (b - K["mat_won"]) if b is not None else None, "메모": ""})
    if (K.get("elec_won") or {}).get("팽이") is not None:
        b = (g("배양전기_원") or 0) + (g("생육전기_원") or 0) or None
        a = K["elec_won"]["팽이"]
        rows.append({"작물": "팽이", "항목": "전기요금 (원)", "월말 보고": a, "앱": b, "차이": (b - a) if b is not None else None, "메모": "배양+생육 전기요금 합"})
    if len(r):
        rows.append({"작물": "팽이", "항목": "입병수 (병) — 나누는 수", "월말 보고": None, "앱": g("입병수"), "차이": None, "메모": "앱은 모든 항목을 이 병수로 나눔"})
    F = etl_logs.load("fuel")
    if not F.empty and K.get("lpg_kg") is not None:
        f = F[(F["date"].dt.strftime("%Y-%m") == ym) & (F["fuel"] == "LPG")]
        b = float(f["qty"].sum())
        rows.append({"작물": "공통", "항목": "LPG 사용량 (kg)", "월말 보고": K["lpg_kg"], "앱": b, "차이": b - K["lpg_kg"], "메모": ""})
        if K.get("lpg_won") is not None:
            bw = float(f["amount"].sum())
            rows.append({"작물": "공통", "항목": "LPG 금액 (원)", "월말 보고": K["lpg_won"], "앱": bw if bw else None, "차이": (bw - K["lpg_won"]) if bw else None,
                         "메모": "" if bw else "가스 사용량 엑셀에 이 달 단가가 없음"})
    return pd.DataFrame(rows), path


# ───────────────────────── 팽이 포장실 종합보고 (그림 PPT — Claude 가 읽어 넣은 값) ─────────────────────────
# 포장실 종합보고는 표가 전부 그림(엑셀 화면)이라 앱이 읽지 못한다. 팩스·주간회의록처럼 판독 때 Claude 가 읽어
# app_cache\close\pack.json 에 넣고(close_direct.py), 앱은 그 값과 포장실 일지 집계를 견준다. (v1.53.0)
PACK_JSON = os.path.join(CLOSE_DIR, "pack.json")
PACK_CATS = ("시장", "내수직거래", "온라인판매", "수출", "기타")


def pack_load():
    try:
        return json.load(open(PACK_JSON, encoding="utf-8")).get("items", {})
    except Exception:
        return {}


def pack_files():
    """{(연,월): 경로} — 자료실 '팽이 월간 종합보고' 폴더의 월별 종합보고(결산·복사본 제외), 같은 달은 나중에 고친 것."""
    out = {}
    for label, paths in C.DOC_SOURCES.items():
        if "팽이 월간" not in label:
            continue
        d = _first_dir(paths)
        if not d:
            continue
        for f in _ppts(d, 0):
            m = re.search(r"(20\d{2})년\s*(\d{1,2})월\s*팽이포장실\s*종합보고", os.path.basename(f))
            if m:
                k = (int(m.group(1)), int(m.group(2)))
                if k not in out or os.path.getmtime(f) > os.path.getmtime(out[k]):
                    out[k] = f
    return out


def _cat(cust, gubun):
    if cust == "시장":
        return "시장"
    if gubun == "수출":
        return "수출"
    if cust == "온라인판매":
        return "온라인판매"
    if cust == "기타":
        return "기타"
    return "내수직거래"


def pack_system(year, month):
    """포장실 일지(생산 상세일지·일일작업일지)에서 앱이 집계한 그 달 값 — pack.json 과 같은 모양."""
    from mushroom_app import etl_logs
    ym = f"{year}-{month:02d}"
    out = {"prod": {}, "ship": {"구분톤": {}}, "sales": {"구분": {}}, "market": {}}
    H, D, L = etl_logs.load("paengi_harvest"), etl_logs.load("paengi_daily"), etl_logs.load("ledger")
    if not H.empty:
        h = H[H["date"].dt.strftime("%Y-%m") == ym]
        if len(h):
            out["prod"]["수확병수"] = float(h["bottles"].sum())
            out["prod"]["생산박스"] = float(h["boxes"].sum())
    if not D.empty:
        d = D[D["date"].dt.strftime("%Y-%m") == ym]
        if len(d):
            kg = float(d["total_kg"].sum())
            out["prod"]["생산kg"] = kg
            out["prod"]["근무일"] = float((d["total_kg"].fillna(0) > 0).sum())
            if out["prod"].get("수확병수"):
                out["prod"]["병당g"] = 1000 * kg / out["prod"]["수확병수"]
    if not L.empty and "type" in L:
        O = L[(L["crop"] == "팽이") & (L["month"] == ym) & (L["type"] == "출고")].copy()
        if len(O):
            for c in ("kg", "amt", "box"):
                O[c] = pd.to_numeric(O[c], errors="coerce").fillna(0)
            O["_cat"] = [_cat(a, b) for a, b in zip(O["cust"], O["gubun"])]
            g = O.groupby("_cat")[["kg", "amt", "box"]].sum()
            out["ship"]["합계톤"] = float(O["kg"].sum()) / 1000
            out["ship"]["합계박스"] = float(O["kg"].sum()) / 5.1
            out["sales"]["총매출"] = float(O["amt"].sum())
            out["sales"]["월평균단가"] = 5.1 * float(O["amt"].sum()) / float(O["kg"].sum()) if O["kg"].sum() else None
            for c in PACK_CATS:
                if c in g.index:
                    out["ship"]["구분톤"][c] = float(g.at[c, "kg"]) / 1000
                    out["sales"]["구분"][c] = float(g.at[c, "amt"])
            M = O[O["cust"] == "시장"].groupby("sub")[["amt", "box"]].sum()
            for k, r in M.iterrows():
                out["market"][str(k)] = [float(r["amt"]), float(r["box"])]
            if len(M):
                out["market"]["합계"] = [float(M["amt"].sum()), float(M["box"].sum())]
    return out


def _nd(v):
    s = repr(float(v))
    return len(s.split(".")[1]) if "." in s and not s.endswith(".0") else 0


def compare_pack(year, month):
    """포장실 종합보고(읽어 넣은 값) ↔ 앱. DataFrame[구분, 항목, 마감 보고, 앱, 차이, 판정, 메모, money] 와 pack.json 의 그 달 항목(없으면 None)."""
    P = pack_load().get(f"{year}-{month:02d}")
    if not P:
        return pd.DataFrame(), None
    S = pack_system(year, month)
    rows = []

    def add(group, name, a, b, money=False, nd=None, memo=""):
        if a is None:
            return
        if b is not None and nd is not None:
            b = round(b, nd)
        d = (b - a) if b is not None else None
        if b is None:
            j = "자료 없음"
        elif abs(d) < 10 ** (-(nd or 0)) / 2 + 1e-9:
            j, d = "일치", 0.0
        else:
            j = "근소" if abs(d) <= max(abs(a) * 0.001, 1) else "차이"
        rows.append({"구분": group, "항목": name, "마감 보고": a, "앱": b, "차이": d, "판정": j, "메모": memo if j != "일치" else "", "money": money, "_nd": nd or 0})
    pr, sp = P.get("prod", {}), S["prod"]
    add("생산", "수확 병 수 (병)", pr.get("수확병수"), sp.get("수확병수"), nd=0)
    add("생산", "생산 중량 (kg)", pr.get("생산kg"), sp.get("생산kg"), nd=1)
    if pr.get("생산kg") is None and pr.get("생산톤") is not None:
        add("생산", "생산 중량 (톤)", pr.get("생산톤"), sp.get("생산kg") / 1000 if sp.get("생산kg") is not None else None, nd=_nd(pr["생산톤"]))
    add("생산", "생산 박스 수 (박스)", pr.get("생산박스"), sp.get("생산박스"), nd=_nd(pr.get("생산박스", 0)))
    add("생산", "평균 수확 버섯 (g/병)", pr.get("병당g"), sp.get("병당g"), nd=1, memo="앱의 다른 화면(월별 병당 중량)은 날짜별 값의 단순 평균이라 조금 다르게 나옵니다")
    add("생산", "근무일 (일)", pr.get("근무일"), sp.get("근무일"), nd=0)
    sh, ss = P.get("ship", {}), S["ship"]
    add("출하", "출하 합계 (톤)", sh.get("합계톤"), ss.get("합계톤"), nd=_nd(sh.get("합계톤", 0)))
    add("출하", "출하 합계 (박스, 5.1kg)", sh.get("합계박스"), ss.get("합계박스"), nd=_nd(sh.get("합계박스", 0)))
    for c in PACK_CATS:
        a = sh.get("구분톤", {}).get(c)
        if a is not None:
            add("출하", f"{c} (톤)", a, ss["구분톤"].get(c, 0.0), nd=_nd(a) if a else 2)
    sa, sy = P.get("sales", {}), S["sales"]
    add("매출", "총 매출 (원)", sa.get("총매출"), sy.get("총매출"), money=True, nd=0, memo="보고 뒤에 일지의 금액이 고쳐졌거나 보고 때 따로 넣은 값")
    add("매출", "월평균 단가 (원/박스)", sa.get("월평균단가"), sy.get("월평균단가"), money=True, nd=1)
    for c in PACK_CATS:
        a = sa.get("구분", {}).get(c)
        if a is not None:
            add("매출", f"{c} (원)", a, sy["구분"].get(c, 0.0), money=True, nd=0, memo="보고 뒤에 일지의 금액이 고쳐졌거나 보고 때 따로 넣은 값")
    mk, sm = P.get("market", {}), S["market"]
    alias = {"대전중앙청과": "대전중앙", "대전농협(대전공판장)": "대전농협"}
    for name, v in mk.items():
        if not isinstance(v, (list, tuple)) or len(v) < 2:
            continue
        b = sm.get(name) or sm.get(alias.get(name, "")) or next((sm[k] for k in sm if k != "합계" and (k in name or name in k)), None)
        label = "시장 합계" if name == "합계" else name
        add("시장별", f"{label} 금액 (원)", v[0], b[0] if b else (0.0 if name != "합계" else None), money=True, nd=0)
        add("시장별", f"{label} 수량 (박스)", v[1], b[1] if b else (0.0 if name != "합계" else None), money=True, nd=0)
    return pd.DataFrame(rows), P
