# -*- coding: utf-8 -*-
"""배치 사슬·일차별 환경·월별 지표·이상 감시 규칙."""
import re
import numpy as np
import pandas as pd
from . import config as C
from . import etl_env, etl_logs, etl_retort


# ───────────────────────── 같은 자료로 같은 계산을 되풀이하지 않기 (v1.60.0) ─────────────────────────
# 이상 감시·공정 표·배치 보고서·재고 대사가 저마다 ss_batches()·loads_with_cycles()·paengi_chain() 같은 밑계산을 다시 불러,
# 자료가 한 번 들어올 때마다 같은 계산을 3~5번씩 했다(2027-01-01 점검: 미리 계산 100초 가운데 절반).
# _memo 를 붙인 함수는 읽는 자료가 그대로인 동안 결과를 붙들어 두었다가 그대로 돌려준다(받는 쪽이 고쳐도 원본이 안 바뀌게 매번 새로 풀어서 준다).
#   _memo("all")  캐시 폴더의 parquet·json 이 하나라도 바뀌면 다시 계산 — 유니팜 환경·살균솥 기록을 읽는 함수
#   _memo("logs") 일지 parquet(logs_*·날씨 등)·업무일지 내용·전환 표가 바뀔 때만 다시 계산 — 환경·살균솥 기록을 읽지 않는 함수.
#                 환경 자료만 들어온 갱신(하루 대부분)에는 다시 계산하지 않는다.
# 날이 바뀌면 둘 다 다시 계산한다(오늘 날짜를 쓰는 계산이 있어서). 화면에 나오는 값은 전과 같다. 끄려면 config.MEMO = False.
import os as _os, threading as _threading, functools as _functools, datetime as _datetime, hashlib as _hashlib, pickle as _pickle

_MEMO = {}                     # 함수 이름 → (자료 서명, {인자: 결과를 pickle 로 묶은 것})
_MEMO_LOCKS = {}
_MEMO_GUARD = _threading.Lock()
_WL_HASH = {}                  # 업무일지 json (수정시각, 크기) → 내용 지문


def _worklog_mark(path, st):
    """업무일지 캐시는 갱신 때마다 '갱신 시각'만 바뀐 채 다시 쓰인다 → 그 줄을 뺀 내용의 지문으로 바뀌었는지 본다."""
    k = (st.st_mtime_ns, st.st_size)
    if _WL_HASH.get("k") != k:
        with open(path, "rb") as fh:
            b = fh.read()
        head = re.sub(rb'"updated":\s*"[^"]*"', b"", b[:300])
        _WL_HASH.clear()
        _WL_HASH.update(k=k, h=_hashlib.md5(head + b[300:]).hexdigest())
    return _WL_HASH["h"]


def _data_sig(scope="all"):
    """자료 서명. all = 캐시 폴더 바로 아래 parquet·json 의 (이름, 수정시각, 크기). logs = 그중 유니팜 환경(env_*)·살균솥(retort_*) parquet 와
    상태 기록 json 을 뺀 것 + 업무일지는 내용 지문. 둘 다 전환 표(crop_switch.json)와 오늘 날짜를 더한다."""
    sig = []
    try:
        with _os.scandir(C.CACHE_DIR) as it:
            for e in it:
                n = e.name
                if not n.endswith((".parquet", ".json")) or not e.is_file():
                    continue
                s = e.stat()
                if scope == "logs":
                    if n.endswith(".parquet"):
                        if n.startswith(("env_", "retort_")):
                            continue
                    elif n == "worklog.json":
                        sig.append((n, s.st_size, _worklog_mark(e.path, s)))
                        continue
                    else:
                        continue
                sig.append((n, s.st_mtime_ns, s.st_size))
    except OSError:
        pass
    try:
        s = _os.stat(C.CROP_SWITCH_FILE)
        sig.append(("crop_switch", s.st_mtime_ns, s.st_size))
    except (OSError, AttributeError, TypeError):
        pass
    return (scope, _datetime.date.today().isoformat(), tuple(sorted(sig)))


def _memo(scope="all"):
    def deco(fn):
        name = fn.__name__

        @_functools.wraps(fn)
        def inner(*a, **k):
            if not getattr(C, "MEMO", True):
                return fn(*a, **k)
            try:
                key = (a, tuple(sorted(k.items())))
                hash(key)
            except TypeError:                           # 표(DataFrame)를 넘겨받은 호출은 그대로 계산
                return fn(*a, **k)
            with _MEMO_GUARD:
                lock = _MEMO_LOCKS.setdefault(name, _threading.RLock())
            with lock:                                  # 같은 계산을 두 곳에서 동시에 하지 않게(뒤에 온 쪽은 기다렸다 받아 간다)
                try:
                    sig = _data_sig(scope)
                except Exception:
                    return fn(*a, **k)
                hit = _MEMO.get(name)
                if hit and hit[0] == sig and key in hit[1]:
                    return _pickle.loads(hit[1][key])
                r = fn(*a, **k)
                try:
                    blob = _pickle.dumps(r, protocol=_pickle.HIGHEST_PROTOCOL)
                except Exception:
                    return r
                if not hit or hit[0] != sig:
                    hit = (sig, {})
                    _MEMO[name] = hit
                if len(hit[1]) < 16:
                    hit[1][key] = blob
                return r
        return inner
    return deco


ENV_COLS = ["temp", "hum", "co2", "sp_temp", "sp_hum", "sp_co2", "heat", "cool", "humid", "dehum", "co2r",
            "run", "temp_min", "temp_max", "temp_sd", "err", "track_err", "reset_n", "day_last", "가습주기"]


def env_daily():
    d = etl_env.daily_view()
    return apply_crop_switch(d)


# ───────────────────────── 새송이 재배사 → 팽이 전환 (v1.40.0) ─────────────────────────
# 2026-11 새송이 재배를 끝내고 연우 재배사 방을 차례로 팽이로 바꾼다(B01 11/16 부터 하루 한 방).
# 새송이 일지에는 팽이 입상도 '입상 2-1' 로 적혀 새송이 배치처럼 보이므로, 방별 전환일부터는 새송이 자료에서 뺀다.
_SW_RE = re.compile(r"새송이\s*([1-4])\s*-\s*(\d{1,2})\s*번?\s*(?:재배실|방)?\s*팽이\s*([\d,]+)\s*병\s*입상")
_SW_CACHE = {}


def _worklog_paengi_ipsang():
    """업무일지에서 '새송이2-1번 팽이11520병 입상' 같은 줄 → [room, 입상일, 병수, 출처]"""
    from . import etl_worklog
    try:
        recs = etl_worklog.load().get("recs") or []
    except Exception:
        recs = []
    rows = []
    for r in recs:
        for l in (r.get("lines") or []) + (r.get("note") or []):
            for m in _SW_RE.finditer(str(l.get("t", ""))):
                blk = C.SS_BLOCK.get(m.group(1))
                if not blk:
                    continue
                rows.append({"room": f"{blk}{int(m.group(2)):02d}", "입상일": pd.Timestamp(r["d"]).normalize(),
                             "병수": float(m.group(3).replace(",", "")), "출처": "업무일지 " + str(r.get("who") or "")})
    W = pd.DataFrame(rows, columns=["room", "입상일", "병수", "출처"])
    return W.drop_duplicates(["room", "입상일"]).sort_values(["입상일", "room"]).reset_index(drop=True)


def ss_room_code(raw):
    """재배일보 균긁기 시트의 방 칸 '2동8번'·'1동3'·'2-8' → 'B08' (새송이 재배사로 들어간 팽이). 발이실 번호('17')면 None (v1.42.0)."""
    t = str(raw).strip() if raw is not None else ""
    m = re.fullmatch(r"([1-4])\s*(?:동|-)\s*(\d{1,2})\s*(?:번|호|실)?", t)
    if not m or m.group(1) not in C.SS_BLOCK or not (1 <= int(m.group(2)) <= 14):
        return None
    return f"{C.SS_BLOCK[m.group(1)]}{int(m.group(2)):02d}"


def _kwon_ss_scrapes():
    """재배일보 균긁기 가운데 새송이 재배사(전환 방)로 들어간 줄 → [room, 긁기일, 접종일, 균긁기량, 불량] (v1.42.0)"""
    S = etl_logs.load("kwon_scrape_paengi")
    cols = ["room", "긁기일", "접종일", "균긁기량", "불량"]
    if S.empty or "방_raw" not in S or "긁기일" not in S:
        return pd.DataFrame(columns=cols)
    S = S.dropna(subset=["긁기일"]).assign(room=lambda d: d["방_raw"].map(ss_room_code))
    S = S.dropna(subset=["room"])
    for c in cols:
        if c not in S:
            S[c] = np.nan
    return S[cols].reset_index(drop=True)


def crop_switches():
    """방 → 팽이 전환일(그 방에 팽이를 처음 입상한 날). 우선순위: DATA_DIR\\crop_switch.json > config.CROP_SWITCH >
    새송이 일지의 '입상' 가운데 새송이 마지막 입상일(config.SS_LAST_STOCK) 뒤의 것 > 재배일보 균긁기의 '2동8번' 같은 방 >
    업무일지에서 찾은 팽이 입상. 앞 단계에 없는 방만 뒤 단계에서 더한다 (v1.42.0 — 그전에는 표 + 업무일지뿐이라 B08 뒤가 빠졌다).
    crop_switch.json 에서 날짜를 null 로 두면 그 방은 전환에서 뺀다. 원본 캐시·json 이 바뀔 때만 다시 계산한다."""
    import os, json
    from . import etl_worklog
    key = []
    for f in (getattr(etl_worklog, "OUT", None), getattr(C, "CROP_SWITCH_FILE", None), etl_logs._p("ss_events"), etl_logs._p("kwon_scrape_paengi")):
        try:
            key.append(os.path.getmtime(f))
        except Exception:
            key.append(None)
    key = tuple(key) + (tuple(sorted((getattr(C, "CROP_SWITCH", {}) or {}).items())), getattr(C, "SS_LAST_STOCK", None))
    if _SW_CACHE.get("key") == key:
        return dict(_SW_CACHE["map"])
    sw, off = {}, set()
    for rm, d in (getattr(C, "CROP_SWITCH", {}) or {}).items():
        sw[str(rm)] = pd.Timestamp(d).normalize()
    try:
        with open(C.CROP_SWITCH_FILE, encoding="utf-8") as fh:
            for rm, d in (json.load(fh) or {}).items():
                if d:
                    sw[str(rm)] = pd.Timestamp(d).normalize()
                else:
                    sw.pop(str(rm), None); off.add(str(rm))
    except Exception:
        pass
    src = {rm: "전환 표" for rm in sw}
    last = getattr(C, "SS_LAST_STOCK", None)
    if last:                                          # 새송이 재배가 끝난 뒤 새송이 일지에 적힌 입상 = 팽이
        try:
            ev = etl_logs.load("ss_events")
            e = ev[(ev["event"] == "입상") & (ev["date"] > pd.Timestamp(last))] if not ev.empty else ev
            for rm, d in (e.groupby("room")["date"].min().items() if len(e) else []):
                if rm not in sw and rm not in off:
                    sw[str(rm)] = pd.Timestamp(d).normalize(); src[str(rm)] = "새송이 일지"
        except Exception:
            pass
    try:
        K = _kwon_ss_scrapes()
        for rm, d in (K.groupby("room")["긁기일"].min().items() if len(K) else []):
            if rm not in sw and rm not in off:
                sw[rm] = pd.Timestamp(d).normalize(); src[rm] = "재배일보"
    except Exception:
        pass
    W = _worklog_paengi_ipsang()
    for rm, d in (W.groupby("room")["입상일"].min().items() if len(W) else []):
        if rm not in sw and rm not in off:
            sw[rm] = d; src[rm] = "업무일지"
    _SW_CACHE.update(key=key, map=sw, W=W, src=src)
    return dict(sw)


def _after_switch(rooms, dates, sw=None):
    """각 (방, 날짜)가 그 방의 팽이 전환일 이후인가 (numpy bool 배열)"""
    sw = crop_switches() if sw is None else sw
    s = pd.Series(list(rooms), dtype=object).map(sw)
    d = pd.to_datetime(pd.Series(list(dates)))
    return (s.notna() & (d >= pd.to_datetime(s))).to_numpy()


def apply_crop_switch(d):
    """환경 일별표의 crop 을 전환일부터 '팽이'로 (새송이 설정값 미사용 같은 새송이 규칙이 팽이 방에 걸리지 않게)"""
    sw = crop_switches()
    if d is None or d.empty or not sw or "crop" not in d or "room" not in d:
        return d
    m = _after_switch(d["room"], d["date"], sw)
    if m.any():
        d = d.copy(); d.loc[m, "crop"] = "팽이"
    return d


def ss_events_clean(ev=None):
    """새송이 작업 이력에서 팽이로 바뀐 방의 전환일 이후 줄을 뺀다"""
    ev = etl_logs.load("ss_events") if ev is None else ev
    sw = crop_switches()
    if ev.empty or not sw:
        return ev
    return ev[~_after_switch(ev["room"], ev["date"], sw)].reset_index(drop=True)


def ss_daily_clean(d=None):
    """새송이 일별표의 입상 병수에서 팽이 입상분을 뺀다. 그날 입상한 방이 모두 팽이 방이면 새송이 입상 병수는 빈칸,
    일부만 팽이면 방 수 비율로 나눈다. 뺀 병수는 '팽이입상병수' 열에."""
    d = etl_logs.load("ss_daily") if d is None else d
    sw = crop_switches()
    if d.empty or not sw or "입상" not in d or "bottles" not in d:
        return d
    d = d.copy()
    d["팽이입상병수"] = np.nan
    for i, r in d.iterrows():
        raw = r.get("입상")
        if raw is None or (isinstance(raw, float) and pd.isna(raw)):
            continue
        rooms = etl_logs.ss_rooms(raw)
        conv = [x for x in rooms if x in sw and pd.Timestamp(r["date"]) >= sw[x]]
        if not rooms or not conv:
            continue
        b = r["bottles"]
        if pd.isna(b):
            continue
        frac = len(conv) / len(rooms)
        d.at[i, "팽이입상병수"] = b * frac
        d.at[i, "bottles"] = np.nan if frac >= 1 else b * (1 - frac)
    return d


def paengi2_harvests():
    """제2농장(연우 1~4재배사, 새송이에서 전환한 방) 팽이 수확 — '팽이(연우) 일일작업일지' 날짜 시트 + 일별생산일지 (v1.54.0).
    하루 한 줄: [date, 수확방(일지 표기), rooms(['B01', …]), n_rooms, 수확병, 베이비병, 실수확병, 박스, kg, 병당g, 상등급비중, QC, QC일차, QC메모]
    수확이 없는 날(실수확병 0)은 뺀다."""
    cols = ["date", "수확방", "rooms", "n_rooms", "수확병", "베이비병", "실수확병", "박스", "kg", "병당g", "상등급비중", "QC", "QC일차", "QC메모"]
    h = etl_logs.load("paengi2_harvest")
    if h.empty:
        return pd.DataFrame(columns=cols)
    h = h[pd.to_numeric(h["bottles"], errors="coerce").fillna(0) > 0].copy()
    if h.empty:
        return pd.DataFrame(columns=cols)
    d = etl_logs.load("paengi2_daily")
    kg = d.set_index(d["date"].dt.normalize())["total_kg"] if not d.empty else pd.Series(dtype=float)
    q = etl_logs.load("paengi2_qc")
    rows = []
    for _, r in h.sort_values("date").iterrows():
        day = pd.Timestamp(r["date"]).normalize()
        raw = [x.strip() for x in re.split(r"[,，/·\s]+", str(r.get("harvest_rooms") or "")) if x.strip()]
        rooms = [c for c in (ss_room_code(x) for x in raw) if c]
        qq = q[q["date"].dt.normalize() == day] if not q.empty else q
        rows.append({"date": day, "수확방": ", ".join(raw) or None, "rooms": rooms, "n_rooms": len(rooms),
                     "수확병": r.get("harvest_bottles"), "베이비병": r.get("baby_bottles"), "실수확병": r.get("bottles"),
                     "박스": r.get("boxes"), "kg": kg.get(day, np.nan), "병당g": r.get("g_per_bottle"), "상등급비중": r.get("grade_top"),
                     "QC": qq["score"].mean() if len(qq) else np.nan,
                     "QC일차": qq["day_n"].dropna().iloc[0] if len(qq) and qq["day_n"].notna().any() else np.nan,
                     "QC메모": " / ".join(str(x) for x in qq["note"].dropna().unique()) if len(qq) and "note" in qq else None})
    return pd.DataFrame(rows, columns=cols)


def paengi_farm_daily(days=31, today=None):
    """제1농장(진성)·제2농장(연우) 팽이 일별 생산 나란히 — 최근 days일 가운데 생산이 있는 날 (v1.54.0).
    [date, 1농장kg, 1농장병, 1농장병당g, 2농장kg, 2농장병, 2농장병당g, 2농장방, 합계kg, 합계박스(5.1kg), 합계병, 합계병당g]"""
    cols = ["date", "1농장kg", "1농장병", "1농장병당g", "2농장kg", "2농장병", "2농장병당g", "2농장방", "합계kg", "합계박스", "합계병", "합계병당g"]
    d1, h1 = etl_logs.load("paengi_daily"), etl_logs.load("paengi_harvest")
    H2 = paengi2_harvests()
    if d1.empty and H2.empty:
        return pd.DataFrame(columns=cols)
    now = pd.Timestamp(today).normalize() if today is not None else pd.Timestamp.today().normalize()
    lo = now - pd.Timedelta(days=days)
    A1 = pd.DataFrame(columns=["date", "1농장kg"])
    if not d1.empty:
        A1 = d1.assign(date=d1["date"].dt.normalize()).groupby("date")["total_kg"].sum().rename("1농장kg").reset_index()
    if not h1.empty:
        hh = h1.assign(date=h1["date"].dt.normalize())[["date", "bottles", "g_per_bottle"]].rename(columns={"bottles": "1농장병", "g_per_bottle": "1농장병당g"})
        A1 = A1.merge(hh.drop_duplicates("date", keep="last"), on="date", how="outer")
    A2 = H2[["date", "kg", "실수확병", "병당g", "수확방"]].rename(columns={"kg": "2농장kg", "실수확병": "2농장병", "병당g": "2농장병당g", "수확방": "2농장방"}) if not H2.empty \
        else pd.DataFrame(columns=["date", "2농장kg", "2농장병", "2농장병당g", "2농장방"])
    T = A1.merge(A2, on="date", how="outer")
    for c in cols:
        if c not in T:
            T[c] = np.nan
    for c in ("1농장kg", "1농장병", "1농장병당g", "2농장kg", "2농장병", "2농장병당g"):
        T[c] = pd.to_numeric(T[c], errors="coerce")
    T = T[(T["date"] > lo) & (T["date"] <= now) & ((T["1농장kg"].fillna(0) > 0) | (T["2농장kg"].fillna(0) > 0) | (T["2농장병"].fillna(0) > 0))]
    T["합계kg"] = T["1농장kg"].fillna(0) + T["2농장kg"].fillna(0)
    T["합계박스"] = T["합계kg"] / 5.1
    T["합계병"] = T["1농장병"].fillna(0) + T["2농장병"].fillna(0)
    T["합계병당g"] = np.where(T["합계병"] > 0, 1000 * T["합계kg"] / T["합계병"].where(T["합계병"] > 0), np.nan)
    return T[cols].sort_values("date", ascending=False).reset_index(drop=True)


def paengi_in_ss_rooms(env=None, today=None):
    """새송이 재배사로 옮긴 팽이 — 전환 방의 팽이 입상 목록. 새송이 일지의 '입상'(전환일 이후)과 업무일지의
    '…팽이 …병 입상'을 합친다(같은 방 ±1일은 한 건). 병수는 업무일지 > 새송이 일지 순.
    반환 [방, 입상일, 경과일(입상일=1), 병수, 다음입상, 최근온도, 최근습도, 최근CO2, 설정온도, 기록일, 출처]"""
    sw = crop_switches()
    cols = ["방", "입상일", "경과일", "병수", "접종일", "긁기불량", "불량률%", "수확일", "수확병", "병당g", "수확박스", "QC",
            "다음입상", "최근온도", "최근습도", "최근CO2", "설정온도", "기록일", "출처"]
    if not sw:
        return pd.DataFrame(columns=cols)
    W = _SW_CACHE.get("W")
    W = _worklog_paengi_ipsang() if W is None else W
    ev = etl_logs.load("ss_events")
    rows = []
    if not ev.empty:
        e = ev[(ev.event == "입상") & _after_switch(ev["room"], ev["date"], sw)]
        dd = ss_daily_clean()
        per = {}
        if len(dd) and "팽이입상병수" in dd:
            for _, r in dd.dropna(subset=["팽이입상병수"]).iterrows():
                n = len([x for x in etl_logs.ss_rooms(r.get("입상")) if x in sw and pd.Timestamp(r["date"]) >= sw[x]]) or 1
                per[pd.Timestamp(r["date"]).normalize()] = r["팽이입상병수"] / n
        for _, r in e.iterrows():
            d0 = pd.Timestamp(r["date"]).normalize()
            rows.append({"방": r["room"], "입상일": d0, "병수": per.get(d0, np.nan), "출처": "새송이 일지"})
    for _, r in W.iterrows():
        hit = [x for x in rows if x["방"] == r["room"] and abs((x["입상일"] - r["입상일"]).days) <= 1]
        if hit:
            hit[0]["병수"] = r["병수"]; hit[0]["출처"] += " · " + r["출처"]
        else:
            rows.append({"방": r["room"], "입상일": r["입상일"], "병수": r["병수"], "출처": r["출처"]})
    for rm, d in sw.items():                       # 표에만 있고 기록이 없는 전환 방도 한 줄
        if not any(x["방"] == rm for x in rows):
            rows.append({"방": rm, "입상일": d, "병수": np.nan, "출처": "전환 표"})
    K = _kwon_ss_scrapes()                           # 재배일보 균긁기: 병수·불량·접종일 (v1.42.0)
    for x in rows:
        x.update({"접종일": pd.NaT, "긁기불량": np.nan, "불량률%": np.nan})
    for (rm, d), g in (K.groupby(["room", "긁기일"]) if len(K) else []):
        n, bad = g["균긁기량"].sum(min_count=1), g["불량"].sum(min_count=1)
        info = {"접종일": g["접종일"].dropna().min() if g["접종일"].notna().any() else pd.NaT, "긁기불량": bad,
                "불량률%": (bad / (n + bad) * 100) if pd.notna(n) and pd.notna(bad) and (n + bad) > 0 else np.nan}
        hit = [x for x in rows if x["방"] == rm and abs((x["입상일"] - pd.Timestamp(d).normalize()).days) <= 1]
        if hit:
            hit[0].update(info)
            if pd.isna(hit[0]["병수"]) and pd.notna(n):
                hit[0]["병수"] = n
            hit[0]["출처"] += " · 재배일보"
        else:
            rows.append({"방": rm, "입상일": pd.Timestamp(d).normalize(), "병수": n, "출처": "재배일보", **info})
    rows = [x for x in rows if not (x["출처"] == "전환 표" and any(y["방"] == x["방"] and y is not x for y in rows))]
    T = pd.DataFrame(rows).sort_values(["방", "입상일"]).reset_index(drop=True)
    T["다음입상"] = T.groupby("방")["입상일"].shift(-1)
    today = pd.Timestamp(today).normalize() if today is not None else pd.Timestamp.today().normalize()
    end = T["다음입상"].fillna(today + pd.Timedelta(days=1)) - pd.Timedelta(days=1)
    T["경과일"] = [int((min(e_, today) - s).days) + 1 for s, e_ in zip(T["입상일"], end)]
    for c in ("최근온도", "최근습도", "최근CO2", "설정온도"):
        T[c] = np.nan
    T["기록일"] = pd.NaT
    # 수확 연결 (v1.54.0): 제2농장 일일작업일지의 수확 방('2-1' → B01) — 그 방의 입상일 뒤 20일부터 다음 입상 전까지의 수확일.
    # 하루에 여러 방을 같이 수확하면 병·박스는 방 수로 나눈 값(어림), 병당g·QC 는 그날 값.
    T["수확일"] = pd.NaT
    for c in ("수확병", "병당g", "수확박스", "QC"):
        T[c] = np.nan
    try:
        H2 = paengi2_harvests()
    except Exception:
        H2 = pd.DataFrame()
    if len(H2):
        for i, r in T.iterrows():
            lo_, hi_ = r["입상일"] + pd.Timedelta(days=20), end.iloc[i] if pd.notna(T.at[i, "다음입상"]) else r["입상일"] + pd.Timedelta(days=75)
            x = H2[H2["rooms"].map(lambda v: r["방"] in v) & (H2["date"] >= lo_) & (H2["date"] <= hi_)]
            if x.empty:
                continue
            w = 1.0 / x["n_rooms"].clip(lower=1)
            T.at[i, "수확일"] = x["date"].min()
            T.at[i, "수확병"] = (pd.to_numeric(x["실수확병"], errors="coerce") * w).sum()
            T.at[i, "수확박스"] = (pd.to_numeric(x["박스"], errors="coerce") * w).sum()
            kgs = (pd.to_numeric(x["kg"], errors="coerce") * w).sum(min_count=1)
            T.at[i, "병당g"] = 1000 * kgs / T.at[i, "수확병"] if pd.notna(kgs) and T.at[i, "수확병"] > 0 else pd.to_numeric(x["병당g"], errors="coerce").mean()
            T.at[i, "QC"] = pd.to_numeric(x["QC"], errors="coerce").mean()
    env = env_daily() if env is None else env
    if env is not None and not env.empty:
        for i, r in T.iterrows():
            x = env[(env.room == r["방"]) & (env.date >= r["입상일"]) & (env.date <= end.iloc[i])]
            if x.empty:
                continue
            l = x.sort_values("date").iloc[-1]
            T.at[i, "최근온도"] = l.get("temp"); T.at[i, "최근습도"] = l.get("hum"); T.at[i, "최근CO2"] = l.get("co2")
            T.at[i, "설정온도"] = l.get("sp_temp"); T.at[i, "기록일"] = l["date"]
    return T[cols].sort_values(["입상일", "방"]).reset_index(drop=True)


# ───────────────────────── 팽이 ─────────────────────────
def paengi_harvests():
    h = etl_logs.load("paengi_harvest")
    if h.empty:
        return pd.DataFrame()
    rows = []
    for _, r in h.iterrows():
        rooms = [int(x) for x in str(r.harvest_rooms or "").replace("，", ",").split(",") if x.strip().isdigit()]
        for rm in rooms:
            rows.append({"harvest": r.date, "생육실": rm, "n_rooms": len(rooms), "gpb": r.g_per_bottle,
                         "bottles": r.bottles, "grade_top": r.grade_top})
    H = pd.DataFrame(rows)
    q = etl_logs.load("paengi_qc")
    if not q.empty:
        q = q[q.kind == "본수확"].groupby(["date", "room"]).agg(QC=("score", "mean"), QC서식=("fmt", "first"), QC일차=("day_n", "first")).reset_index()
        H = H.merge(q, left_on=["harvest", "생육실"], right_on=["date", "room"], how="left").drop(columns=["date", "room"])
    return H


def qc_lookup(room, d0, d1, near=2):
    """그 방의 QC 점수를 찾는다. 본수확 우선, 없으면 점검수확. 수확일과 정확히 안 맞으면 앞뒤 near일까지 본다.
    반환: (점수, 서식, 종류) — 없으면 (nan, None, None)."""
    q = etl_logs.load("paengi_qc")
    if q.empty:
        return (np.nan, None, None)
    w = q[(q.room == room) & (q.date >= pd.Timestamp(d0) - pd.Timedelta(days=near)) & (q.date <= pd.Timestamp(d1) + pd.Timedelta(days=near))]
    if w.empty:
        return (np.nan, None, None)
    for kind in ("본수확", "점검수확"):
        k = w[w.kind == kind]
        if k.empty:
            continue
        # 수확 구간 안의 값을 먼저, 없으면 가장 가까운 날
        inside = k[(k.date >= pd.Timestamp(d0)) & (k.date <= pd.Timestamp(d1))]
        k = inside if not inside.empty else k.assign(_gap=(k.date - pd.Timestamp(d0)).abs()).nsmallest(1, "_gap")
        return (float(k.score.mean()), k.fmt.dropna().iloc[0] if k.fmt.notna().any() else None, kind)
    return (np.nan, None, None)


def _paengi_scrapes():
    """팽이 균긁기(발이실 입상) 기록: 긁기일·방(발이실)별 배양출고·긁기불량·탱크·접종일_긁기·긁기메모.
    배양소관리(배양센터)가 기본이고, 그 기록이 아직 없는 최근 날짜는 재배일보(재배 관리자)의 균긁기 시트로 메운다 (v1.34.0).
    두 문서의 숫자는 같다(2026년 겹치는 247일 중 출고 96%·불량 98% 일치)."""
    P = etl_logs.load("cult_scrape_paengi")
    S = etl_logs.load("kwon_scrape_paengi")
    if not P.empty:
        P = P.dropna(subset=["긁기일"]).copy()
    if not S.empty:
        S = S.dropna(subset=["긁기일"]).copy()
        if "방_raw" in S:                             # '2동8번'·'1동3' = 새송이 재배사로 들어간 팽이 — 발이실 1·2번으로 읽히지 않게 (v1.42.0)
            S = S[S["방_raw"].map(ss_room_code).isna()]
        new = S[S["긁기일"] > P["긁기일"].max()] if not P.empty else S
        if len(new):
            if "접종일목록" not in new:
                new = new.assign(접종일목록="")
            P = pd.concat([P, new.assign(탱크=None)[["긁기일", "접종일", "접종일목록", "배양출고", "불량", "방", "탱크"]]], ignore_index=True)
    if P.empty:
        return pd.DataFrame(columns=["긁기일", "방", "배양출고", "긁기불량", "탱크", "접종일_긁기", "접종일목록", "긁기메모"])
    P["방"] = pd.to_numeric(P["방"], errors="coerce")
    if "접종일목록" not in P:                       # 옛 캐시(접종일을 첫 날짜만 적어 둔 것)
        P["접종일목록"] = ""
    _first = pd.to_datetime(P["접종일"], errors="coerce").dt.strftime("%Y-%m-%d").fillna("")
    P["접종일목록"] = P["접종일목록"].fillna("").astype(str).replace({"None": "", "nan": ""})
    P["접종일목록"] = P["접종일목록"].where(P["접종일목록"] != "", _first)
    _join = lambda x: ",".join(dict.fromkeys(d for v in x for d in str(v).split(",") if d))
    P = P.groupby(["긁기일", "방"]).agg(배양출고=("배양출고", "sum"), 긁기불량=("불량", "sum"), 탱크=("탱크", "first"), 접종일_긁기=("접종일", "first"),
                                    접종일목록=("접종일목록", _join)).reset_index()
    if not S.empty and "비고" in S:
        m = S.dropna(subset=["비고"]).assign(방=lambda d: pd.to_numeric(d["방"], errors="coerce"))[["긁기일", "방", "비고"]].drop_duplicates(["긁기일", "방"]).rename(columns={"비고": "긁기메모"})
        P = P.merge(m, on=["긁기일", "방"], how="left")
    else:
        P["긁기메모"] = None
    return P


def _paengi_kwonji():
    """팽이 권지(생육실 입실) 기록. 배양소관리가 기본, 아직 안 적힌 최근 날짜는 재배일보의 권지 시트로 메운다 (v1.34.0)."""
    K = etl_logs.load("cult_kwonji")
    Q = etl_logs.load("kwon_kwonji")
    if Q.empty:
        return K
    Q = Q.dropna(subset=["권지일", "생육실"]).copy()
    new = Q[Q["권지일"] > K["권지일"].max()] if not K.empty else Q
    if len(new):
        S = etl_logs.load("kwon_scrape_paengi")
        new = new.copy()
        if not S.empty:      # 권지 시트에는 접종일이 없다 → 같은 발이실의 균긁기 기록에서 가져온다
            inoc = S.assign(방=pd.to_numeric(S["방"], errors="coerce")).dropna(subset=["접종일"]).drop_duplicates(["긁기일", "방"]).set_index(["긁기일", "방"])["접종일"]
            new["접종일"] = [inoc.get((d, r), pd.NaT) for d, r in zip(new["입상일"], new["발이실"])]
        else:
            new["접종일"] = pd.NaT
        new["접종일"] = pd.to_datetime(new["접종일"], errors="coerce")
        cols = [c for c in ["권지일", "접종일", "입상일", "발이실", "생육실", "입상량", "불량", "권지작업량", "_src"] if c in new]
        K = pd.concat([K, new[cols]], ignore_index=True) if not K.empty else new[cols]
    if "비고" in Q:
        m = Q.dropna(subset=["비고"])[["권지일", "생육실", "비고"]].drop_duplicates(["권지일", "생육실"]).rename(columns={"비고": "권지메모"})
        K = K.merge(m, on=["권지일", "생육실"], how="left")
    return K


def scrapes_paengi_raw():
    """팽이 균긁기 줄 단위 원자료: 배양소관리(배양센터)가 기본, 그 마지막 날짜 뒤는 재배일보(재배 관리자)로 잇는다 (v1.41.0).
    경보·월별 불량률·일일 확인·보고서처럼 '최근 것'을 보는 곳에서 쓴다 — 배양소관리의 균긁기·권지 시트는 2026-11 내내 비어 있었다.
    열은 cult_scrape_paengi 와 같다(긁기일·접종일·배양출고·불량·균긁기량·방·탱크…). 방은 숫자."""
    P = etl_logs.load("cult_scrape_paengi")
    S = etl_logs.load("kwon_scrape_paengi")
    if not S.empty and "긁기일" in S:
        S = S.dropna(subset=["긁기일"])
        new = S[S["긁기일"] > P["긁기일"].max()] if (not P.empty and P["긁기일"].notna().any()) else S
        if len(new):
            P = pd.concat([P, new.drop(columns=[c for c in ("비고",) if c in new])], ignore_index=True) if not P.empty else new.copy()
    if not P.empty and "방" in P:
        P = P.copy(); P["방"] = pd.to_numeric(P["방"], errors="coerce")
        if "방_raw" in P:                             # 전환 방 줄: 발이실 번호는 비우고 '재배사' 열에 방 이름 (v1.42.0)
            P["재배사"] = P["방_raw"].map(ss_room_code)
            P.loc[P["재배사"].notna(), "방"] = np.nan
    return P


def kwonji_paengi_raw():
    """팽이 권지 줄 단위 원자료: 배양소관리 + (그 마지막 날짜 뒤) 재배일보 (v1.41.0). 열은 cult_kwonji 와 같다."""
    try:
        return _paengi_kwonji()
    except Exception:
        return etl_logs.load("cult_kwonji")


# ───────────────────────── 균긁기·권지 이력 달력 (v1.47.0) ─────────────────────────
def _room_label(raw, no, base):
    """방 표시. '3동5'·'2동1번'·'1-4' = 새송이 재배사로 들어간 팽이 → '재배사 3-5', 숫자 = '발이실 6'·'생육실 2'. '5,3-4' 처럼 섞여 있으면 둘 다."""
    t = str(raw).strip() if raw is not None and str(raw) not in ("", "nan", "None") else ""
    out = []
    for part in re.split(r"[,/·]\s*", t) if t else []:
        m = re.search(r"(\d)\s*(?:동|-)\s*(\d{1,2})", part)
        if m:
            out.append(f"재배사 {m.group(1)}-{int(m.group(2))}")
        elif re.fullmatch(r"\d{1,2}(?:\.0)?\s*(?:번|호|실)?", part.strip()):
            out.append(f"{base} {int(float(re.sub(r'[^0-9.]', '', part)))}")
        elif part.strip():
            out.append(part.strip())
    if not out and no is not None and pd.notna(no):
        out.append(f"{base} {int(no)}")
    return " · ".join(dict.fromkeys(out))


def defect_rows(kind="균긁기"):
    """균긁기·권지 불량 이력(팽이)을 줄 단위로 — 달력 화면용 (v1.47.0).
    배양소관리(배양센터)와 팽이재배일보(재배 관리자) 두 문서를 날짜별로 견주어, 그날 처리 병수 합이 더 큰 쪽(1% 넘게 차이 날 때),
    같으면 줄이 더 잘게 나뉜 쪽을 쓴다. 12월부터 새송이 재배사로 들어가는 팽이(2동5 등)는 재배일보에만 줄이 따로 있고,
    배양소관리는 한 줄에 합치거나(12/2·12/3) 빠뜨린 날(12/4·12/5·12/7 권지)이 있어서다.
    반환 [날짜, 방, 접종일, 균긁기일(권지만), 처리, 불량, 작업량, 불량률%, 탱크(균긁기만), 비고, 출처,
          발이실·긁기불량률%·긁기불량·긁기기준(권지만 — 그 병을 균긁기했을 때의 불량, v1.50.0)]
    긁기기준: '방' = 같은 균긁기일·같은 발이실(재배사) 줄 / '합친 줄' = 그 방이 다른 방과 한 줄로 적힌 날 /
    '같은 날 … 줄(방 번호가 다르게 적힘)' = 두 문서의 방 번호가 달라 그날 하나뿐인 같은 종류 줄 / '그날 전체' = 그래도 안 맞아 그날 합계."""
    cols = ["날짜", "방", "접종일", "균긁기일", "처리", "불량", "작업량", "불량률%", "탱크", "비고", "출처", "발이실", "긁기불량률%", "긁기불량", "긁기기준"]
    if kind == "균긁기":
        A_, B_ = etl_logs.load("cult_scrape_paengi"), etl_logs.load("kwon_scrape_paengi")
        dcol, qcol, wcol, base = "긁기일", "배양출고", "균긁기량", "발이실"
    else:
        A_, B_ = etl_logs.load("cult_kwonji"), etl_logs.load("kwon_kwonji")
        dcol, qcol, wcol, base = "권지일", "입상량", "권지작업량", "생육실"

    def norm(X, src):
        if X is None or X.empty or dcol not in X:
            return pd.DataFrame(columns=cols)
        X = X.dropna(subset=[dcol]).copy()
        X = X[pd.to_numeric(X[qcol], errors="coerce").fillna(0) > 0]
        g = lambda c: X[c] if c in X else pd.Series([None] * len(X), index=X.index)
        no = pd.to_numeric(g("방" if kind == "균긁기" else "생육실"), errors="coerce")
        raw = g("방_raw")
        out = pd.DataFrame({"날짜": pd.to_datetime(X[dcol]).dt.normalize(),
                            "방": [_room_label(r, n, base) for r, n in zip(raw, no)],
                            "접종일": pd.to_datetime(g("접종일"), errors="coerce"),
                            "균긁기일": pd.to_datetime(g("입상일"), errors="coerce") if kind != "균긁기" else pd.NaT,
                            "처리": pd.to_numeric(X[qcol], errors="coerce"), "불량": pd.to_numeric(g("불량"), errors="coerce").fillna(0),
                            "작업량": pd.to_numeric(g(wcol), errors="coerce"),
                            "탱크": g("탱크") if kind == "균긁기" else None, "비고": g("비고"), "출처": src})
        if kind != "균긁기":
            out["_bal"] = [_room_label(r, n, "발이실") for r, n in zip(g("발이실_raw"), pd.to_numeric(g("발이실"), errors="coerce"))]
        return out

    Ca, Kw = norm(A_, "배양소관리"), norm(B_, "재배일보")
    S = defect_rows("균긁기") if kind != "균긁기" else None
    if kind != "균긁기" and len(Kw):          # 재배일보 권지 시트에는 접종일이 없다 → 같은 균긁기일·방의 균긁기 줄에서
        look = {(d, r): i for d, r, i in zip(S["날짜"], S["방"], S["접종일"]) if pd.notna(i)}
        day1 = S.dropna(subset=["접종일"]).groupby("날짜")["접종일"].agg(lambda x: x.iloc[0] if x.nunique() == 1 else pd.NaT)
        Kw["접종일"] = [look.get((d, b), day1.get(d, pd.NaT)) if pd.notna(d) else pd.NaT for d, b in zip(Kw["균긁기일"], Kw["_bal"])]
    ta, tk = Ca.groupby("날짜")["처리"].agg(["sum", "size"]), Kw.groupby("날짜")["처리"].agg(["sum", "size"])
    use_k = set()
    for d in tk.index:
        if d not in ta.index:
            use_k.add(d); continue
        sa, sk = ta.at[d, "sum"], tk.at[d, "sum"]
        if sk > sa * 1.01 or (abs(sk - sa) <= sa * 0.01 and tk.at[d, "size"] > ta.at[d, "size"]):
            use_k.add(d)
    K2 = Kw[Kw["날짜"].isin(use_k)].copy()
    if kind == "균긁기" and len(K2) and len(Ca):   # 탱크 번호는 배양소관리에만 있다 → 그날 것을 붙인다
        tank = Ca.dropna(subset=["탱크"]).groupby("날짜")["탱크"].agg(lambda x: ", ".join(dict.fromkeys(str(v) for v in x)))
        K2["탱크"] = K2["날짜"].map(tank)
    T = pd.concat([Ca[~Ca["날짜"].isin(use_k)], K2], ignore_index=True)
    if T.empty:
        return pd.DataFrame(columns=cols)
    T["불량률%"] = 100 * T["불량"] / T["처리"]
    T["발이실"], T["긁기불량률%"], T["긁기불량"], T["긁기기준"] = None, np.nan, np.nan, None
    if kind != "균긁기" and S is not None and len(S):     # 권지 줄마다 그 병의 균긁기 불량 (v1.50.0)
        T["발이실"] = T["_bal"] if "_bal" in T else None
        by_day = {d: g for d, g in S.groupby("날짜")}
        out = []
        for d, bal in zip(T["균긁기일"], T["발이실"]):
            g = by_day.get(d) if pd.notna(d) else None
            if g is None:
                out.append((np.nan, np.nan, None)); continue
            want = set(str(bal).split(" · ")) if bal else set()
            hit, how = None, None
            if want:
                same = g[g["방"] == bal]
                part = g[g["방"].map(lambda x: want <= set(str(x).split(" · ")))]
                if len(same):
                    hit, how = same, "방"
                elif len(part):
                    hit, how = part, "합친 줄"
            if hit is None and want:                 # 방 번호가 두 문서에서 다르게 적힌 날(예: 2-3 ↔ 2-4): 그날 같은 종류(재배사/발이실) 줄이 하나뿐이면 그 줄
                kind_of = lambda x: "재배사" if str(x).startswith("재배사") else "발이실"
                same_kind = g[g["방"].map(kind_of) == kind_of(bal)]
                if len(same_kind) == 1 and " · " not in str(same_kind["방"].iloc[0]):
                    hit, how = same_kind, f"같은 날 {same_kind['방'].iloc[0]} 줄(방 번호가 다르게 적힘)"
            if hit is None:
                hit, how = g, "그날 전체"
            q, b = hit["처리"].sum(), hit["불량"].sum()
            out.append((100 * b / q if q else np.nan, b, how))
        T["긁기불량률%"], T["긁기불량"], T["긁기기준"] = [x[0] for x in out], [x[1] for x in out], [x[2] for x in out]
    return T[cols].sort_values(["날짜", "방"]).reset_index(drop=True)


def defect_daily(kind="균긁기"):
    """날짜별 합계 [날짜, 처리, 불량, 불량률%, 방, 접종일, 탱크, 줄수, 출처]"""
    T = defect_rows(kind)
    if T.empty:
        return pd.DataFrame(columns=["날짜", "처리", "불량", "불량률%", "방", "접종일", "탱크", "줄수", "출처"])
    j = lambda x: " · ".join(dict.fromkeys(str(v) for v in x if v is not None and str(v) not in ("", "nan", "None", "NaT")))
    D = T.groupby("날짜").agg(처리=("처리", "sum"), 불량=("불량", "sum"), 방=("방", j),
                             접종일=("접종일", lambda x: j(pd.Timestamp(v).strftime("%m/%d") for v in x.dropna())),
                             탱크=("탱크", j), 줄수=("처리", "size"), 출처=("출처", "first")).reset_index()
    D["불량률%"] = 100 * D["불량"] / D["처리"]
    return D


@_memo("logs")
def paengi_chain():
    """권지 일지 기준 사슬: 접종 → 균긁기(발이실 입상) → 권지(생육실 입실) → 수확."""
    K = _paengi_kwonji()
    if K.empty:
        return pd.DataFrame()
    K = K.dropna(subset=["권지일", "입상일", "생육실"]).copy()
    K["생육실"] = K["생육실"].astype(int)
    P = _paengi_scrapes()
    if not P.empty:
        K = K.merge(P, left_on=["입상일", "발이실"], right_on=["긁기일", "방"], how="left").drop(columns=["긁기일", "방"], errors="ignore")
    J = etl_logs.load("cult_inoc")
    if not J.empty:
        J = J[J["품목"] == "팽이"].groupby("일자").agg(접종량=("접종량", "sum"), 접종손실=("손실", "sum")).reset_index()
        K = K.merge(J, left_on="접종일", right_on="일자", how="left").drop(columns=["일자"], errors="ignore")
    K["긁기불량률%"] = 100 * K["긁기불량"] / K["배양출고"]
    K["권지불량률%"] = 100 * K["불량"] / K["입상량"]
    K["접종손실률%"] = 100 * K["접종손실"] / (K["접종량"] + K["접종손실"])
    K["배양일수"] = (K["입상일"] - K["접종일"]).dt.days
    K["발이실체류"] = (K["권지일"] - K["입상일"]).dt.days
    H0 = etl_logs.load("paengi_harvest")
    if not H0.empty:                                   # 일지가 있는 기간만
        K = K[K["권지일"] >= H0.date.min() - pd.Timedelta(days=30)]
    K = K.sort_values(["권지일", "생육실"]).reset_index(drop=True)
    K["bid"] = ["P" + d.strftime("%y%m%d") + f"-{r:02d}" for d, r in zip(K["권지일"], K["생육실"])]
    # 수확 연결: 같은 생육실, 권지일 이후 4~25일 안의 첫 수확 구간
    H = paengi_harvests()
    if not H.empty:
        H = H.sort_values("harvest")
        link = []
        for _, b in K.iterrows():
            h = H[(H["생육실"] == b["생육실"]) & (H.harvest >= b["권지일"] + pd.Timedelta(days=4)) & (H.harvest <= b["권지일"] + pd.Timedelta(days=25))]
            if h.empty:
                continue
            # 연속된 수확일만(다음 배치 수확과 섞이지 않게: 첫 수확 후 6일 이내)
            h = h[h.harvest <= h.harvest.min() + pd.Timedelta(days=6)]
            single = h[h.n_rooms == 1]
            qc_v, qc_f, qc_k = (h.QC.mean() if "QC" in h else np.nan), (h["QC서식"].dropna().iloc[0] if "QC서식" in h and h["QC서식"].notna().any() else None), ("본수확" if "QC" in h and h.QC.notna().any() else None)
            if pd.isna(qc_v):                      # 수확일에 본수확 QC가 없으면 점검수확·앞뒤 날짜에서 찾는다
                qc_v, qc_f, qc_k = qc_lookup(b["생육실"], h.harvest.min(), h.harvest.max())
            link.append({"bid": b.bid, "수확시작": h.harvest.min(), "수확종료": h.harvest.max(), "수확일수": len(h), "QC종류": qc_k,
                         "병당중량": single.gpb.mean() if len(single) else np.nan, "단일방수확": len(single) > 0,
                         "병당중량_합산": h.gpb.mean(), "합산방수": int(h.n_rooms.max()), "실수확병수": h.bottles.sum(), "상등급비중": h.grade_top.mean(),
                         "QC": qc_v, "QC서식": qc_f})
        if link:
            K = K.merge(pd.DataFrame(link), on="bid", how="left")
    if "병당중량" in K:
        # 표시용 병당중량: 그 방만 수확한 날 값이 있으면 그것, 없으면 같은 날 함께 수확한 방들의 평균(일지가 방별로 나누지 않음)
        K["병당중량_표시"] = K["병당중량"].where(K["단일방수확"].fillna(False), K["병당중량_합산"])
        K["중량기준"] = np.where(K["단일방수확"].fillna(False), "단일방", np.where(K["병당중량_합산"].notna(), K["합산방수"].fillna(0).astype(int).astype(str) + "방 합산", "—"))
    else:
        K["병당중량_표시"], K["중량기준"] = np.nan, "—"
    K["생육실체류"] = (K["수확시작"] - K["권지일"]).dt.days if "수확시작" in K else np.nan
    K["총일수"] = (K["수확시작"] - K["입상일"]).dt.days if "수확시작" in K else np.nan
    K["season"] = K["입상일"].dt.month.map(C.SEASON)
    K["month"] = K["입상일"].dt.strftime("%Y-%m")
    K["완결"] = K["수확시작"].notna() if "수확시작" in K else False
    return grade_batches(K, "팽이")


def grade_batches(df, crop):
    """배치 종합평가 — QC 점수·불량률·병당중량 셋을 '같은 계절의 수확 완료 배치'와 견주어 매긴다.
    열 추가: 종합점수(정렬용 합성값), 계절상위%·계절순위·계절배치수, 종합평가(좋음/보통/미흡 — 같은 계절·같은 QC서식 안 순위 1/4 기준), QC판정(품질 기준서 앵커 절대 판정, 팽이 서식 B), 평가근거.
      팽이   : QC(100점) ↑ · 긁기불량률%+권지불량률% ↓ · 병당중량_표시(g) ↑
      새송이 : QC종합(50점) ↑ · 균긁기 불량률(긁기불량_방/배양출고_방) ↓ · 병당g ↑
    점수 = 세 지표의 백분위(불량률은 낮을수록 높게)를 같은 비중(1/3)으로 평균. 셋 다 있는 배치만 점수를 준다(빠지면 '—').
    같은 계절끼리 비교하는 이유: 여름 배치는 QC·중량이 전반적으로 낮아서 전체와 견주면 늘 '미흡'이 되기 때문.
    등급: 같은 계절 순위 상위 25% 안이면 좋음, 하위 25% 안이면 미흡, 그 사이 보통."""
    if df is None or df.empty:
        return df
    df = df.copy()
    num = lambda c: pd.to_numeric(df[c], errors="coerce") if c in df else pd.Series(np.nan, index=df.index)
    if crop == "팽이":
        qc = num("QC")
        b1, b2 = num("긁기불량률%"), num("권지불량률%")
        bad = b1.fillna(0) + b2.fillna(0)
        bad[b1.isna() & b2.isna()] = np.nan
        wt = num("병당중량_표시")
        qc_txt = lambda v: f"QC {v:.1f}"
    else:
        qc = num("QC종합")
        out, nb = num("배양출고_방"), num("긁기불량_방")
        bad = 100 * nb / out.where(out > 0)
        wt = num("병당g")
        qc_txt = lambda v: f"QC {v:.0f}/50"
    done = df["완결"].fillna(False).astype(bool) if "완결" in df else pd.Series(True, index=df.index)
    season = df["season"].fillna("") if "season" in df else pd.Series("", index=df.index)
    # QC 서식이 바뀌면(팽이: 2026-06-19 A→B) 점수 수준이 달라 서로 견줄 수 없다. 같은 계절이라도 서식이 같은 배치끼리만 견준다.
    fmt = df["QC서식"].fillna("") if "QC서식" in df else pd.Series("", index=df.index)
    group = season + "|" + fmt
    qc_p = pd.Series(np.nan, index=df.index); bad_p = pd.Series(np.nan, index=df.index); wt_p = pd.Series(np.nan, index=df.index)
    score = pd.Series(np.nan, index=df.index)
    rank_in = pd.Series(np.nan, index=df.index); n_in = pd.Series(np.nan, index=df.index)
    basis = pd.Series("", index=df.index, dtype=object)
    refkey = pd.Series("", index=df.index, dtype=object)       # 비교군을 이룬 '계절|QC서식' 묶음 (앞 계절과 합치면 둘)
    full = qc.notna() & bad.notna() & wt.notna()
    PREV = {"봄": "겨울", "여름": "봄", "가을": "여름", "겨울": "가을"}
    MIN_N = 8
    # 계절이 막 바뀌면 같은 계절 완료 배치가 몇 개 안 돼 순위를 못 매긴다 → 그 계절 배치가 MIN_N 개 될 때까지는 바로 앞 계절(같은 서식)과 합쳐 견준다.
    #  앞 계절 배치들의 등급은 바꾸지 않는다(그 배치들은 자기 계절끼리 매긴 그대로).
    for g in group.unique():
        tgt = done & (group == g)
        if not tgt.any():
            continue
        se, fm = (g.split("|", 1) + [""])[:2]
        ref = tgt
        refkey[tgt] = g
        if (tgt & full).sum() < MIN_N and se in PREV:
            ref = done & group.isin([g, PREV[se] + "|" + fm])
            basis[tgt] = f"{PREV[se]}·{se}"
            refkey[tgt] = PREV[se] + "|" + fm + "+" + g
        p_ = {}
        for nm, v, hi in (("qc", qc, True), ("bad", bad, False), ("wt", wt, True)):
            r = v[ref]
            p_[nm] = (r.rank(pct=True) * 100 if hi else 100 - r.rank(pct=True) * 100) if r.notna().sum() >= 5 else pd.Series(np.nan, index=r.index)
        qc_p[tgt] = p_["qc"][tgt]; bad_p[tgt] = p_["bad"][tgt]; wt_p[tgt] = p_["wt"][tgt]
        sc = (p_["qc"] + p_["bad"] + p_["wt"]) / 3          # 셋 다 있어야 '종합'
        score[tgt] = sc[tgt]
        ok = sc.notna()
        if ok.any():
            rk = sc[ok].rank(ascending=False, method="min")
            hit = tgt & ok.reindex(df.index, fill_value=False)
            rank_in[hit] = rk.reindex(df.index)[hit]; n_in[hit] = int(ok.sum())
    df["종합점수"] = score.round(0)          # 정렬용 합성값(세 백분위 평균). 화면에는 안 보인다
    df["비교군키"] = refkey
    df["계절순위"] = rank_in; df["계절배치수"] = n_in
    top = (100 * rank_in / n_in).round(0)
    df["계절상위%"] = top
    # 등급: 같은 계절 상위 1/4 = 좋음, 하위 1/4 = 미흡
    df["종합평가"] = np.where(top.isna(), "—", np.where(top <= 25, "좋음", np.where(top > 75, "미흡", "보통")))
    # 품질 기준서 앵커로 만든 QC 절대 판정 (config.QC_BANDS, 서식별). 앵커가 없는 서식은 '—'
    bands = getattr(C, "QC_BANDS", {})
    def _qc_band(v, f):
        if pd.isna(v) or f not in bands:
            return "—"
        for lo, name in bands[f]:
            if v >= lo:
                return name
        return bands[f][-1][1]
    df["QC판정"] = [_qc_band(v, f) for v, f in zip(qc, fmt)] if crop == "팽이" else "—"
    why = []
    for i in df.index:
        parts = []
        if pd.notna(qc_p[i]):
            parts.append(f"{qc_txt(qc[i])} (상위 {max(1, 100 - qc_p[i]):.0f}%)")
        if pd.notna(bad_p[i]):
            parts.append(f"불량 {bad[i]:.2f}% (상위 {max(1, 100 - bad_p[i]):.0f}%)")
        if pd.notna(wt_p[i]):
            parts.append(f"병당 {wt[i]:.0f}g (상위 {max(1, 100 - wt_p[i]):.0f}%)")
        if pd.notna(rank_in[i]):
            parts.append((f"{basis[i]} 합쳐서(이번 계절 배치가 아직 적음)" if basis[i] else "같은 계절") + f"{'·같은 QC서식' if fmt[i] else ''} {int(n_in[i])}개 중 {int(rank_in[i])}위")
        why.append(" · ".join(parts) if parts else "")
    df["평가근거"] = why
    return df


def paengi_export_candidates(K=None, today=None, look_back=20, notes=None):
    """수확 예정 방의 예상 QC — 수출 포장에 쓸 방을 미리 고르기 위한 표 (v1.34.0). 반환: (표, 정보 dict).
    근거: QC 서식 B(2026-06-19~) 완료 배치에서 본수확 QC 는 균긁기 불량률·권지 불량률과 뚜렷이 반비례한다(순위상관 -0.6 안팎, 같은 달 안에서도 같다).
    이 둘은 수확 2~4주 전에 이미 적히므로, 같은 서식의 완료 배치로 'QC = a + b·log(1+긁기불량%) + c·log(1+권지불량%)' 를 맞춰 예상 QC 를 낸다.
      · 생육실 단계(권지 끝남): 두 불량률 모두 사용 · 발이실 단계(권지 전): 긁기 불량률만 사용(잠정)
      · 후보 구분(예상 QC 를 품질 기준서의 '보통' 기준선과 견줌 — 서식 B 는 79점): 기준선+1 이상 = 추천, 기준선-1 미만 = 비추천, 그 사이 보통
        불량률 말고는 수확 전에 QC 를 가르는 신호를 찾지 못했다(배양·발이·생육 환경 평균, 배양일수, 방 번호 모두 잔차와 상관 0.2 미만).
        그래서 '추천' 방끼리의 예상 QC 0.몇 점 차이는 뜻이 없다 — 이 표는 '피해야 할 방'을 가려내는 용도다.
    정보 dict 의 검증값은 '그 시점까지의 자료만으로 맞춘 식'으로 뒤 배치를 차례로 예상해 본 결과(실제 QC 와 견줌)다.
    한계: 생육실에서 생기는 문제(환경 사고·병해·키 편차)는 이 식이 모른다 — 수확 첫날 QC 가 나오면 그 값이 우선이다."""
    K = paengi_chain() if K is None else K
    cols = ["단계", "생육실", "발이실", "균긁기일", "권지일", "예상수확", "남은일", "긁기불량률%", "권지불량률%", "예상QC", "예상판정", "수출후보", "실제QC", "메모", "bid"]
    info = {"ok": False, "why": ""}
    if K is None or K.empty or "QC" not in K:
        info["why"] = "팽이 배치(권지·수확·QC) 자료가 없습니다."
        return pd.DataFrame(columns=cols), info
    today = pd.Timestamp(today).normalize() if today is not None else pd.Timestamp.now().normalize()
    done = K[K["완결"].fillna(False) & K["QC"].notna()].sort_values("권지일")
    if done.empty:
        info["why"] = "QC 가 적힌 완료 배치가 없습니다."
        return pd.DataFrame(columns=cols), info
    fmt = done["QC서식"].dropna().iloc[-1] if done["QC서식"].notna().any() else None
    T = (done[done["QC서식"] == fmt] if fmt is not None else done).copy()
    T = T[T["권지불량률%"].notna()]
    if len(T) < 25:
        info["why"] = f"같은 QC 서식({fmt})의 완료 배치가 {len(T)}개뿐이라 아직 예상할 수 없습니다(25개 필요)."
        return pd.DataFrame(columns=cols), info
    med1 = float(np.log1p(T["긁기불량률%"]).median())
    lg = lambda v: np.log1p(pd.to_numeric(v, errors="coerce").clip(lower=0))
    T["x1"] = lg(T["긁기불량률%"]).fillna(med1); T["x2"] = lg(T["권지불량률%"])

    def fit(d, both=True):
        X = np.c_[np.ones(len(d)), d["x1"].values] if not both else np.c_[np.ones(len(d)), d["x1"].values, d["x2"].values]
        return np.linalg.lstsq(X, d["QC"].values.astype(float), rcond=None)[0]

    def pred(b, x1, x2=None):
        return b[0] + b[1] * x1 + (b[2] * x2 if len(b) > 2 and x2 is not None else 0.0)

    bands = getattr(C, "QC_BANDS", {}).get(fmt)
    ok_line = float(bands[1][0]) if bands and len(bands) > 1 else float(T["QC"].median())     # '보통' 이상 기준(서식 B: 79) — 없으면 중앙값
    hi, lo = ok_line + 1.0, ok_line - 1.0
    grade = lambda v: "추천" if v >= hi else ("비추천" if v < lo else "보통")

    # 검증: 그때까지 수확이 끝난 배치만으로 식을 맞춰 다음 배치를 예상(walk-forward)
    V = []
    Tr = T.reset_index(drop=True)
    for i in range(30, len(Tr)):
        tr = Tr[Tr["수확종료"] < Tr.loc[i, "권지일"]]
        if len(tr) < 25:
            continue
        b = fit(tr)
        p = float(pred(b, Tr.loc[i, "x1"], Tr.loc[i, "x2"]))
        p1 = float(pred(fit(tr, both=False), Tr.loc[i, "x1"]))
        V.append({"p": p, "qc": float(Tr.loc[i, "QC"]), "g": grade(p), "g1": grade(p1)})
    V = pd.DataFrame(V)
    b2, b1 = fit(T), fit(T, both=False)
    info.update({"ok": True, "fmt": fmt, "n": int(len(T)), "ok_line": float(ok_line), "coef": [float(x) for x in b2],
                 "기간": (T["권지일"].min(), T["권지일"].max()), "hi": hi, "lo": lo})
    if len(V) >= 15:
        g = lambda k: V[V.g == k]
        info.update({"val_n": int(len(V)), "mae": float((V.p - V.qc).abs().mean()),
                     "추천_n": int(len(g("추천"))), "추천_ok%": float(100 * (g("추천").qc >= ok_line).mean()) if len(g("추천")) else np.nan,
                     "추천_평균": float(g("추천").qc.mean()) if len(g("추천")) else np.nan,
                     "보통_ok%": float(100 * (g("보통").qc >= ok_line).mean()) if len(g("보통")) else np.nan,
                     "비추천_n": int(len(g("비추천"))), "비추천_ok%": float(100 * (g("비추천").qc >= ok_line).mean()) if len(g("비추천")) else np.nan,
                     "비추천_평균": float(g("비추천").qc.mean()) if len(g("비추천")) else np.nan,
                     "보통_n": int(len(g("보통"))),
                     "잠정추천_n": int((V.g1 == "추천").sum()), "잠정추천_ok%": float(100 * (V[V.g1 == "추천"].qc >= ok_line).mean()) if (V.g1 == "추천").any() else np.nan})
    span = pd.to_numeric(done.tail(30)["총일수"], errors="coerce").dropna()
    days = int(round(span.median())) if len(span) else 28

    def band(v):
        if not bands or pd.isna(v):
            return "—"
        for lo_, name in bands:
            if v >= lo_:
                return name
        return bands[-1][1]

    rows = []
    memo_of = lambda b: " / ".join(str(b.get(k)) for k in ("긁기메모", "권지메모") if b.get(k) is not None and str(b.get(k)) not in ("nan", "None", ""))
    # ① 생육실에 있는 방(권지 끝남, 수확 전) ② 수확 중이거나 방금 끝난 방(실제 QC 가 나온 방)
    cur = K[(K["권지일"] >= today - pd.Timedelta(days=look_back)) & (K["권지일"] <= today)].sort_values("권지일")
    for _, b in cur.iterrows():
        started = pd.notna(b.get("수확시작"))
        if started and b["수확종료"] < today - pd.Timedelta(days=1):
            continue
        x1 = float(lg(pd.Series([b.get("긁기불량률%")])).fillna(med1).iloc[0]); x2 = float(lg(pd.Series([b.get("권지불량률%")])).iloc[0])
        p = float(pred(b2, x1, x2)) if not np.isnan(x2) else float(pred(b1, x1))
        est = b["입상일"] + pd.Timedelta(days=days)
        rows.append({"단계": "수확 중" if started else "생육실", "생육실": f"생육실{int(b['생육실']):02d}", "발이실": f"{int(b['발이실'])}" if pd.notna(b.get("발이실")) else "—",
                     "균긁기일": b["입상일"], "권지일": b["권지일"], "예상수확": b["수확시작"] if started else est, "남은일": int(((b["수확시작"] if started else est) - today).days),
                     "긁기불량률%": b.get("긁기불량률%"), "권지불량률%": b.get("권지불량률%"), "예상QC": p,
                     "수출후보": (grade(float(b["QC"])) + "(실측)") if started and pd.notna(b.get("QC")) else grade(p),
                     "실제QC": b.get("QC") if started else np.nan, "메모": memo_of(b), "bid": b["bid"]})
    # ③ 발이실에 있는 방(균긁기만 끝남) — 생육실은 1→12 순서로 돌아가므로 다음 차례를 '예상'으로 적는다
    P = _paengi_scrapes()
    if not P.empty:
        used = set(zip(K["입상일"], K["발이실"]))
        last_in = K["입상일"].max()
        nxt = int(K.sort_values("권지일")["생육실"].iloc[-1])
        W = P[(P["긁기일"] > last_in) & (P["긁기일"] >= today - pd.Timedelta(days=look_back + 5)) & (P["긁기일"] <= today) & (P["배양출고"] > 0)].sort_values("긁기일")
        for _, r in W.iterrows():
            if (r["긁기일"], r["방"]) in used:
                continue
            nxt = nxt % 12 + 1
            rate = 100 * r["긁기불량"] / r["배양출고"] if r["배양출고"] else np.nan
            x1 = float(np.log1p(rate)) if pd.notna(rate) else med1
            p = float(pred(b1, x1))
            est = r["긁기일"] + pd.Timedelta(days=days)
            rows.append({"단계": "발이실", "생육실": f"생육실{nxt:02d}(예상)", "발이실": f"{int(r['방'])}" if pd.notna(r["방"]) else "—", "균긁기일": r["긁기일"], "권지일": pd.NaT,
                         "예상수확": est, "남은일": int((est - today).days), "긁기불량률%": rate, "권지불량률%": np.nan, "예상QC": p,
                         "수출후보": grade(p) + "(잠정)", "실제QC": np.nan,
                         "메모": str(r.get("긁기메모")) if r.get("긁기메모") is not None and str(r.get("긁기메모")) not in ("nan", "None") else "", "bid": ""})
    if notes:                                              # 업무일지에 이 배치를 가리켜 적은 이슈 글(paengi_issue_notes)을 메모에 붙인다
        for x in rows:
            uid = x["bid"] or (f"발이실{int(x['발이실']):02d}({x['균긁기일']:%m/%d} 긁기)" if str(x["발이실"]).isdigit() else "")
            nt = notes.get(uid)
            if nt:
                x["메모"] = (x["메모"] + " / " if x["메모"] else "") + "일지: " + nt
    D = pd.DataFrame(rows, columns=[c for c in cols if c != "예상판정"])
    if not D.empty:
        D["예상판정"] = D["예상QC"].map(band)
        D = D.sort_values(["예상수확", "균긁기일"]).reset_index(drop=True)[cols]
    else:
        D = pd.DataFrame(columns=cols)
    info["수확일수"] = days
    return D, info


def paengi_batch_env(K=None, env=None):
    """배치 × 일차(입상일=1일차) 환경. 발이실 구간과 생육실 구간을 이어 붙인다."""
    K = paengi_chain() if K is None else K
    env = env_daily() if env is None else env
    if K.empty or env.empty:
        return pd.DataFrame()
    e = env[env.farm == "1433"].set_index(["room", "date"])
    cult = cult_env_daily(env)
    rows = []
    for _, b in K.iterrows():
        end = b["수확종료"] if pd.notna(b.get("수확종료")) else b["권지일"] + pd.Timedelta(days=14)
        segs = []
        if pd.notna(b.get("접종일")) and not cult.empty:          # 배양 구간(배양실1·2 평균, 방 배정 기록 없음)
            for d in pd.date_range(b["접종일"], b["입상일"] - pd.Timedelta(days=1)):
                if d in cult.index:
                    r = cult.loc[d]
                    rec = {"bid": b.bid, "phase": "배양", "room": "배양실(평균)", "date": d, "cday": (d - b["입상일"]).days + 1}
                    rec.update({c: r[c] for c in ENV_COLS if c in r})
                    rows.append(rec)
        if pd.notna(b["발이실"]):
            segs.append((f"발이실{int(b['발이실']):02d}", b["입상일"], b["권지일"] - pd.Timedelta(days=1), "발이실"))
        segs.append((f"생육실{int(b['생육실']):02d}", b["권지일"], end, "생육실"))
        for room, d0, d1, phase in segs:
            for d in pd.date_range(d0, d1):
                if (room, d) in e.index:
                    r = e.loc[(room, d)]
                    rec = {"bid": b.bid, "phase": phase, "room": room, "date": d, "cday": (d - b["입상일"]).days + 1}
                    rec.update({c: r[c] for c in ENV_COLS if c in r})
                    rows.append(rec)
    return pd.DataFrame(rows)


def cult_env_daily(env=None):
    """배양실1·2 의 날짜별 평균 환경(운전중 기준)."""
    env = env_daily() if env is None else env
    if env.empty:
        return pd.DataFrame()
    c = env[env.room.isin(["배양실1", "배양실2"])]
    if c.empty:
        return pd.DataFrame()
    # 가습주기 같은 글자 열은 평균을 낼 수 없으므로 숫자 열만 고른다
    cols = [x for x in ENV_COLS if x in c and pd.api.types.is_numeric_dtype(c[x])]
    return c.groupby("date")[cols].mean()


def cult_env_monthly(env=None):
    """배양실 방별 월 평균 환경."""
    env = env_daily() if env is None else env
    if env.empty:
        return pd.DataFrame()
    c = env[env.room.isin(["배양실1", "배양실2", "냉각1실", "냉각실2"])].copy()
    c["m"] = c.date.dt.strftime("%Y-%m")
    g = c.groupby(["room", "m"]).agg(temp=("temp", "mean"), temp_min=("temp_min", "min"), temp_max=("temp_max", "max"),
                                    hum=("hum", "mean"), co2=("co2", "mean"), sp_temp=("sp_temp", "median"), track_err=("track_err", "mean")).reset_index()
    return g


# ───────────────────────── 새송이 ─────────────────────────
@_memo("logs")
def ss_batches():
    ev = ss_events_clean()                 # 팽이로 바뀐 방의 전환일 이후 입상·작업은 뺀다 (v1.40.0)
    daily = ss_daily_clean()
    if ev.empty:
        return pd.DataFrame()
    ips = ev[ev.event == "입상"].groupby("date").room.count().rename("n_rooms")
    daily = daily.merge(ips, left_on="date", right_index=True, how="left")
    daily["bottles_per_room"] = daily.bottles / daily.n_rooms
    bpr = daily.set_index("date")["bottles_per_room"]
    B = []
    for room, g in ev.sort_values(["date", "event"]).groupby("room"):
        starts = g[g.event == "입상"].date.tolist()
        for i, s in enumerate(starts):
            nxt = starts[i + 1] if i + 1 < len(starts) else pd.NaT
            w = g[(g.date >= s) & ((g.date < nxt) if pd.notna(nxt) else True)]
            h = w[w.event == "수확"].date
            rec = {"bid": "S" + s.strftime("%y%m%d") + "-" + room, "room": room, "block": room[0], "입상일": s,
                   "season": C.SEASON[s.month], "month": s.strftime("%Y-%m"), "bottles": bpr.get(s, np.nan),
                   "뒤집기": w[w.event == "뒤집기"].date.min(), "솎기": w[w.event == "솎기"].date.min(),
                   "수확시작": h.min(), "수확종료": h.max(), "수확일수": h.nunique(),
                   "폐상": w[w.event == "폐상"].date.min(), "탈병": w[w.event == "탈병"].date.min(), "재입상": nxt,
                   # 일지에 적힌 작업 날짜 전부 (솎기는 하루~이틀, 수확은 여러 날)
                   "작업일": {e_: sorted(set(w[w.event == e_].date)) for e_ in ("뒤집기", "솎기", "수확", "폐상", "탈병")}}
            for k in ("뒤집기", "솎기", "수확시작", "수확종료", "폐상", "탈병", "재입상"):
                rec[k + "_d"] = (rec[k] - s).days if pd.notna(rec[k]) else np.nan
            rec["완결"] = pd.notna(rec["수확시작"])
            B.append(rec)
    B = pd.DataFrame(B).sort_values(["입상일", "room"]).reset_index(drop=True)
    S = etl_logs.load("cult_scrape_ss")
    if not S.empty and "방" in S:
        rows = []
        for _, r in S.dropna(subset=["긁기일"]).iterrows():
            for rm in etl_logs.ss_rooms(r.get("방_raw") if "방_raw" in S else None) or []:
                rows.append({"room": rm, "긁기일": r["긁기일"], "접종일": r["접종일"], "배양출고_방": r["배양출고"], "긁기불량_방": r["불량"]})
        if rows:
            M = pd.DataFrame(rows).drop_duplicates(["room", "긁기일"])
            B = B.merge(M, on="room", how="left")
            ok = (B["긁기일"] - B["입상일"]).dt.days.abs() <= 1
            B.loc[~ok, ["긁기일", "접종일", "배양출고_방", "긁기불량_방"]] = np.nan
            B = B.sort_values("긁기일", na_position="first").drop_duplicates("bid", keep="last").sort_values(["입상일", "room"]).reset_index(drop=True)
            B["배양일수"] = (B["입상일"] - B["접종일"]).dt.days
    B = _ss_attach_room_yield(B)
    G = grade_batches(B, "새송이")
    # 수확은 끝났는데 평가가 비어 있는 배치: 왜 비었는지(포장 진행 중·QC 미입력·불량 기록 없음) 적고 '대기'로 표시
    today = pd.Timestamp.today().normalize()
    for i in G.index[(G["종합평가"] == "—") & G["완결"].fillna(False)]:
        r = G.loc[i]; why = []
        pe = r.get("포장종료")
        if pd.isna(r.get("병당g")):
            why.append(f"포장 {pd.Timestamp(pe):%m/%d} 끝나면 수확량 반영" if pd.notna(pe) and pd.Timestamp(pe) > today else "수확량(생산량 파일) 미입력")
        if pd.isna(r.get("QC종합")):
            why.append("QC 미입력")
        if pd.isna(r.get("긁기불량_방")):
            why.append("균긁기 불량 기록 없음")
        if why:
            G.at[i, "종합평가"] = "대기"
            G.at[i, "평가근거"] = "평가 대기 — " + " · ".join(why)
    return G


SS_QC_COLS = ["생육", "대모양", "갓상태", "병해", "생산량점"]


def _ss_attach_room_qc(B):
    """정규철 '생산량' 파일의 실별QC(2026-03~) → 방 단위 수확kg·병당g·QC 점수.
    '새송이 방별 포장량'(2025-10~2026-04)이 없는 구간을 메운다. 이미 값이 있으면 덮어쓰지 않는다."""
    Q = etl_logs.load("ss_room_qc")
    if B.empty or Q.empty:
        return B
    Q = Q.dropna(subset=["입상일", "room"]).sort_values("입상일")
    today = pd.Timestamp.today().normalize()
    for c in ["QC종합"] + SS_QC_COLS:
        if c not in B:
            B[c] = np.nan
    for c in ("솎기_QC", "포장종료"):
        if c not in B:
            B[c] = pd.Series(pd.NaT, index=B.index, dtype="datetime64[ns]")
    for c in ("발이메모", "QC비고"):
        if c not in B:
            B[c] = pd.Series([None] * len(B), index=B.index, dtype=object)
    for i, b in B.iterrows():
        m = Q[(Q.room == b.room) & ((Q["입상일"] - b["입상일"]).dt.days.abs() <= 1)]
        if m.empty:
            continue
        q = m.iloc[0]
        if pd.isna(B.at[i, "입상병수_방별"]):
            B.at[i, "입상병수_방별"] = q["입상병수"]
        # 포장이 끝나지 않은 배치의 수확량은 집계 중(부분값)이라 쓰지 않는다
        done_pack = pd.notna(q.get("포장종료")) and pd.Timestamp(q["포장종료"]) <= today
        if pd.isna(B.at[i, "수확kg"]) and pd.notna(q["수확kg"]) and done_pack:
            B.at[i, "수확kg"] = q["수확kg"]
            B.at[i, "병당g"] = q["병당g"]
        for c in ["QC종합"] + SS_QC_COLS:
            B.at[i, c] = q.get(c)
        B.at[i, "발이메모"] = q.get("발이메모"); B.at[i, "QC비고"] = q.get("비고")
        B.at[i, "솎기_QC"] = pd.to_datetime(q.get("솎기"), errors="coerce")
        B.at[i, "포장종료"] = pd.to_datetime(q.get("포장종료"), errors="coerce")
    return B


def _ss_attach_room_yield(B):
    """방별 포장량 자료(새송이 방별 포장량.xlsx)가 있으면 배치별 실제 수확 kg·병당g를 붙인다.
    배치 창: 입상일 ~ (재입상 전날 | 입상+20일). 자료가 없는 배치는 NaN.
    그 뒤 정규철 실별QC 자료로 빈 구간을 메운다(_ss_attach_room_qc)."""
    for c in ("수확kg", "미니kg", "병당g", "미니비중%", "입상병수_방별"):
        B[c] = np.nan
    P = etl_logs.load("ss_room_pack")
    if B.empty:
        return B
    if P.empty:
        return _ss_attach_weather(_ss_attach_room_qc(B))
    P = P.dropna(subset=["date"]).sort_values("date")
    p_max = P.date.max()
    I = etl_logs.load("ss_room_in")
    for i, b in B.iterrows():
        end = b["재입상"] - pd.Timedelta(days=1) if pd.notna(b["재입상"]) else b["입상일"] + pd.Timedelta(days=20)
        end = min(end, b["입상일"] + pd.Timedelta(days=20))
        if end > p_max or b["입상일"] < P.date.min():       # 자료 범위를 벗어난(부분 집계) 배치는 제외
            continue
        w = P[(P.room == b.room) & (P.date >= b["입상일"]) & (P.date <= end)]
        if not I.empty:
            m = I[(I.room == b.room) & ((I["입상일"] - b["입상일"]).dt.days.abs() <= 1)]
            if len(m):
                B.at[i, "입상병수_방별"] = m["입상병수"].iloc[0]
        if w.empty:
            continue
        kg, mini = w.kg.sum(), w["미니kg"].sum()
        B.at[i, "수확kg"], B.at[i, "미니kg"] = kg, mini
        B.at[i, "미니비중%"] = 100 * mini / kg if kg else np.nan
        bottles = B.at[i, "입상병수_방별"] if pd.notna(B.at[i, "입상병수_방별"]) else b.get("bottles")
        if bottles and bottles > 0 and kg > 0:
            B.at[i, "병당g"] = 1000 * kg / bottles
    return _ss_attach_weather(_ss_attach_room_qc(B))


def _ss_attach_weather(B):
    """입상~수확종료 구간의 바깥 기온 평균·비 온 일수. 계절 효과를 배치 단위로 보기 위한 변수."""
    W = weather_daily()
    if B.empty or W.empty:
        return B
    w = W.set_index("date")[["외기온", "비"]]
    tt, rr = [], []
    for _, b in B.iterrows():
        end = b["수확종료"] if pd.notna(b.get("수확종료")) else b["입상일"] + pd.Timedelta(days=16)
        x = w.reindex(pd.date_range(b["입상일"], end))
        tt.append(x["외기온"].mean()); rr.append(x["비"].sum())
    B = B.copy(); B["외기온"] = tt; B["비일수"] = rr
    return B


def ss_batch_env(B=None, env=None):
    B = ss_batches() if B is None else B
    env = env_daily() if env is None else env
    if B.empty or env.empty:
        return pd.DataFrame()
    e = env[env.farm.isin(["1377", "1378"])].set_index(["room", "date"])
    cult = cult_env_daily(env)
    rows = []
    for _, b in B.iterrows():
        if pd.notna(b.get("접종일")) and not cult.empty:
            for d in pd.date_range(b["접종일"], b["입상일"] - pd.Timedelta(days=1)):
                if d in cult.index:
                    r = cult.loc[d]
                    rec = {"bid": b.bid, "phase": "배양", "room": "배양실(평균)", "date": d, "cday": (d - b["입상일"]).days}
                    rec.update({c: r[c] for c in ENV_COLS if c in r})
                    rows.append(rec)
        end = b["재입상"] - pd.Timedelta(days=1) if pd.notna(b["재입상"]) else b["입상일"] + pd.Timedelta(days=20)
        end = min(end, b["입상일"] + pd.Timedelta(days=20))
        # 폐상(또는 탈병)한 날까지만 — 그 뒤는 빈 방이거나 다음 배치 준비라 이 배치 기록이 아니다 (v1.23.3).
        # 마지막 수확보다 앞선 폐상·탈병은 앞 배치 것이 섞인 것이라 뺀다. 기록이 없으면 마지막 수확 다음 날까지.
        if pd.notna(b.get("수확종료")):
            he = pd.Timestamp(b["수확종료"])
            J = b.get("작업일") if isinstance(b.get("작업일"), dict) else {}
            cand = list(J.get("폐상", [])) + list(J.get("탈병", [])) + [b.get("폐상"), b.get("탈병")]
            clean = [pd.Timestamp(x) for x in cand if pd.notna(x) and pd.Timestamp(x) >= he]
            end = min(end, min(clean) if clean else he + pd.Timedelta(days=1))
        for d in pd.date_range(b["입상일"], end):
            if (b.room, d) in e.index:
                r = e.loc[(b.room, d)]
                cd = (d - b["입상일"]).days
                ph = "미완" if not b["완결"] else ("입상~뒤집기" if cd < (b["뒤집기_d"] if pd.notna(b["뒤집기_d"]) else 7)
                                              else "뒤집기~솎기" if cd < (b["솎기_d"] if pd.notna(b["솎기_d"]) else 11)
                                              else "솎기~수확" if cd < b["수확시작_d"] else "수확" if cd <= b["수확종료_d"] else "정리")
                rec = {"bid": b.bid, "phase": ph, "room": b.room, "date": d, "cday": cd, "작업": ss_day_task(b, d)}
                rec.update({c: r[c] for c in ENV_COLS if c in r})
                rows.append(rec)
    return pd.DataFrame(rows)


def ss_day_task(b, d):
    """새송이 배치의 그날 작업 (일지에 적힌 날짜 그대로): 입상 / 뒤집기 / 솎기 / 수확 / 폐상·탈병 / 생육.
    예) 0일 입상 → 1~5일 생육 → 6일 뒤집기 → 7~11일 생육 → 12일 솎기(이틀이면 12·13일) → 13~14일 생육 → 15일~ 수확."""
    d = pd.Timestamp(d).normalize()
    if d == pd.Timestamp(b["입상일"]).normalize():
        return "입상"
    J = b.get("작업일") if isinstance(b.get("작업일"), dict) else {}
    hit = [e_ for e_ in ("뒤집기", "솎기", "수확") if any(pd.Timestamp(x).normalize() == d for x in J.get(e_, []))]
    if hit:
        return "·".join(hit)
    last_h = max(J.get("수확", []) or [pd.NaT]) if J.get("수확") else pd.NaT
    if pd.notna(last_h) and d > pd.Timestamp(last_h):
        if any(pd.Timestamp(x).normalize() == d for x in J.get("폐상", []) + J.get("탈병", [])):
            return "폐상·탈병"
        return "수확 후"
    return "생육"


# ───────────────────────── 공통 ─────────────────────────
def profile(batch_env, bids=None, max_day=None, min_day=None):
    """일차별 평균 곡선."""
    e = batch_env if bids is None else batch_env[batch_env.bid.isin(bids)]
    if max_day is not None:
        e = e[e.cday <= max_day]
    if min_day is not None:
        e = e[e.cday >= min_day]
    if e.empty:
        return pd.DataFrame()
    g = e.groupby("cday").agg(n=("bid", "nunique"), temp=("temp", "mean"), sp_temp=("sp_temp", "mean"), hum=("hum", "mean"),
                              sp_hum=("sp_hum", "mean"), co2=("co2", "mean"), sp_co2=("sp_co2", "mean"),
                              cool=("cool", "mean"), heat=("heat", "mean"), humid=("humid", "mean"), co2r=("co2r", "mean"))
    return g.reset_index()


def paengi_monthly():
    d = etl_logs.load("paengi_daily")
    h = etl_logs.load("paengi_harvest")
    q = etl_logs.load("paengi_qc")
    if d.empty:
        return pd.DataFrame()
    d["m"] = d.date.dt.strftime("%Y-%m")
    out = d.groupby("m").agg(생산kg=("total_kg", "sum"), 입상병수=("ipsang", "sum"), 생산일=("total_kg", lambda s: (s.fillna(0) > 0).sum())).reset_index()
    # 제2농장(연우 1~4재배사) — 생산kg·입상병수는 두 농장 합, 제2농장 몫은 따로 열로 (v1.54.0). 병당중량·상등급비중·QC 는 제1농장 그대로.
    d2 = etl_logs.load("paengi2_daily")
    if not d2.empty and (pd.to_numeric(d2["total_kg"], errors="coerce").fillna(0).sum() > 0 or pd.to_numeric(d2["ipsang"], errors="coerce").fillna(0).sum() > 0):
        d2["m"] = d2.date.dt.strftime("%Y-%m")
        g2 = d2.groupby("m").agg(_kg2=("total_kg", "sum"), _ip2=("ipsang", "sum")).reset_index()
        H2 = paengi2_harvests()
        if len(H2):
            H2 = H2.assign(m=H2["date"].dt.strftime("%Y-%m"))
            hb = H2.groupby("m").agg(_b2=("실수확병", "sum")).reset_index()
            g2 = g2.merge(hb, on="m", how="left")
        else:
            g2["_b2"] = np.nan
        out = out.merge(g2, on="m", how="outer").sort_values("m").reset_index(drop=True)
        out["제2농장kg"] = out["_kg2"].fillna(0)
        out["생산kg"] = out["생산kg"].fillna(0) + out["제2농장kg"]
        out["입상병수"] = out["입상병수"].fillna(0) + out["_ip2"].fillna(0)
        out["병당중량(2농장)"] = np.where(out["_b2"].fillna(0) > 0, 1000 * out["_kg2"] / out["_b2"].where(out["_b2"] > 0), np.nan)
        out = out.drop(columns=["_kg2", "_ip2", "_b2"])
        out.loc[out["제2농장kg"] <= 0, "제2농장kg"] = np.nan
    if not h.empty:
        h["m"] = h.date.dt.strftime("%Y-%m")
        hh = h.groupby("m").agg(병당중량=("g_per_bottle", "mean"), 상등급비중=("grade_top", "mean")).reset_index()
        out = out.merge(hh, on="m", how="left")
    if not q.empty:
        q["m"] = q.date.dt.strftime("%Y-%m")
        for f in ("A", "B"):
            qq = q[(q.kind == "본수확") & (q.fmt == f)].groupby("m").score.mean().rename(f"QC(서식{f})").reset_index()
            out = out.merge(qq, on="m", how="left")
    return out.rename(columns={"m": "월"})


def ss_monthly(B=None):
    d = ss_daily_clean()                   # 입상 병수에서 팽이 입상분 제외 (v1.40.0)
    k = etl_logs.load("ss_kgcat")
    B = ss_batches() if B is None else B
    if d.empty:
        return pd.DataFrame()
    d["m"] = d.date.dt.strftime("%Y-%m")
    out = d.groupby("m").agg(생산kg=("kg", "sum"), 입상병수=("bottles", "sum")).reset_index()
    if not k.empty:
        k["m"] = k.date.dt.strftime("%Y-%m")
        kk = k.groupby("m").agg(kg=("kg", "sum"), 파지=("파지", "sum"), 미니=("미니", "sum"), 깎기=("깎기", "sum")).reset_index()
        for c in ("파지", "미니", "깎기"):
            kk[c + "%"] = 100 * kk[c] / kk.kg
        out = out.merge(kk[["m", "파지%", "미니%", "깎기%"]], on="m", how="left")
    if not B.empty:
        c = B[B["완결"]].copy()
        c["hm"] = c["수확시작"].dt.strftime("%Y-%m")
        # 그 달에 수확 시작한 배치의 입상 병수 ↔ 그 달 생산 kg (일 합계는 방별 분리가 안 되므로 월 단위만)
        kg = d.groupby("m").kg.sum()
        bb = c.groupby("hm").agg(수확배치=("bid", "count"), 배치병수=("bottles", "sum"), 수확소요일=("수확일수", "mean"), 재입상간격=("재입상_d", "mean")).reset_index().rename(columns={"hm": "m"})
        bb["병당g"] = [1000 * kg.get(m, np.nan) / b if b else np.nan for m, b in zip(bb.m, bb.배치병수)]
        out = out.merge(bb, on="m", how="left")
    return out.rename(columns={"m": "월"})


def cult_monthly():
    J = etl_logs.load("cult_inoc"); P = scrapes_paengi_raw(); S = etl_logs.load("cult_scrape_ss"); K = kwonji_paengi_raw()
    rows = []

    def add(df, dcol, bad, den, label):
        if df.empty:
            return
        x = df.dropna(subset=[dcol]).copy(); x = x[x[den] > 0]
        x["m"] = x[dcol].dt.strftime("%Y-%m")
        g = x.groupby("m").agg(처리=(den, "sum"), 불량=(bad, "sum")).reset_index()
        g["항목"] = label; g["비율%"] = 100 * g.불량 / g.처리
        rows.append(g)
    if not J.empty:
        J["입병량"] = J["접종량"] + J["손실"]
        add(J[J.품목 == "팽이"], "일자", "손실", "입병량", "접종손실(팽이)")
        add(J[J.품목 == "새송이"], "일자", "손실", "입병량", "접종손실(새송이)")
    add(P, "긁기일", "불량", "배양출고", "균긁기불량(팽이)")
    add(S, "긁기일", "불량", "배양출고", "균긁기불량(새송이)")
    add(K, "권지일", "불량", "입상량", "권지불량(팽이)")
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def tank_rank(ref_date=None):
    """팽이 액탱크별 균긁기 불량률 순위. 복수 탱크 배치는 병수를 균등 배분. 열: 배치, 불량률%, 단독배치, 단독불량률%, 최근90일%, 월평균대비pp"""
    import re
    P = etl_logs.load("cult_scrape_paengi")
    if P.empty or "탱크" not in P:
        return pd.DataFrame()
    P = P.dropna(subset=["긁기일", "배양출고", "탱크"])
    rows = []
    for _, r in P.iterrows():
        tanks = [t for t in re.split(r"[,/ ]+", str(r["탱크"])) if t.strip().isdigit()]
        for t in tanks:
            rows.append({"탱크": int(t), "긁기일": r["긁기일"], "출고": r["배양출고"] / len(tanks), "불량": (r["불량"] or 0) / len(tanks),
                         "단독": len(tanks) == 1, "월": r["긁기일"].strftime("%Y-%m")})
    T = pd.DataFrame(rows)
    if T.empty:
        return T
    today = pd.Timestamp(ref_date) if ref_date else T["긁기일"].max()
    m = T.groupby("월").apply(lambda d: 100 * d["불량"].sum() / d["출고"].sum()).rename("월평균")
    T = T.merge(m, left_on="월", right_index=True)
    T["상대"] = 100 * T["불량"] / T["출고"] - T["월평균"]
    g = T.groupby("탱크").agg(배치=("긁기일", "count"), 출고=("출고", "sum"), 불량=("불량", "sum"), 월평균대비pp=("상대", "mean"))
    g["불량률%"] = 100 * g["불량"] / g["출고"]
    s1 = T[T["단독"]].groupby("탱크").agg(단독배치=("긁기일", "count"), o=("출고", "sum"), b=("불량", "sum"))
    g["단독배치"] = s1["단독배치"]; g["단독불량률%"] = 100 * s1.b / s1.o
    rc = T[T["긁기일"] >= today - pd.Timedelta(days=90)].groupby("탱크").agg(o=("출고", "sum"), b=("불량", "sum"))
    g["최근90일%"] = 100 * rc.b / rc.o
    g = g[["배치", "불량률%", "단독배치", "단독불량률%", "최근90일%", "월평균대비pp"]].round(2).sort_values("불량률%", ascending=False)
    g.attrs["period"] = (T["긁기일"].min().date(), T["긁기일"].max().date())
    return g


# ───────────────────────── 원가 ─────────────────────────
# 월말보고서(권석현)에 실린 병당 원가 — 앱 산식 검증용 참고값 (원/병)
REPORT_COST = {
    ("2026-04", "팽이"): {"원재료비": 135.29, "연료비": 21.68, "배양전기": 22.86, "생육전기": 24.64, "합계": 204.47},
    ("2026-05", "팽이"): {"원재료비": 135.58, "연료비": 21.66, "배양전기": 22.82, "생육전기": 23.42, "합계": 203.48},
    ("2026-06", "팽이"): {"원재료비": 138.64, "연료비": 23.07, "배양전기": 25.66, "생육전기": 29.82, "합계": 217.19},
    ("2026-07", "팽이"): {"원재료비": 143.20, "연료비": 22.67, "배양전기": 25.79, "생육전기": 34.09, "합계": 225.75},
    ("2026-08", "팽이"): {"원재료비": 145.78, "연료비": 24.74, "배양전기": 32.47, "생육전기": 38.78, "합계": 241.77},
    ("2026-04", "새송이"): {"원재료비": 123.93, "연료비": 21.68, "배양전기": 22.86, "생육전기": 26.62, "합계": 195.09},
    ("2026-05", "새송이"): {"원재료비": 123.61, "연료비": 21.66, "배양전기": 22.82, "생육전기": 18.87, "합계": 186.96},
    ("2026-06", "새송이"): {"원재료비": 125.55, "연료비": 23.07, "배양전기": 25.66, "생육전기": 21.24, "합계": 195.52},
    ("2026-07", "새송이"): {"원재료비": 130.00, "연료비": 22.67, "배양전기": 25.79, "생육전기": 26.46, "합계": 204.92},
    ("2026-08", "새송이"): {"원재료비": 132.73, "연료비": 24.74, "배양전기": 32.47, "생육전기": 35.40, "합계": 225.34},
    ("2026-01", "팽이"): {"원재료비": 131.17}, ("2026-01", "새송이"): {"원재료비": 119.39},
}


def _meter_role(name):
    for k, v in C.METER_ROLE.items():
        if k in str(name):
            return v
    return "기타"


def cost_monthly():
    """월·작물별 병당 원가 (원/병): 원재료비 + 연료비(LPG·경유, 공통) + 배양전기(공통) + 생육전기(작물별).
    입병수·작물별 재료비는 원재료입고.xlsx 블록 값을 우선 쓰고, 없으면 재배일보 입병수와 최근 배합비(kg/입병일)로 추정한다."""
    M, MB, BT, EL, FU = (etl_logs.load(k) for k in ("materials", "materials_block", "bottling", "electric", "fuel"))
    if M.empty:
        return pd.DataFrame(), pd.DataFrame()
    crops = ("팽이", "새송이")
    # 1) 입병수·입병일수
    bot = {}
    if not BT.empty:
        BT = BT.copy(); BT["month"] = BT["date"].dt.strftime("%Y-%m")
        for (m, c), g in BT.groupby(["month", "crop"]):
            bot[(m, c)] = {"입병수": g.bottles.sum(), "입병일수": g["date"].nunique(), "src": "재배일보"}
    if not MB.empty:
        for _, r in MB.iterrows():
            for c in crops:
                n, d = r.get(f"{c}_입병수"), r.get(f"{c}_입병일수")
                cur = bot.get((r.month, c), {})
                if pd.notna(n) and n:
                    cur = {"입병수": n, "입병일수": d if pd.notna(d) else cur.get("입병일수"), "src": "원재료입고"}
                elif pd.notna(d) and d and cur:
                    cur = {**cur, "입병일수": d}
                if cur:
                    bot[(r.month, c)] = cur
    # 2) 작물별 재료비: 파일 값 우선, 없으면 최근 배합비(kg/입병일)×입병일수×단가
    recipe = {}
    Ms = M.sort_values("month")
    for (m, item), g in Ms.groupby(["month", "item"]):
        r = g.iloc[-1]
        for c in crops:
            kg, d = r.get(f"{c}_kg"), bot.get((m, c), {}).get("입병일수")
            if pd.notna(kg) and kg and d:
                recipe[(c, item)] = (m, kg / d)          # 가장 최근 달 값이 남는다
    mat = {}
    for m, g in Ms.groupby("month"):
        for c in crops:
            won = g[f"{c}_원"].dropna()
            kgs = g[[f"{c}_kg", "단가"]].dropna()
            if len(won):
                mat[(m, c)] = {"원재료비_원": float(won.sum()), "src": "원재료입고(원)"}
            elif len(kgs):
                mat[(m, c)] = {"원재료비_원": float((kgs[f"{c}_kg"] * kgs["단가"]).sum()), "src": "원재료입고(kg×단가)"}
            else:
                d = bot.get((m, c), {}).get("입병일수")
                if not d:
                    continue
                tot = 0.0; ok = False
                for _, r in g.iterrows():
                    rc = recipe.get((c, r["item"]))
                    if rc and pd.notna(r["단가"]):
                        tot += rc[1] * d * r["단가"]; ok = True
                if ok:
                    mat[(m, c)] = {"원재료비_원": tot, "src": "배합비 추정"}
    # 3) 연료·전기 (월 합계)
    fuel = {}
    if not FU.empty:
        FU = FU.copy(); FU["month"] = FU["date"].dt.strftime("%Y-%m")
        fuel = {m: v for m, v in FU.groupby("month").amount.sum().items() if v and v > 0}   # 단가 미입력(금액 0)인 달은 제외
    elec = {}
    if not EL.empty:
        EL = EL.copy(); EL["role"] = EL.meter.map(_meter_role)
        for (m, role), g in EL.groupby(["month", "role"]):
            elec[(m, role)] = float(g.cost.fillna(0).sum())
    # 4) 합치기
    rows = []
    months = sorted({m for m, _ in mat} | {m for m, _ in bot})
    for m in months:
        n_tot = sum(bot.get((m, c), {}).get("입병수", 0) or 0 for c in crops)
        for c in crops:
            b = bot.get((m, c))
            if not b or not b.get("입병수"):
                continue
            n = b["입병수"]
            rec = {"월": m, "작물": c, "입병수": n, "입병일수": b.get("입병일수"), "입병수출처": b["src"]}
            mt = mat.get((m, c))
            rec["원재료비_원"] = mt["원재료비_원"] if mt else np.nan
            rec["원재료비"] = rec["원재료비_원"] / n if mt else np.nan
            rec["재료비출처"] = mt["src"] if mt else "—"
            f = fuel.get(m)
            rec["연료비_원"] = f if f is not None else np.nan
            rec["연료비"] = f / n_tot if (f is not None and n_tot) else np.nan
            cc = elec.get((m, "배양공통"))
            rec["배양전기_원"] = cc if cc is not None else np.nan
            rec["배양전기"] = cc / n_tot if (cc is not None and n_tot) else np.nan
            gc = elec.get((m, f"{c}생육"))
            rec["생육전기_원"] = gc if gc is not None else np.nan
            rec["생육전기"] = gc / n if gc is not None else np.nan
            parts = [rec["원재료비"], rec["연료비"], rec["배양전기"], rec["생육전기"]]
            rec["합계"] = sum(parts) if all(pd.notna(x) for x in parts) else np.nan
            ref = REPORT_COST.get((m, c))
            rec["보고서_합계"] = ref.get("합계") if ref else np.nan
            rec["보고서_원재료비"] = ref.get("원재료비") if ref else np.nan
            rows.append(rec)
    out = pd.DataFrame(rows)
    price = M.pivot_table(index="month", columns="item", values="단가", aggfunc="last") if not M.empty else pd.DataFrame()
    return out, price


# ───────────────────────── 재고 대사 ─────────────────────────
LEDGER_KEY = {"팽이": ["spec", "grade", "cust"], "새송이": ["name", "spec", "grade", "cust"]}


@_memo("logs")
def stock_recon(crop):
    """입출고 원장 대사. 반환: (월별표, 월초조정 상세, 일별 음수잔고, 무가출고)
    월별표: 기초재고·입고·출고·계산기말 = 기초+입고−출고, 다음달기초, 월초조정 = 다음달기초 − 계산기말(실사·정정분), 기말재고일수."""
    L = etl_logs.load("ledger")
    if L.empty:
        return (pd.DataFrame(),) * 4
    L = L[L.crop == crop].copy()
    if L.empty:
        return (pd.DataFrame(),) * 4
    key = [k for k in LEDGER_KEY[crop] if k in L.columns]
    L["kg"] = pd.to_numeric(L["kg"], errors="coerce").fillna(0)
    IN, OUT = ("재고", "입고", "매입", "실사"), ("출고", "클레임출고", "기타출고", "폐기")
    months = sorted(L.month.unique())
    rows, items, neg = [], [], []
    for i, m in enumerate(months):
        g = L[L.month == m]
        op = g[g.type == "재고"].groupby(key).kg.sum()
        inn = g[g.type.isin(IN) & (g.type != "재고")].groupby(key).kg.sum()
        out = g[g.type.isin(OUT)].groupby(key).kg.sum()
        calc = op.add(inn, fill_value=0).sub(out, fill_value=0)
        days = g[g.type.isin(OUT)].date.nunique()
        avg = out.sum() / days if days else np.nan
        rec = {"월": m, "기초재고": op.sum(), "입고": inn.sum(), "출고": out.sum(), "계산기말": calc.sum(), "일평균출고": avg,
               "기말재고일수": calc.sum() / avg if avg else np.nan, "다음달기초": np.nan, "월초조정": np.nan, "조정률%": np.nan}
        if i + 1 < len(months):
            nxt = L[L.month == months[i + 1]]
            op2 = nxt[nxt.type == "재고"].groupby(key).kg.sum()
            d = pd.DataFrame({"계산기말": calc, "다음달기초": op2}).fillna(0)
            d["조정"] = d["다음달기초"] - d["계산기말"]
            rec.update({"다음달기초": op2.sum(), "월초조정": d["조정"].sum(), "조정률%": 100 * d["조정"].sum() / inn.sum() if inn.sum() else np.nan,
                        "항목별조정절대합": d["조정"].abs().sum()})
            for k, r in d[d["조정"].abs() > 1].iterrows():
                items.append({"월": m, **dict(zip(key, k if isinstance(k, tuple) else (k,))), "계산기말": r["계산기말"], "다음달기초": r["다음달기초"], "조정": r["조정"]})
        rows.append(rec)
        # 일별 음수 잔고 (출고가 장부 재고를 초과)
        for k, gg in g.groupby(key):
            bal = 0.0
            for d0, dd in gg.sort_values("date").groupby("date"):
                bal += dd[dd.type.isin(IN)].kg.sum() - dd[dd.type.isin(OUT)].kg.sum()
                if bal < -1:
                    neg.append({"월": m, "날짜": d0, **dict(zip(key, k if isinstance(k, tuple) else (k,))), "장부잔고kg": round(bal, 1)})
    R = pd.DataFrame(rows).round(1)
    o = L[L.type.isin(OUT)].copy(); o["amt"] = pd.to_numeric(o["amt"], errors="coerce").fillna(0)
    unp = o[o.amt <= 0][["month", "date", "type", "cust", "sub", "grade", "spec", "box", "kg", "note"]].rename(
        columns={"month": "월", "date": "날짜", "type": "구분", "cust": "거래처", "sub": "거래처세부", "grade": "등급", "spec": "규격", "box": "박스", "note": "비고"})
    return R, pd.DataFrame(items).round(1), pd.DataFrame(neg), unp


# ───────────────────────── 이상 감시 ─────────────────────────
def sensor_fault_minutes(env):
    """방·날짜별 '진짜' 센서 이상 분 (v1.22.0). 정상 운전에서 늘 나오는 값은 세지 않는다.
    - 습도 101~RULES['hum_sat_max'](115)% : 센서 포화(물기). 그날 습도 원값이 0 이상·기준 이하이면 습도 분을 빼고
    - 냉각실 온도 45~RULES['cool_room_temp_max'](80)℃ : 뜨거운 솥 입고. 냉각실이고 그날 온도 원값이 −5~80℃ 안이면 온도 분을 뺀다
    항목별 분(temp_bad_n 등)이 없는 옛 캐시는 sensor_bad_n 을 그대로 쓴다.
    반환: (분 Series, 항목별 포함 여부 DataFrame[temp, hum, co2]) — 둘 다 env 와 같은 index"""
    R = C.RULES
    if env is None or env.empty:
        return pd.Series(dtype=float), pd.DataFrame(columns=["temp", "hum", "co2"])
    if not {"temp_bad_n", "hum_bad_n", "co2_bad_n"} <= set(env.columns):
        s = env["sensor_bad_n"].fillna(0)
        return s, pd.DataFrame({"temp": s > 0, "hum": s > 0, "co2": s > 0}, index=env.index)
    na = pd.Series(np.nan, index=env.index)
    hmax, hmin = env.get("hum_raw_max", na), env.get("hum_raw_min", na)
    tmax, tmin = env.get("temp_raw_max", na), env.get("temp_raw_min", na)
    hum_sat = (hmax.fillna(np.inf) <= R.get("hum_sat_max", 101)) & (hmin.fillna(0) >= 0)
    cool_hot = (env["room"].astype(str).str.startswith("냉각") & (tmax.fillna(np.inf) <= R.get("cool_room_temp_max", 45))
                & (tmin.fillna(0) >= -5))
    t_n, h_n, c_n = env["temp_bad_n"].fillna(0), env["hum_bad_n"].fillna(0), env["co2_bad_n"].fillna(0)
    use = pd.DataFrame({"temp": (t_n > 0) & ~cool_hot, "hum": (h_n > 0) & ~hum_sat, "co2": c_n > 0}, index=env.index)
    s = t_n.where(use["temp"], 0) + h_n.where(use["hum"], 0) + c_n.where(use["co2"], 0)
    return s.clip(upper=env["sensor_bad_n"].fillna(s)), use


def days_since_reset(env):
    """방·날짜별로 마지막 입실·입상 뒤 지난 일수(그날 = 0). 입실·입상으로 보는 날:
    재배일자가 리셋(reset_n>0)되거나 줄어든 날, 재배일자가 하루에 3 이상 뛴 날(생육실처럼 다른 방에서 병이 넘어옴),
    전날 거의 안 돌다가(가동 50% 미만·기록 없음) 다시 돌기 시작한 날(비워 뒀던 방에 병을 넣음).
    필요한 열이 없으면 999. 반환 Series(index = env.index)"""
    if env is None or env.empty or not {"reset_n", "day_first", "day_last", "run"} <= set(env.columns):
        return pd.Series(999.0, index=getattr(env, "index", None))
    e = env[["room", "date", "reset_n", "day_first", "day_last", "run"]].sort_values(["room", "date"])
    prev_run = e.groupby("room")["run"].shift()
    gap1 = (e["date"] - e.groupby("room")["date"].shift()).dt.days == 1
    prev_run = prev_run.where(gap1, 0.0)                     # 전날 기록이 없으면 쉰 것으로 본다
    turn = ((e["reset_n"].fillna(0) > 0) | (e["day_first"] > e["day_last"]) | ((e["day_last"] - e["day_first"]) >= 3)
            | ((e["run"].fillna(0) >= 0.5) & (prev_run.fillna(0) < 0.5)))
    last = e["date"].where(turn).groupby(e["room"]).ffill()
    return (e["date"] - last).dt.days.astype(float).fillna(999.0).reindex(env.index)


def _episodes(df, gap=2):
    """같은 방에서 날짜가 이어지는(gap일 이내) 행에 같은 묶음 번호(_ep)를 붙인다."""
    df = df.sort_values(["room", "date"])
    new = (df["room"] != df["room"].shift()) | ((df["date"] - df["date"].shift()).dt.days > gap)
    return df.assign(_ep=new.cumsum())


def _span(g):
    """묶음이 여러 날이면 ' — 3일 연속 (09/28~09/30)' 같은 꼬리말"""
    if len(g) <= 1:
        return ""
    d0, d1 = pd.Timestamp(g["date"].min()), pd.Timestamp(g["date"].max())
    whole = (d1 - d0).days + 1 == len(g)
    return f" — {len(g)}일{' 연속' if whole else ''} ({d0:%m/%d}~{d1:%m/%d})"


def anomalies(env=None, days=14, ref_date=None):
    """이상 감시 목록. 기준은 config.RULES (v1.22.0 에서 실측 분포로 다시 정함).
    같은 방에서 며칠 이어진 센서 이상·장비 에러·추종오차는 한 줄(N일 연속)로 묶는다. 날짜 = 마지막 날."""
    env = env_daily() if env is None else env
    if env.empty:
        return pd.DataFrame()
    env = env[~env.room.isin(C.MONITOR_EXCLUDE)]        # 창고 등 재배와 무관한 방 제외
    R = C.RULES
    today = pd.Timestamp(ref_date) if ref_date else env.date.max()
    lo = today - pd.Timedelta(days=days)
    env = env[env.date <= today]
    w = env[(env.date > lo)].copy()
    out = []

    farm_of = env.drop_duplicates("room").set_index("room").farm.map(C.FARMS).to_dict()

    def add(sev, cat, room, date, msg, val=None):
        out.append({"심각도": sev, "분류": cat, "재배사": farm_of.get(room, "배양센터" if room == "배양실" else ""), "방": room,
                    "날짜": pd.Timestamp(date).date(), "내용": msg, "값": val})

    ERR_KO = {"co2_error": "CO2", "temp_error": "온도", "humi_error": "습도", "sensor_error": "센서", "device_error": "장비",
              "sensor1_error": "센서1", "sensor2_error": "센서2", "sensor3_error": "센서3", "sensor4_error": "센서4"}

    def sensor_msg(r, use=None):
        """항목별·센서별 불가능한 값 설명. 예: 'CO2 센서2·3 (최대 65,535ppm) 240분'. use: 포함할 항목(포화·뜨거운 솥은 뺌)"""
        parts = []
        for f, ko, unit, fmt in (("temp", "온도", "°C", "{:.1f}"), ("hum", "습도", "%", "{:.0f}"), ("co2", "CO2", "ppm", "{:,.0f}")):
            n = r.get(f + "_bad_n", 0)
            if not n or (use is not None and not bool(use.get(f, True))):
                continue
            raw = "humidity" if f == "hum" else f
            sens = [str(i) for i in range(1, 5) if r.get(f"s{i}_{raw}_bad_n", 0) > 0]
            lo_, hi_ = r.get(f + "_raw_min"), r.get(f + "_raw_max")
            rng = {"temp": (-5, 45), "hum": (0, 101), "co2": (0, 20000)}[f]
            ext = ("최대 " + fmt.format(hi_) + unit) if pd.notna(hi_) and hi_ > rng[1] else ("최소 " + fmt.format(lo_) + unit) if pd.notna(lo_) and lo_ < rng[0] else ""
            parts.append(f"{ko}" + (f" 센서{'·'.join(sens)}" if sens else "") + f" {int(n)}분" + (f" ({ext})" if ext else ""))
        if parts:
            return " / ".join(parts)
        return f"{int(r.sensor_bad_n)}분 — 항목·센서 상세는 환경 캐시를 다시 만든 뒤(build_cache.bat) 표시됩니다"

    def err_msg(r):
        items = [(ERR_KO[e], int(r.get(e + "_n", 0))) for e in C.ERR_FIELDS if r.get(e + "_n", 0) > 0]
        items.sort(key=lambda t: -t[1])
        return ", ".join(f"{k} {n}분" for k, n in items[:4]) if items else f"{int(r.err_n)}분"

    # 1. 로그 중단
    last = env.groupby("room").date.max()
    active = env[env.date > today - pd.Timedelta(days=60)].groupby("room").run.mean()
    for room, d in last.items():
        if room in C.UNLINKED_ROOMS:                     # 일부러 연결하지 않는 방
            continue
        if (today - d).days > R["log_stale_days"] and active.get(room, 0) > 0.2:
            add("높음", "로그 중단", room, d, f"마지막 기록 {d.date()} 이후 {(today - d).days}일간 데이터 없음")
    # 2. 센서 이상 (습도 포화·냉각실 뜨거운 솥은 뺀 '불가능한 값') · 장비 에러 — 이어진 날은 한 건
    sbad, suse = sensor_fault_minutes(w)
    x = w.assign(_bad=sbad)[sbad > R.get("sensor_bad_min", 30)]       # (빈 표에 assign 하면 행이 생기므로 먼저 붙이고 거른다)
    if len(x):
        for _, g in _episodes(x).groupby("_ep"):
            r = g.sort_values("date").iloc[-1]
            add("높음", "센서 이상", r.room, r.date, "측정 범위 밖 값: " + sensor_msg(r, suse.loc[r.name]) + _span(g), int(g["_bad"].max()))
    x = w[w.err_n > R.get("err_min", 60)]
    if len(x):
        for _, g in _episodes(x).groupby("_ep"):
            r = g.sort_values("date").iloc[-1]
            add("중간", "장비 에러", r.room, r.date, "에러 상태: " + err_msg(r) + _span(g), int(g.err_n.max()))
    # 3. 온도 추종오차 — 운전 80% 이상·그날 설정을 안 바꾼 날. 입실·입상 당일과 다음날(병이 들어와 식는 중),
    #    냉각실(매일 뜨거운 솥)·배양실(6b에서 따로)·발이실 1·2번(다른 용도)은 보지 않는다
    since = days_since_reset(env).reindex(w.index).fillna(999)
    stable = (w.sp_temp_last.astype(float) - w.sp_temp).abs() < 0.5          # 그날 설정을 안 바꾼 날만
    x = w[(w.run > 0.8) & stable & (w.track_err > R["track_err_c"]) & (since > R.get("track_skip_days", 1))
          & (~w.room.isin(["발이실01", "발이실02"])) & (~w.room.astype(str).str.startswith(("냉각", "배양실")))]
    if len(x):
        for _, g in _episodes(x).groupby("_ep"):
            r = g.sort_values("date").iloc[-1]
            peak = f", 최대 {g.track_err.max():.1f}°C" if len(g) > 1 else ""
            add("중간", "온도 추종오차", r.room, r.date, f"실측 {r.temp:.1f}°C vs 설정 {r.sp_temp:.1f}°C (오차 {r.track_err:.1f}°C)" + _span(g) + peak,
                round(float(g.track_err.max()), 2))
    # 4. 새송이 설정값 미사용 (습도 설정 <50 또는 CO2 설정 >2500 인데 운전중)
    x = w[(w.crop == "새송이") & (w.run > 0.5) & ((w.sp_hum < 50) | (w.sp_co2 > 2500)) & (~w.room.isin(C.EXCLUDE_ROOMS))] if getattr(C, "SHOW_SS", True) else w.iloc[0:0]
    for room, g in x.groupby("room"):
        add("중간", "설정값 미사용", room, g.date.max(), f"습도 설정 {g.sp_hum.mean():.0f}% / CO2 설정 {g.sp_co2.mean():.0f}ppm — 실측과 무관한 값 ({len(g)}일)")
    # 5. 팽이 발이실 억제 스케줄 이탈
    p = w[(w.farm == "1433") & (w.room.str.startswith("발이실")) & (w.run > 0.5)]
    for _, r in p.iterrows():
        dl = r.day_last
        if pd.notna(dl) and int(dl) in C.PAENGI_SUPPRESS_STD:
            std = C.PAENGI_SUPPRESS_STD[int(dl)]
            if r.sp_temp - std > R["suppress_tol_c"]:
                add("중간", "억제 스케줄 늦음", r.room, r.date, f"{int(dl)}일차 설정 {r.sp_temp:.1f}°C (1~6월 방식 {std}°C) — 7월 이후 방식", round(r.sp_temp - std, 1))
    # 6. 배양 불량률 (최근 4주, 주 단위)
    hm = R.get("scrape_high_mult", 3)
    for name, key, lim in (("균긁기불량(팽이)", "cult_scrape_paengi", R["scrape_bad_paengi"]), ("균긁기불량(새송이)", "cult_scrape_ss", R["scrape_bad_ss"])):
        d = scrapes_paengi_raw() if key == "cult_scrape_paengi" else etl_logs.load(key)      # 팽이는 재배일보로 이은 자료 (v1.41.0)
        if d.empty:
            continue
        d = d[(d["긁기일"] > today - pd.Timedelta(days=28)) & (d["긁기일"] <= today)].copy()
        if d.empty:
            continue
        d["wk"] = d["긁기일"].dt.to_period("W").dt.start_time
        g = d.groupby("wk").agg(out=("배양출고", "sum"), bad=("불량", "sum"))
        for wk, r in g.iterrows():
            rate = 100 * r.bad / r.out if r.out else 0
            if rate > lim:
                add("높음" if rate >= hm * lim else "중간", name, "배양실", wk, f"{wk.date()} 주 불량률 {rate:.2f}% ({int(r.bad):,}/{int(r.out):,}병, 기준 {lim}%)", round(rate, 2))
    d = kwonji_paengi_raw()
    if not d.empty:
        d = d[(d["권지일"] > today - pd.Timedelta(days=28)) & (d["권지일"] <= today)].copy()
        if not d.empty:
            d["wk"] = d["권지일"].dt.to_period("W").dt.start_time
            g = d.groupby("wk").agg(out=("입상량", "sum"), bad=("불량", "sum"))
            for wk, r in g.iterrows():
                rate = 100 * r.bad / r.out if r.out else 0
                if rate > R["kwonji_bad"]:
                    add("중간", "권지불량(팽이)", "배양실", wk, f"{wk.date()} 주 불량률 {rate:.2f}% (기준 {R['kwonji_bad']}%)", round(rate, 2))
    # 6b. 배양실 환경: 습도 기준 초과, 설정과 온도 차이 (운전중) — 최근 며칠 이상일 때
    nd, h_lim, t_lim = int(R.get("cult_days", 3)), R.get("cult_hum", 85), R.get("cult_temp_c", 1.0)
    c = w[w.room.isin(["배양실1", "배양실2"])]
    for room, g in c.groupby("room"):
        hi = g[g.hum > h_lim]
        if len(hi) >= nd:
            add("중간", "배양실 습도", room, hi.date.max(), f"습도 {h_lim}% 초과 {len(hi)}일 (평균 {hi.hum.mean():.0f}%) — 여름 오염 급등기와 같은 조건", round(hi.hum.mean(), 1))
        te = g[g.track_err > t_lim]
        if len(te) >= nd:
            add("낮음", "배양실 온도", room, te.date.max(), f"설정과 {te.track_err.mean():.1f}°C 차이 {len(te)}일 (설정 {te.sp_temp.mean():.0f}°C, 실측 {te.temp.mean():.1f}°C)", round(te.track_err.mean(), 2))
    # 7. 새송이 방당 병수 — 같은 동(A~D) 최근 120일 입상의 중앙값 ±ss_bottles_tol (동마다 방 크기·운영이 다름).
    #    비교할 입상이 8번 미만이면(오래 쉬다 다시 시작한 동 등) 판정하지 않는다
    B = ss_batches()
    if not B.empty and "bottles" in B:
        tol = R.get("ss_bottles_tol", 0.2)
        ref_all = B.dropna(subset=["bottles", "입상일"])
        ref_all = ref_all[~ref_all.room.isin(C.EXCLUDE_ROOMS)]
        b = B[(B["입상일"] > lo) & (B["입상일"] <= today)]
        for _, r in b.iterrows():
            if pd.isna(r.bottles):
                continue
            blk = str(r.room)[:1]
            ref = ref_all[(ref_all.room.astype(str).str[:1] == blk) & (ref_all["입상일"] < r["입상일"]) & (ref_all["입상일"] >= r["입상일"] - pd.Timedelta(days=120))]
            if len(ref) >= 8:
                m = float(ref.bottles.median())
                if abs(r.bottles - m) > tol * m:
                    add("낮음", "입상 병수", r.room, r["입상일"], f"방당 {r.bottles:,.0f}병 ({blk}동 최근 120일 보통 {m:,.0f}병, ±{tol:.0%} 밖)", r.bottles)
    # 8. 냉각 느림·냉각실 과냉·살균 지연 (냉각실 1분 곡선 + 솥 단위 기록)
    try:
        PA = process_alerts(lo, today)
        for _, r in (PA.iterrows() if len(PA) else []):
            add(r["심각도"], r["분류"], r["방"], r["날짜"], r["내용"], r["값"])
    except Exception:
        pass
    A = pd.DataFrame(out)
    if A.empty:
        return A
    order = {"높음": 0, "중간": 1, "낮음": 2}
    return A.sort_values(["심각도", "날짜"], key=lambda s: s.map(order) if s.name == "심각도" else s, ascending=[True, False]).reset_index(drop=True)


# ───────────────────────── 수리 기록 (v1.23.0) ─────────────────────────
REPAIR_COLS = ["date", "구역", "장소", "방", "분류", "내용", "사양", "업체", "비고", "시트", "행"]
REPAIR_STAGES = ["입병", "살균", "냉각", "접종", "배양", "균긁기", "발이실", "권지", "생육실"]
# 배치 이력 카드(STAGE_ORDER)에 붙일 때의 단계 이름
REPAIR_STAGE_CARD = {"입병": "배지", "살균": "살균", "냉각": "냉각", "접종": "접종", "배양": "배양", "균긁기": "배양",
                     "발이실": "발이", "권지": "생육", "생육실": "생육"}


def _txt(s):
    return s.astype(object).where(s.notna(), "").astype(str).replace({"None": "", "nan": "", "NaT": ""}).str.strip()


@_memo("logs")
def repairs(with_worklog=True):
    """수리 기록 한 줄 = 수리 한 건 (기계수리.xlsx 구역 시트·일백 시트 + 가습기 수리내역 + 업무일지에서 찾은 수리). 날짜순.
    장소 = 방·장비(쉼표로 여러 개), 방 = 환경 기록의 방 이름(쉼표로 여러 개, 못 찾으면 빈칸).
    업무일지에서 찾은 줄은 '시트' 가 '업무일지'(WL_SHEET) — 기계수리.xlsx 에 같은 수리가 있으면 넣지 않는다(worklog_repairs)."""
    R = etl_logs.load("repairs")
    if R.empty:
        R = pd.DataFrame(columns=REPAIR_COLS + ["_src"])
    R = R.copy()
    for c in REPAIR_COLS[1:]:
        if c not in R:
            R[c] = "" if c != "행" else 0
        if c != "행":
            R[c] = _txt(R[c])
    R["date"] = pd.to_datetime(R["date"], errors="coerce").dt.normalize()
    R = R.dropna(subset=["date"])[REPAIR_COLS]
    if with_worklog:
        try:
            WR = worklog_repairs(R)
            if not WR.empty:
                R = pd.concat([R, WR], ignore_index=True)
        except Exception:                           # 업무일지 캐시가 깨져도 수리 이력은 보여야 한다
            pass
    return R.sort_values(["date", "구역", "장소"]).reset_index(drop=True)[REPAIR_COLS]


# ───────────────────────── 업무일지 → 수리 기록 · 배양 이슈 (v1.35.0) ─────────────────────────
WL_SHEET = "업무일지"                               # 수리 기록의 '시트' 칸에 넣는 출처 이름
_WL_ACT = re.compile(r"교체|교환|수리|용접|고장|누수|보수|파손|터[져짐]|부러[져짐]|오작동|단선|과부하|트립|재설치|복원")
_WL_FIX = re.compile(r"교체|교환|수리|용접|보수|재설치|복원|조[치절]|청소")
_WL_SKIP = re.compile(r"교육|구입|구매|주문|입고|견적|의뢰|예정|문서|수리법|보상|요청서|계획|회의|파악|보고서|검사|검토|매뉴얼|메뉴얼|숙달|대응|돌발|발주|"
                      r"미수금|계약|확인서|점검표|TEST|테스트|test|수리\s*전|교체\s*전|사진|기숙사|아파트|세대주|감정|공사대금|식당|정수기|세탁기|문고리|"
                      r"손잡이|충전기|진행\s*중|[aA]/[sS]|수리\s*불가|수거|치수\s*측정|근로자|독촉|분해\s*(?:청소|살균)|파손\s*병|이동$|^→|미팅|사무실|인터넷|공유기")
_WL_NOT_WRITER = {"김세영"}                          # 구매 담당 일지는 발주·A/S 접수 진행 상황이라 수리 기록으로 쓰지 않는다
_WL_SS_HINT = re.compile(r"재배실|재배사|호실|뒤집기|솎기")
_WL_SS_EQUIP = re.compile(r"가습기|히터|난방|순환\s*펌프|시로코|소하|조명|흡기")


def _wl_clean(t):
    t = re.sub(r"\s+", " ", str(t)).strip()
    t = re.sub(r"^[\(（]\s*([^()（）]*?)\s*[\)）]$", r"\1", t)        # 통째로 괄호에 든 줄
    t = re.sub(r"^(?:기\s*타\s*[:：]\s*)?(?:[○●■▶▷•·\-–]\s*)?", "", t)   # '기 타: ○ …' · '기타: …'
    t = re.sub(r"^[①-⑳]\s*|^\d{1,2}(?:-\d)?[.)]\s+", "", t)         # '② …' · '4-1. …'
    return t.strip(" .")


def _wl_area(t):
    if re.search(r"솥|가마", t):
        return "입병실"                              # 살균솥(가마)은 입병실 구역 — '접종실 2번솥'도 솥 수리
    if re.search(r"(?:새송이|세송이)\s*배양", t):
        return "새송이 배양실"
    if re.search(r"액\s*탱크|종균실", t):
        return "접종·냉각실"
    a = etl_logs._area_from_text(t, default="")
    if a:
        return a
    if _WL_SS_HINT.search(t) or (re.search(r"(?<!\d)\d\s*-\s*\d{1,2}(?!\d)", t) and _WL_SS_EQUIP.search(t)):
        return "새송이 재배사"
    if re.search(r"혼합기|배합기|솥|마개|타공", t):
        return "입병실"
    if re.search(r"포장기|선별", t):
        return "포장·저장고"
    return "기타 장비"


def worklog_repairs(R=None):
    """업무일지(app_cache/worklog.json)에서 수리·고장 줄을 뽑아 수리 기록과 같은 모양으로 만든다 (v1.35.0).
    기계수리.xlsx 는 한 사람(재배 관리자)이 모아 적는 장부라 며칠씩 늦고(2026-11-14 현재 10/27 까지), 새송이 재배사·접종실·입병실에서
    다른 담당자가 고친 일은 빠진다. 업무일지에는 그날 고친 일이 담당자별로 적혀 있어 그 틈을 메운다.
      · 고른 줄: 날마다 되풀이되는 양식 줄(rep)이 아니고, 교체·수리·용접·고장·누수… 낱말이 있고, 교육·구매·견적·계획·사진 설명 같은 줄이 아닌 것
      · 기계수리.xlsx 에 같은 날(±1일) 닮은 줄(글자 45% 이상)이 있으면 뺀다 — 재배 관리자 업무일지는 장부와 같은 내용이 많다
      · 같은 사람이 어제 일지를 복사해 며칠째 같은 줄이 이어지면 첫날 것만, 같은 날 여러 사람이 같은 고장을 적으면 한 줄로(다른 사람 글은 비고에)
      · 구역·장소·방·분류는 기계수리.xlsx 와 같은 규칙(etl_logs.repair_places·repair_category)으로 글에서 뽑는다
    '시트' = '업무일지', '비고' = '업무일지 · 작성자[ · 고장 보고(고친 기록 없음)]'."""
    import difflib
    from . import etl_worklog
    cols = list(REPAIR_COLS)
    try:
        recs = etl_worklog.load().get("recs") or []
    except Exception:
        recs = []
    if not recs:
        return pd.DataFrame(columns=cols)
    norm = etl_logs._rep_norm
    base = {}
    if R is not None and len(R):
        for d, t in zip(R["date"], R["내용"]):
            base.setdefault(pd.Timestamp(d).normalize(), []).append(norm(t))
    sim = lambda a, b: difflib.SequenceMatcher(None, a, b).ratio()
    one = pd.Timedelta(days=1)
    rows, seen = [], {}
    for r in sorted(recs, key=lambda x: x.get("d") or ""):
        who = r.get("who") or ""
        d = pd.to_datetime(r.get("d"), errors="coerce")
        if pd.isna(d) or who in _WL_NOT_WRITER or r.get("office") or "반가공" in (r.get("title") or ""):   # 반가공 공장·운영지원부 보고서는 버섯 설비·배양 기록이 아님
            continue
        parent_t, parent_row = "", None                 # 바로 위 큰 줄(들여쓴 줄이 아닌 줄)과, 그 줄이 수리로 뽑혔으면 그 기록
        for l in r.get("lines") or []:
            t = _wl_clean(l.get("t"))
            sub = bool(l.get("sub"))
            if not sub:
                parent_t, parent_row = t, None
            if l.get("rep"):
                continue
            if len(t) < 6 or not _WL_ACT.search(t) or _WL_SKIP.search(t):
                continue
            if sub and parent_row is not None:             # 수리 줄 아래 들여쓴 설명은 그 수리의 비고로
                if etl_logs._rep_norm(t) != parent_row["_n"] and t not in parent_row["_more"]:
                    parent_row["_more"].append(t)
                continue
            n = norm(re.sub(r"\d{1,2}:\d{2}", "", t))
            k = (who, n)
            if k in seen and (d - seen[k]).days <= 4:      # 어제 일지를 복사해 남은 줄
                seen[k] = d
                continue
            seen[k] = d
            if any(sim(n, b) >= 0.45 for dd in (d, d - one, d + one) for b in base.get(dd, ())):
                continue                                   # 기계수리.xlsx 에 이미 있는 수리
            area = _wl_area(t)
            ctx = t
            if sub and area == "기타 장비" and parent_t:     # 들여쓴 줄에 장소가 없으면 위 큰 줄에서 찾는다
                pa = _wl_area(parent_t)
                if pa != "기타 장비":
                    area, ctx = pa, parent_t + " " + t
            tt = ctx.replace("솥", "가마")                  # '1번솥' = 1번 살균가마
            places, rooms = etl_logs.repair_places(tt, area)
            cat = "가습기 부품" if "가습기" in t else etl_logs.repair_category(tt, area)
            rows.append({"date": d.normalize(), "구역": area, "_places": places, "_rooms": rooms, "분류": cat, "내용": t, "사양": "",
                         "업체": etl_logs._repair_vendor(t), "_who": [who], "_n": n, "_only_fail": not _WL_FIX.search(t), "_more": [],
                         "_tok": {w.upper() for w in re.findall(r"[A-Za-z]{4,}", t)}})
            if not sub:
                parent_row = rows[-1]
    keep = []
    for x in rows:                                         # 같은 날(±1일) 여러 사람이 적은 같은 고장은 한 줄로
        dup = None
        for kx in reversed(keep):
            if (x["date"] - kx["date"]).days > 1:
                break
            spec_a, spec_b = etl_logs._rep_specific(kx["_places"], kx["구역"]), etl_logs._rep_specific(x["_places"], x["구역"])
            same_place = bool(spec_a & spec_b) or (set(kx["_places"]) == set(x["_places"]) and kx["분류"] == x["분류"] and kx["구역"] not in ("기타 장비", "새송이 재배사"))
            if sim(kx["_n"], x["_n"]) >= 0.5 or (same_place and kx["분류"] == x["분류"]) or (kx["date"] == x["date"] and kx["_tok"] & x["_tok"]):
                dup = kx; break                            # 닮은 글 · 같은 방의 같은 종류 수리 · 같은 날 같은 장비 이름(CCTV 등)
        if dup is None:
            keep.append(x)
            continue
        if x["_who"][0] not in dup["_who"]:
            dup["_who"].append(x["_who"][0])
        if x["_n"] != dup["_n"]:
            dup["_more"].append(f"{x['_who'][0]}: {x['내용']}")
        dup["_more"] += [m for m in x["_more"] if m not in dup["_more"]]
        dup["_only_fail"] = dup["_only_fail"] and x["_only_fail"]
        if x["업체"] and not dup["업체"]:
            dup["업체"] = x["업체"]
        for pl in x["_places"]:
            if pl in etl_logs._rep_specific(x["_places"], x["구역"]) and pl not in dup["_places"]:
                dup["_places"].append(pl)
        for rm in x["_rooms"]:
            if rm not in dup["_rooms"]:
                dup["_rooms"].append(rm)
    out = []
    for i, x in enumerate(keep):
        note = f"{WL_SHEET} · {'·'.join(x['_who'])}" + (" · 고장 보고(고친 기록 없음)" if x["_only_fail"] else "")
        if x["_more"]:
            note += " / " + " / ".join(x["_more"][:4])
        out.append({"date": x["date"], "구역": x["구역"], "장소": ", ".join(x["_places"]), "방": ", ".join(x["_rooms"]), "분류": x["분류"], "내용": x["내용"],
                    "사양": "", "업체": x["업체"], "비고": note, "시트": WL_SHEET, "행": i + 1})
    return pd.DataFrame(out, columns=cols)


_CI_TOPIC = re.compile(r"배양|접종|종균|원균|액\s*탱크|탱크|살균|긁기|권지|오염|잡균|곰팡이|세균|배지|입병|노즐|주수")
_CI_QUAL = re.compile(r"불량(?!\s*(?:교체|교환))|오염|잡균|곰팡이|세균|미숙|지연|검출|폐기|패기|편차|넘침|의심|실수|과다|노화균")
_CI_ROOM = re.compile(r"(?:배양실|공조).*(?:고장|누수|낙수|이상(?!\s*(?:유무|없))|문제)|(?:고장|누수|낙수).*(?:배양실|공조)")
_CI_SKIP = re.compile(r"특이\s*사항\s*없|특이\s*상항\s*없|이상\s*없|문서|엑셀|파악|교육|회의|계획|매뉴얼|메뉴얼|양상 및 수량|점검\s+수,토|불량 점검$|대응$|수리\s*대응|"
                      r"쓰레기|분리수거|리스테리아|체인\s*교|콘베아|컨베이어")
_CI_KIND = r"접종|권지|균긁기|긁기|살균|입병|수확"
_CI_REF_A = re.compile(r"(?<!\d)(\d{1,2})\s*/\s*(\d{1,2})((?:\s*,\s*(?:\d{1,2}\s*/\s*)?\d{1,2})*)\s*(?:일자?)?\s*(?:[월화수목금토일]요일)?[^\d/]{0,7}?(" + _CI_KIND + ")")
_CI_REF_B = re.compile(r"(접종|권지|살균|입병)\s*(\d{1,2})\s*/\s*(\d{1,2})(?!\s*/)")
_CI_AREA = [("접종", r"접종|노즐"), ("살균", r"살균|솥|가마"), ("물(주수)", r"물\s*탱크|지하수|저수조|주수|빗물"), ("종균·액탱크", r"종균|원균|탱크|삼각|샤레|플라스크|PDA"),
            ("균긁기·권지", r"긁기|권지|타공"), ("배양", r".")]


def _ci_refs(t, note_d):
    """글에서 '10/5 접종' · '10/24일 권지' · '접종8/31' 같은 기준일을 찾는다 → [(종류, 날짜)]. 연도는 글 쓴 날 기준(그보다 뒤 달이면 지난해)."""
    out = []

    def mk(mo, d):
        y = note_d.year if (mo, d) <= (note_d.month, note_d.day) else note_d.year - 1
        try:
            return pd.Timestamp(year=y, month=mo, day=d)
        except ValueError:
            return None
    for m in _CI_REF_A.finditer(t):
        kind = "균긁기" if m.group(4) == "긁기" else m.group(4)
        days, mo = [(int(m.group(1)), int(m.group(2)))], int(m.group(1))
        for tok in re.findall(r"(?:(\d{1,2})\s*/\s*)?(\d{1,2})", m.group(3) or ""):
            mo = int(tok[0]) if tok[0] else mo
            days.append((mo, int(tok[1])))
        out += [(kind, mk(a, b)) for a, b in days]
    for m in _CI_REF_B.finditer(t):
        out.append((m.group(1), mk(int(m.group(2)), int(m.group(3)))))
    dd = {}
    for k, d in out:
        if d is not None and k not in dd.setdefault(d, []):
            dd[d].append(k)
    return [(("접종" if "접종" in ks else ks[0]), d) for d, ks in dd.items()]   # '균긁기 접종8/31' 은 접종 기준


def _paengi_units(K=None):
    """배치 잇기용 표: 균긁기 한 번(긁기일·발이실) = 한 줄. 권지가 끝난 것은 배치 번호(bid)와 권지·수확·QC 가 붙고,
    아직 발이실에 있는 것은 bid 없이 '발이실05(10/30 긁기)' 로 부른다."""
    P = _paengi_scrapes()
    K = paengi_chain() if K is None else K
    if P.empty:
        return pd.DataFrame(columns=["uid", "bid", "긁기일", "방", "_inoc", "긁기불량률%", "권지일", "권지불량률%", "QC", "수확시작", "수확종료"])
    U = P[P["배양출고"] > 0].copy()
    U["긁기불량률%"] = 100 * U["긁기불량"] / U["배양출고"]
    U["_inoc"] = [set(filter(None, str(v or "").split(","))) for v in U["접종일목록"]]
    if K is not None and not K.empty:
        kk = K[[c for c in ["bid", "입상일", "발이실", "권지일", "권지불량률%", "QC", "수확시작", "수확종료"] if c in K]].rename(columns={"입상일": "긁기일", "발이실": "방"})
        U = U.merge(kk.drop_duplicates(["긁기일", "방"]), on=["긁기일", "방"], how="left")
    for c in ("bid", "권지일", "권지불량률%", "QC", "수확시작", "수확종료"):
        if c not in U:
            U[c] = np.nan
    U["uid"] = [b if isinstance(b, str) and b else f"발이실{int(r):02d}({d:%m/%d} 긁기)" if pd.notna(r) else f"({d:%m/%d} 긁기)" for b, r, d in zip(U["bid"], U["방"], U["긁기일"])]
    return U.reset_index(drop=True)


def worklog_culture_issues(K=None):
    """업무일지에서 배양·접종·살균·종균 쪽 이슈 글을 모으고, 글에 적힌 기준일(○/○ 접종·권지·균긁기·수확)로 팽이 배치에 잇는다 (v1.35.0).
    반환 DataFrame[date, who, 영역, 내용, 기준, bids(목록), 배치요약] — 최근 것부터.
      · 고른 줄: 되풀이 양식 줄이 아니고, 배양 쪽 낱말(배양·접종·종균·살균·긁기·권지·오염…)이 있으면서
        품질 낱말(불량·오염·세균·곰팡이·미숙·지연·검출·폐기…)이 있거나 배양실·공조의 고장·누수인 줄. 장비 수리만 적은 줄은 수리 이력으로 간다.
        '특이사항 없음'·문서 작성·교육 줄은 뺀다. 이슈 줄에 바로 이어지는 줄(들여쓴 설명, 기준일 없는 다음 이슈 줄)은 한 글로 묶는다.
      · 배치 잇기(_paengi_units — 발이실에 있는 배치 포함): '접종' = 접종일(이틀에 걸친 배치는 둘 다)이 그 날짜 · '권지' = 권지일 · '수확' = 수확 기간 ·
        '균긁기' = 그 날짜에 긁은 배치 또는 그 날짜에 접종한 배치 중 균긁기가 글 쓴 날에 더 가까운 쪽
        ('10/5 균긁기 정상 배지'를 10/31 에 적었다면 10/5 에 긁은 배치가 아니라 10/5 접종분을 그 무렵 긁은 배치).
        '새송이'가 든 글과 살균·입병 기준일은 잇지 않는다(팽이 배치 표에 살균일이 없음)."""
    from . import etl_worklog
    cols = ["date", "who", "영역", "내용", "기준", "bids", "배치요약"]
    try:
        recs = etl_worklog.load().get("recs") or []
    except Exception:
        recs = []
    rows = []
    for r in recs:
        d = pd.to_datetime(r.get("d"), errors="coerce")
        who = r.get("who") or ""
        if pd.isna(d) or who in _WL_NOT_WRITER or r.get("office") or "반가공" in (r.get("title") or ""):   # 반가공 공장·운영지원부 보고서는 버섯 설비·배양 기록이 아님
            continue
        cur = None                                         # 지금 글을 잇고 있는 이슈
        for l in list(r.get("lines") or []) + [x for x in (r.get("note") or []) if isinstance(x, dict)]:
            t = _wl_clean(l.get("t"))
            if l.get("rep") or len(t) < 5:
                cur = None
                continue
            sub = bool(l.get("sub"))
            is_issue = bool(_CI_TOPIC.search(t) and (_CI_QUAL.search(t) or _CI_ROOM.search(t)) and not _CI_SKIP.search(t))
            if not is_issue:
                if sub and cur is not None and not _CI_SKIP.search(t):
                    cur["내용"] += " / " + t                # 이슈 아래 들여쓴 설명
                else:
                    cur = None
                continue
            refs = _ci_refs(t, d)
            if cur is not None and not refs:               # 기준일 없이 이어지는 줄은 같은 이슈 (새 기준일이 나오면 새 이슈)
                cur["내용"] += " / " + t
                continue
            cur = {"date": d.normalize(), "who": who, "내용": t, "_refs": refs}
            rows.append(cur)
    if not rows:
        return pd.DataFrame(columns=cols)
    rows.sort(key=lambda x: x["date"])
    seen, keep = {}, []
    for x in rows:                                         # 같은 사람이 며칠째 같은 글을 이어 적은 것은 첫날 것만
        if not x["_refs"] and (len(x["내용"]) < 12 or x["내용"].count(")") > x["내용"].count("(")):
            continue                                       # 앞뒤가 잘린 토막 글('세균 불검출', '…상황 )')
        k = (x["who"], etl_logs._rep_norm(x["내용"]))
        if k in seen and (x["date"] - seen[k]).days <= 4:
            seen[k] = x["date"]; continue
        seen[k] = x["date"]; keep.append(x)
    try:
        U = _paengi_units(K)
    except Exception:
        U = pd.DataFrame()
    f2 = lambda v: "—" if pd.isna(v) else f"{v:.2f}%"

    def link(kind, rd, note_d):
        if U.empty or kind in ("살균", "입병"):
            return []
        key = rd.strftime("%Y-%m-%d")
        by_inoc = U[[key in s_ for s_ in U["_inoc"]]]
        if kind == "접종":
            return list(by_inoc["uid"])
        if kind == "권지":
            return list(U[U["권지일"] == rd]["uid"])
        if kind == "수확":
            return list(U[(U["수확시작"] <= rd) & (U["수확종료"] >= rd)]["uid"])
        if kind == "균긁기":
            a = U[U["긁기일"] == rd]
            ga = abs((note_d - rd).days) if len(a) else 10 ** 6
            gb = (by_inoc["긁기일"] - note_d).abs().dt.days.min() if len(by_inoc) else 10 ** 6
            return list((a if ga <= gb else by_inoc)["uid"])
        return []
    out = []
    for x in keep:
        t = x["내용"]
        bids = []
        if not re.search(r"새송이|세송이", t):
            for kind, rd in x["_refs"]:
                for b in link(kind, rd, x["date"]):
                    if b not in bids:
                        bids.append(b)
        summ = ""
        if bids:
            sub_ = U[U["uid"].isin(bids)]
            summ = " · ".join(f"{b.uid} 긁기 불량 {f2(b['긁기불량률%'])}" + (f", 권지 {f2(b['권지불량률%'])}" if pd.notna(b["권지일"]) else "") + (f", QC {b['QC']:.1f}" if pd.notna(b["QC"]) else "")
                              for _, b in sub_.iterrows())
        out.append({"date": x["date"], "who": x["who"], "영역": next(n for n, pat in _CI_AREA if re.search(pat, t)), "내용": t,
                    "기준": ", ".join(f"{rd:%m/%d} {kind}" for kind, rd in x["_refs"]), "bids": bids, "배치요약": summ})
    return pd.DataFrame(out, columns=cols).sort_values("date", ascending=False).reset_index(drop=True)


def paengi_issue_notes(K=None, CI=None):
    """배치 → 업무일지 이슈 글 (worklog_culture_issues 가 그 배치에 이은 글들). 반환 dict{uid: '10/28 남기천: … ; 10/30 …'}
    uid = 배치 번호(bid), 아직 발이실이면 '발이실05(10/30 긁기)'."""
    CI = worklog_culture_issues(K) if CI is None else CI
    out = {}
    if CI is None or CI.empty:
        return out
    for _, r in CI.sort_values("date").iterrows():
        for b in r["bids"]:
            out.setdefault(b, []).append(f"{r['date']:%m/%d} {r['who']}: {r['내용']}")
    return {b: " ; ".join(v) for b, v in out.items()}


def repair_costs():
    """수리 완료 보고서(수리비). 보고서 한 장 = 한 줄. 일백 냉동 공사는 한 달 치를 묶어 한 장으로 낸다."""
    K = etl_logs.load("repair_costs")
    if K.empty:
        return K
    K = K.drop(columns=["_src"], errors="ignore").copy()
    for c in ("date", "완료일"):
        if c in K:
            K[c] = pd.to_datetime(K[c], errors="coerce")
    for c in ("구역", "수리명", "업체", "발주처", "인원", "기간", "내용", "시트"):
        if c in K:
            K[c] = _txt(K[c])
    K["수리비"] = pd.to_numeric(K.get("수리비"), errors="coerce")
    return K.sort_values("date").reset_index(drop=True)


def _split(s):
    return [x.strip() for x in str(s or "").split(",") if x.strip()]


def repairs_by(R, col):
    """'장소' 또는 '방' 하나당 한 줄로 펼친다(한 수리가 여러 방에 걸치면 방마다 한 줄). 펼친 값은 '_key' 열."""
    if R is None or R.empty:
        return pd.DataFrame(columns=list(REPAIR_COLS) + ["_key"])
    x = R.assign(_key=R[col].map(_split)).explode("_key")
    return x[x["_key"].notna() & (x["_key"] != "")]


def _short(s, n=26):
    s = str(s or "")
    return s if len(s) <= n else s[:n] + "…"


def batch_repairs(b, R=None):
    """배치가 거친 방·장비의 수리 기록. b: 배치 이력 한 줄(dict 도 됨 — 살균일·접종일·입상일·권지일·수확시작·수확종료·
    발이실·생육실·살균솥·살균기·입병일). 방(냉각·배양·발이실·생육실)은 머문 기간과 그 앞뒤(앞 1~3일, 뒤 3~7일 — 고친 날 전부터
    문제가 있었을 수 있음), 공정 장비(입병·살균·접종·균긁기·권지)는 그날과 다음날만 본다.
    반환 DataFrame[단계, 날짜, 시점, 장소, 분류, 내용, 업체, 비고]"""
    import re
    cols = ["단계", "날짜", "시점", "장소", "분류", "내용", "업체", "비고"]
    R = repairs() if R is None else R
    if R is None or R.empty or b is None:
        return pd.DataFrame(columns=cols)
    get = (lambda k: b.get(k)) if hasattr(b, "get") else (lambda k: None)

    def T(k):
        v = get(k)
        try:
            return pd.Timestamp(v).normalize() if v is not None and pd.notna(v) else pd.NaT
        except (TypeError, ValueError):
            return pd.NaT

    def num(k):
        v = pd.to_numeric(get(k), errors="coerce")
        return int(v) if pd.notna(v) else None
    sal, jj, ip, kw = T("살균일"), T("접종일"), T("입상일"), T("권지일")
    if pd.isna(sal) and pd.notna(jj):
        sal = jj - pd.Timedelta(days=1)
    ipb = T("입병일") if pd.notna(T("입병일")) else sal
    h_end = T("수확종료") if pd.notna(T("수확종료")) else T("수확시작")
    units = []
    for v in (get("살균솥"), get("살균기")):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            continue
        for n in re.findall(r"\d", str(v)):
            if 1 <= int(n) <= 4 and f"{n}호기" not in units:
                units.append(f"{n}호기")
    bal, saeng = num("발이실"), num("생육실")
    places, rooms = R["장소"].map(_split), R["방"].map(_split)
    is_ret = places.map(lambda ps: any(p.startswith("살균솥") for p in ps))
    is_boil = places.map(lambda ps: any(p.startswith("보일러") for p in ps))
    ret_txt = R["내용"].str.contains("가마|살균", regex=True)
    in_room = lambda want: rooms.map(lambda rs: bool(set(want) & set(rs)))
    specs = [   # 단계, 대상 행, 시작, 끝, 앞 며칠, 뒤 며칠, 방 단계인가
        ("입병", (R["구역"] == "입병실") & ~is_ret & ~is_boil & ~ret_txt, ipb, ipb, 0, 1, False),
        ("살균", (is_ret & rooms.map(lambda rs: not units or bool(set(rs) & set(units)))) | is_boil | ((R["구역"] == "입병실") & ret_txt & ~is_ret),
         sal, sal, 0, 1, False),
        ("냉각", in_room(["냉각1실", "냉각실2"]), sal, jj, 1, 3, True),
        ("접종", (R["구역"] == "접종·냉각실") & (rooms.map(len) == 0) & ~is_ret & ~places.map(lambda ps: "액냉각실" in ps), jj, jj, 0, 1, False),
        ("배양", in_room(["배양실1", "배양실2"]), jj, ip, 3, 7, True),
        ("균긁기", R["구역"] == "균긁기실", ip, ip, 0, 1, False),
        ("발이실", in_room([f"발이실{bal:02d}"]) if bal else pd.Series(False, index=R.index), ip, kw, 3, 7, True),
        ("권지", R["구역"] == "권지실", kw, kw, 0, 1, False),
        ("생육실", in_room([f"생육실{saeng:02d}"]) if saeng else pd.Series(False, index=R.index), kw, h_end, 3, 7, True),
    ]
    out = []
    for stage, mask, d0, d1, pre, post, room_stage in specs:
        if pd.isna(d0):
            continue
        d1 = d0 if pd.isna(d1) else d1
        x = R[mask & (R.date >= d0 - pd.Timedelta(days=pre)) & (R.date <= d1 + pd.Timedelta(days=post))]
        for _, r in x.iterrows():
            d = r["date"]
            if d0 <= d <= d1:
                when = "머무는 중" if room_stage else "그날"
            elif d < d0:
                when = f"들어오기 {(d0 - d).days}일 전" if room_stage else f"{(d0 - d).days}일 전"
            else:
                when = f"나간 뒤 {(d - d1).days}일" if room_stage else "다음날" if (d - d1).days == 1 else f"{(d - d1).days}일 뒤"
            out.append({"단계": stage, "날짜": d, "시점": when, "장소": r["장소"], "분류": r["분류"], "내용": r["내용"], "업체": r["업체"], "비고": r["비고"]})
    D = pd.DataFrame(out, columns=cols)
    if D.empty:
        return D
    D["_o"] = D["단계"].map({s: i for i, s in enumerate(REPAIR_STAGES)})
    return D.sort_values(["_o", "날짜"]).drop(columns="_o").reset_index(drop=True)


def anomaly_repairs(an, R=None, before=30, after=30):
    """이상 감시 표의 줄마다 같은 방의 수리 기록(그 날짜 앞 before일 ~ 뒤 after일) 요약. 예: '08/27 발이실6번 1번쿨러 용접 외 2건'.
    '배양실'(불량률 줄)은 배양실1·2 를 함께 본다."""
    if an is None or an.empty:
        return pd.Series(dtype=str)
    R = repairs() if R is None else R
    if R.empty:
        return pd.Series("", index=an.index)
    L = repairs_by(R, "방")
    out = []
    for _, r in an.iterrows():
        d = pd.Timestamp(r["날짜"])
        want = {"배양실1", "배양실2"} if r["방"] == "배양실" else {r["방"]}
        x = L[L["_key"].isin(want) & (L.date >= d - pd.Timedelta(days=before)) & (L.date <= d + pd.Timedelta(days=after))]
        x = x.drop_duplicates(["date", "내용"]).sort_values("date", ascending=False)
        if x.empty:
            out.append(""); continue
        top = x.iloc[0]
        out.append(f"{top.date:%m/%d} {_short(top['내용'])}" + (f" 외 {len(x) - 1}건" if len(x) > 1 else ""))
    return pd.Series(out, index=an.index)


def room_sort_key(room):
    """방 이름 정렬: 냉각 → 배양 → 발이실 → 생육실 → 새송이 A~D → 살균솥 → 그 밖"""
    import re
    s = str(room)
    m = re.match(r"(\D*)(\d+)", s)
    base, n = (m.group(1), int(m.group(2))) if m else (s, 0)
    rank = [("냉각", 0), ("배양", 1), ("발이실", 2), ("생육실", 3), ("A", 4), ("B", 5), ("C", 6), ("D", 7)]
    r = next((i for k, i in rank if s.startswith(k)), 9 if s.endswith("호기") else 8)
    return (r, base, n, s)


# ───────────────────────── 설비 가동률 (재배 1주기 기준 방끼리 비교, v1.24.1) ─────────────────────────
# 같은 동(새송이 A~D동)·팽이 발이실·팽이 생육실은 방마다 냉방기·난방기·가습기·환기(시로코팬) 사양이 같다.
# 재배 패턴(주기 안의 날짜)마다 쓰는 양이 다르므로, 같은 묶음에서 '주기 n일째'가 같고 시작일이 가까운(±21일, 날씨가 비슷한)
# 다른 방 주기들의 중앙값을 기대값으로 두고, 이 방이 한 주기 동안 그보다 얼마나 더 돌았나(%p)를 본다.
EQUIP = (("cool", "냉방"), ("heat", "난방"), ("humid", "가습"), ("co2r", "환기"))
EQUIP_NAMES = dict(EQUIP)
EQUIP_GROUPS = ("새송이 A동", "새송이 B동", "새송이 C동", "새송이 D동", "팽이 발이실", "팽이 생육실")
EQUIP_NEAR_DAYS = 21          # 기대값을 만들 때 시작일이 이만큼 안쪽인 다른 방 주기만 (계절·날씨를 맞추려고)
EQUIP_MIN_PEERS = 3           # 그날의 기대값을 만들 다른 주기 수
EQUIP_MIN_DAYS = 5            # 주기 하나를 평가할 최소 일수
EQUIP_HIGH = 10               # 한 주기 평균이 기대보다 10%p 넘게 높으면 '유독 높음'


def equip_cycle_days(PE=None, SE=None, K=None):
    """재배 주기 × 일차 가동률(%) 표. 새송이 = 입상~폐상(배치), 팽이 발이실 = 입상~권지 전날, 팽이 생육실 = 권지~수확.
    반환 열: 묶음, room, cyc(주기 id), 시작, date, cday(주기 안 n일째, 첫날=1), cool·heat·humid·co2r(%), 기대(각 _exp), 차이(각 _ex)"""
    parts = []
    if SE is not None and not SE.empty:
        x = SE[SE["phase"] != "배양"].copy()
        x = x[x["room"].astype(str).str.match(r"^[A-D]\d+$")]
        x["묶음"] = "새송이 " + x["room"].str[0] + "동"
        x["cyc"] = x["bid"]
        x["시작"] = pd.to_datetime(x["date"]) - pd.to_timedelta(x["cday"], unit="D")      # 새송이 cday 는 입상일=0
        parts.append(x)
    if PE is not None and not PE.empty:
        x = PE[PE["phase"].isin(["발이실", "생육실"])].copy()
        x["묶음"] = "팽이 " + x["phase"]
        x["cyc"] = x["bid"] + "|" + x["phase"]
        x["시작"] = pd.to_datetime(x["date"]) - pd.to_timedelta(x["cday"] - 1, unit="D")   # 팽이 cday 는 입상일=1
        if K is not None and not K.empty and "권지일" in K:                               # 생육실 주기는 권지일부터
            kw = K.drop_duplicates("bid").set_index("bid")["권지일"]
            g_ = x["phase"] == "생육실"
            x.loc[g_, "시작"] = pd.to_datetime(x.loc[g_, "bid"].map(kw)).fillna(x.loc[g_, "시작"])
        parts.append(x)
    if not parts:
        return pd.DataFrame()
    cols = ["묶음", "room", "cyc", "시작", "date", "run"] + [c for c, _ in EQUIP]
    D = pd.concat([p[[c for c in cols if c in p]] for p in parts], ignore_index=True)
    D["date"] = pd.to_datetime(D["date"])
    D["시작"] = pd.to_datetime(D["시작"]).dt.normalize()
    D["cday"] = (D["date"] - D["시작"]).dt.days + 1
    low = D["run"].fillna(0) < 0.1 if "run" in D else pd.Series(False, index=D.index)       # 거의 안 돌린 날(비우는 날 등)은 뺀다
    for c, _ in EQUIP:
        D[c] = (pd.to_numeric(D[c], errors="coerce") * 100).where(~low)
        D[c + "_exp"] = np.nan
    for (_, _), g in D.groupby(["묶음", "cday"]):
        if len(g) < EQUIP_MIN_PEERS + 1:
            continue
        st_ = g["시작"].to_numpy(dtype="datetime64[D]").astype(np.int64)
        rm = g["room"].to_numpy()
        near = (np.abs(st_[:, None] - st_[None, :]) <= EQUIP_NEAR_DAYS) & (rm[:, None] != rm[None, :])
        for c, _ in EQUIP:
            v = g[c].to_numpy(dtype=float)
            M = np.where(near & ~np.isnan(v)[None, :], v[None, :], np.nan)
            cnt = (~np.isnan(M)).sum(axis=1)
            with np.errstate(all="ignore"):
                import warnings
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", RuntimeWarning)
                    med = np.nanmedian(M, axis=1)
            D.loc[g.index, c + "_exp"] = np.where(cnt >= EQUIP_MIN_PEERS, med, np.nan)
    for c, _ in EQUIP:
        D[c + "_ex"] = D[c] - D[c + "_exp"]
    return D


def equip_cycles(D):
    """주기 하나당 한 줄: 묶음, 방, 주기, 시작, 끝, 일수, 설비별 평균 가동률·기대값·차이(%p). 차이는 기대값이 있는 날이 5일 이상일 때만"""
    if D is None or D.empty:
        return pd.DataFrame()
    rows = []
    for cyc, g in D.groupby("cyc"):
        r = {"묶음": g["묶음"].iloc[0], "방": g["room"].iloc[0], "주기": cyc.split("|")[0], "cyc": cyc,
             "시작": g["시작"].min(), "끝": g["date"].max(), "일수": int(g["date"].nunique())}
        for c, n in EQUIP:
            ok = g[c + "_ex"].notna()
            r[n] = g[c].mean()
            r[n + " 기대"] = g.loc[ok, c + "_exp"].mean() if ok.sum() >= EQUIP_MIN_DAYS else np.nan
            r[n + " 차이"] = g.loc[ok, c + "_ex"].mean() if ok.sum() >= EQUIP_MIN_DAYS else np.nan
        rows.append(r)
    return pd.DataFrame(rows).sort_values(["묶음", "방", "시작"]).reset_index(drop=True)


def equip_rooms(C_, group, n_cycles=1, end=None):
    """묶음 하나의 방별 비교: 방마다 최근 n_cycles 주기(시작일 기준, 기대값이 있는 주기만)의 설비별 차이 평균(%p)·평균 가동률,
    '유독 높은 항목'(차이 ≥ EQUIP_HIGH 이고 그 주기들 대부분에서 높음)"""
    X = C_[C_["묶음"] == group]
    if end is not None:
        X = X[X["시작"] <= pd.Timestamp(end)]
    ex_cols = [n + " 차이" for _, n in EQUIP]
    X = X[X[ex_cols].notna().any(axis=1)]
    if X.empty:
        return pd.DataFrame()
    rows = []
    for room, g in X.groupby("방"):
        g = g.sort_values("시작").tail(n_cycles)
        r = {"방": room, "주기": ", ".join(g["주기"]), "기간": f"{g['시작'].min():%m/%d}~{g['끝'].max():%m/%d}", "주기 수": len(g)}
        high = []
        for _, n in EQUIP:
            r[n] = g[n].mean()
            r[n + " 차이"] = g[n + " 차이"].mean()
            k = int((g[n + " 차이"] >= EQUIP_HIGH / 2).sum())
            if pd.notna(r[n + " 차이"]) and r[n + " 차이"] >= EQUIP_HIGH and k >= max(1, (len(g) + 1) // 2):
                high.append((r[n + " 차이"], n))
        r["유독 높은 항목"] = " · ".join(f"{n} +{v:.0f}%p" for v, n in sorted(high, reverse=True)) or "—"
        r["_n_high"] = len(high)
        r["_sum"] = np.nansum([max(0, r[n + " 차이"]) if pd.notna(r[n + " 차이"]) else 0 for _, n in EQUIP])
        rows.append(r)
    S = pd.DataFrame(rows)
    S["_o"] = S["방"].map(room_sort_key)
    return S.sort_values("_o").drop(columns="_o").reset_index(drop=True)


# ───────────────────────── 종균·액탱크 ─────────────────────────
@_memo("all")
def tank_batches():
    """액탱크 배치 하나당 한 줄: 종균 관리 대장(계통·세대·pH·접종일) + 배양실 작업 일지(사용 시 pH·배지·비고)
    + 살균솥 액탱크 사이클(솥·2차유지·F0) + 균긁기 결과(불량률) + 팽이 사슬(병당중량·QC)."""
    import re
    from . import etl_retort
    S = etl_logs.load("spawn_tanks")
    if S.empty:
        return pd.DataFrame()
    S = S.dropna(subset=["일시"]).copy()
    S["탱크NO"] = S["탱크NO"].astype("Int64")
    # 작업 일지: 접종에 쓴 날(코드 일치) → 사용 시 종균pH·접종배지·살균후pH / 만든 날(일시) → 비고
    D = etl_logs.load("tank_daily")
    if not D.empty:
        use = D.dropna(subset=["접종탱크코드"]).drop_duplicates("접종탱크코드", keep="last")
        S = S.merge(use[["접종탱크코드", "date", "종균pH", "접종배지", "살균후pH"]].rename(columns={"접종탱크코드": "코드", "date": "사용일"}), on="코드", how="left")
        ok = S["사용일"].notna() & (S["사용일"] >= S["일시"]) & (S["사용일"] <= S["일시"] + pd.Timedelta(days=14))
        S["접종일"] = S["접종일"].fillna(S["사용일"].where(ok))
        S["액배양일"] = (S["접종일"] - S["일시"]).dt.days
        S.loc[(S["액배양일"] < 0) | (S["액배양일"] > 30), "액배양일"] = np.nan
        mk = D[["date", "비고"]].dropna().rename(columns={"date": "일시", "비고": "생성일비고"}).drop_duplicates("일시")
        S = S.merge(mk, on="일시", how="left")
    # 살균솥: 탱크 접종(일시) 전에 끝난 가장 최근 액탱크 사이클 = 이 탱크 배지를 살균한 회차.
    # 액탱크는 오후에 살균·냉각하고 다음 날(주말이면 사흘 뒤) 플라스크 균을 넣으므로, 같은 날 사이클이 아니라 그 전 사이클이다.
    # 살균후대기일 = 살균 끝난 날부터 탱크 접종까지 달력 일수(평소 1~2일, 주말 3일). 길어지면 냉각된 배지에 잡균이 먼저 자랄 수 있다.
    try:
        CY = etl_retort.load_cycles()
    except Exception:
        CY = pd.DataFrame()
    if not CY.empty and "구분" in CY:
        C = CY[CY["구분"] == "액탱크"].dropna(subset=["end"]).copy()
        C["살균일"] = C["end"].dt.normalize()
        agg = C.groupby("살균일").agg(살균솥=("unit", lambda x: ",".join(sorted(set(x)))), 살균시작=("start", "min"), 살균종료=("end", "max"),
                                    살균2차유지분=("2차유지분", "mean"), 살균최고온도=("최고온도", "mean"), 살균F0=("F0", "mean"),
                                    살균중단=("중단횟수", "sum")).reset_index().sort_values("살균일")
        S = S.sort_values("일시")
        S = pd.merge_asof(S, agg, left_on="일시", right_on="살균일", direction="backward", allow_exact_matches=False)
        S["살균후대기일"] = (S["일시"].dt.normalize() - S["살균일"]).dt.days
        far = S["살균후대기일"] > getattr(C, "TANK_LINK_MAX_DAYS", 10)
        for c in ["살균일", "살균솥", "살균시작", "살균종료", "살균2차유지분", "살균최고온도", "살균F0", "살균중단", "살균후대기일"]:
            S.loc[far, c] = np.nan if c not in ("살균일", "살균시작", "살균종료") else pd.NaT
        # 같은 살균분(같은 사이클 배지)으로 만든 탱크 수 — 대기일만 다른 형제 탱크끼리 비교할 수 있다
        S["같은살균탱크"] = S.groupby("살균일")["코드"].transform("size")
    # 균긁기 결과: 팽이는 (접종일, 탱크NO), 새송이는 접종일
    P = etl_logs.load("cult_scrape_paengi")
    if not P.empty and "탱크" in P:
        rows = []
        for _, r in P.dropna(subset=["접종일"]).iterrows():
            tanks = [int(t) for t in re.split(r"[,/. ]+", str(r["탱크"])) if t.strip().isdigit()]
            for t in tanks:
                rows.append({"접종일": r["접종일"], "탱크NO": t, "배양출고": (r["배양출고"] or 0) / len(tanks), "긁기불량": (r["불량"] or 0) / len(tanks)})
        if rows:
            PT = pd.DataFrame(rows).groupby(["접종일", "탱크NO"]).sum().reset_index(); PT["탱크NO"] = PT["탱크NO"].astype("Int64")
            S = S.merge(PT, on=["접종일", "탱크NO"], how="left")
    Q = etl_logs.load("cult_scrape_ss")
    if not Q.empty:
        QT = Q.dropna(subset=["접종일"]).groupby("접종일").agg(배양출고_ss=("배양출고", "sum"), 긁기불량_ss=("불량", "sum")).reset_index()
        S = S.merge(QT, on="접종일", how="left")
        ss = S["품종"] == "새송이"
        for a, b in (("배양출고", "배양출고_ss"), ("긁기불량", "긁기불량_ss")):
            if a not in S:
                S[a] = np.nan
            S.loc[ss, a] = S.loc[ss, b]
        S = S.drop(columns=["배양출고_ss", "긁기불량_ss"])
    if "배양출고" in S:
        S["긁기불량률%"] = (100 * S["긁기불량"] / S["배양출고"]).round(2)
    # 팽이 사슬: 접종일·탱크가 맞는 배치의 병당중량·QC
    try:
        K = paengi_chain()
    except Exception:
        K = pd.DataFrame()
    if not K.empty and "접종일" in K:
        rows = []
        for _, r in K.dropna(subset=["접종일"]).iterrows():
            tanks = [int(t) for t in re.split(r"[,/. ]+", str(r.get("탱크") or "")) if t.strip().isdigit()]
            for t in tanks:
                rows.append({"접종일": r["접종일"], "탱크NO": t, "병당중량": r.get("병당중량_표시"), "QC": r.get("QC")})
        if rows:
            KT = pd.DataFrame(rows).groupby(["접종일", "탱크NO"]).agg(병당중량=("병당중량", "mean"), QC=("QC", "mean"), 수확배치=("병당중량", "size")).reset_index()
            KT["탱크NO"] = KT["탱크NO"].astype("Int64")
            S = S.merge(KT, on=["접종일", "탱크NO"], how="left")
    S["유래"] = S["유래"].astype(str).str.replace(r"\s+", " ", regex=True).str.strip().replace({"None": None, "nan": None})
    return S.sort_values("일시", ascending=False).reset_index(drop=True)

# ───────────────────────── 배치 이력서 · 병목 찾기 ─────────────────────────
# 단계별 지표 정의: (열 이름, 단계, 표시 이름, 단위, 방향) — 방향 +1 = 클수록 좋음, -1 = 작을수록 좋음, 0 = 기준값과 가까울수록 좋음
def weather_daily():
    """외부 날씨 일별 자료 (없으면 빈 표). weather.update() 가 채운다."""
    from . import weather
    return weather.load()


def _phase_weather(PE, pairs):
    """배치×구간별 외기온 평균·비 온 일수. pairs = [(PE의 phase 값, 붙일 이름), ...]"""
    W = weather_daily()
    if PE.empty or W.empty:
        return pd.DataFrame(columns=["bid"])
    w = W[["date", "외기온", "비"]].copy()
    e = PE[["bid", "phase", "date"]].merge(w, on="date", how="left")
    out = None
    for ph, name in pairs:
        g = e[e.phase == ph].groupby("bid").agg(**{f"{name}외기": ("외기온", "mean"), f"{name}비일수": ("비", "sum")})
        out = g if out is None else out.join(g, how="outer")
    return (out.reset_index() if out is not None else pd.DataFrame(columns=["bid"]))


STAGE_METRICS = [
    ("종균pH", "종균", "탱크 pH", "", 0), ("액배양일", "종균", "액배양 일수", "일", 0), ("종균세대", "종균", "종균 세대", "", -1),
    ("배지pH", "배지", "배지 pH", "", 0), ("배지수분", "배지", "배지 수분", "%", 0), ("배지품온", "배지", "입병 시 배지 품온", "℃", 0), ("충진시간", "배지", "충진 시간", "", 0), ("배지함량", "배지", "영양원 함량", "g", 0),
    ("살균F0", "살균", "살균 F0(최소)", "", 1), ("살균2차유지분", "살균", "2차 유지(최소)", "분", 1), ("살균최고온도", "살균", "최고온도(최소)", "℃", 1), ("살균중단", "살균", "살균 중단", "회", -1),
    ("냉각temp_max", "냉각", "냉각실 최고(입고 시)", "℃", 0), ("냉각temp", "냉각", "냉각실 평균온도", "℃", 0), ("냉각temp_min", "냉각", "냉각실 최저(접종 아침)", "℃", 0),
    ("냉각hum_ex", "냉각", "냉각실 습도(바깥 대비)", "%p", -1), ("접종온도", "냉각", "접종 시 배지 온도", "℃", 0),
    ("접종손실률%", "접종", "접종 손실률", "%", -1),
    ("배양외기", "배양", "배양기간 바깥 기온", "℃", 0),
    ("배양일수", "배양", "배양 일수", "일", 0), ("배양temp", "배양", "배양실 온도", "℃", 0), ("배양hum", "배양", "배양실 습도", "%", -1), ("배양co2", "배양", "배양실 CO2", "ppm", -1),
    ("긁기불량률%", "배양", "균긁기 불량률", "%", -1),
    ("발이외기", "발이", "발이기간 바깥 기온", "℃", 0), ("발이비일수", "발이", "발이기간 비 온 날", "일", 0),
    ("발이실체류", "발이", "발이실 체류", "일", 0), ("발이temp", "발이", "발이실 온도", "℃", 0), ("발이hum", "발이", "발이실 습도", "%", 0), ("발이co2", "발이", "발이실 CO2", "ppm", 0),
    ("발이track", "발이", "발이실 추종오차", "℃", -1), ("억제12_14", "발이", "12~14일차 온도", "℃", -1), ("권지불량률%", "발이", "권지 불량률", "%", -1),
    ("생육외기", "생육", "생육기간 바깥 기온", "℃", 0), ("생육비일수", "생육", "생육기간 비 온 날", "일", 0),
    ("생육실체류", "생육", "생육실 체류", "일", 0), ("생육temp", "생육", "생육실 온도", "℃", 0), ("생육hum", "생육", "생육실 습도", "%", 0), ("생육co2", "생육", "생육실 CO2", "ppm", 0),
    ("생육track", "생육", "생육실 추종오차", "℃", -1),
    ("총일수", "수확", "입상→수확 일수", "일", 0), ("병당중량_표시", "수확", "병당중량", "g", 1), ("QC", "수확", "QC 점수", "점", 1), ("상등급비중", "수확", "상등급 비중", "%", 1),
]
STAGE_ENV_COLS = {"냉각temp_max", "냉각temp", "냉각temp_min", "냉각hum", "냉각hum_ex",
            "배양temp", "배양hum", "배양co2",
            "발이temp", "발이hum", "발이co2", "발이track", "억제12_14",
            "생육temp", "생육hum", "생육co2", "생육track"}


def env_start():
    """유니팜 서버가 보관 중인 환경 데이터의 시작일(보관 기간 6개월)."""
    try:
        e = env_daily()
        return pd.Timestamp(e.date.min()) if not e.empty else pd.NaT
    except Exception:
        return pd.NaT


OUTCOMES = {"병당중량_표시": ("병당중량", 1), "QC": ("QC 점수", 1), "긁기불량률%": ("균긁기 불량률", -1), "권지불량률%": ("권지 불량률", -1)}


def cooling_hum_model(env=None):
    """냉각실(두 방 평균) 하루 습도 ~ 그날 바깥 공기 수분량(g/m³). 1 g/m³ 구간별 중앙값을 이은 곡선 (x, y).
    바깥이 8 g/m³ 넘으면 냉각기 제습 한계로 66~68% 에서 평평해진다."""
    env = env_daily() if env is None else env
    w = weather_daily()
    if env.empty or w is None or w.empty:
        return None
    w = w.set_index("date")
    T, RH = w["외기온"], w["외기습도"]
    ah = 6.112 * np.exp(17.67 * T / (T + 243.5)) * RH * 2.1674 / (273.15 + T)
    h = env[env.room.isin(["냉각1실", "냉각실2"])].groupby("date").hum.mean()
    d = pd.DataFrame({"hum": h, "ah": ah}).dropna()
    if len(d) < 60:
        return None
    d["b"] = pd.cut(d.ah, np.arange(0, 40, 1.0))
    cur = d.groupby("b", observed=True).agg(x=("ah", "median"), y=("hum", "median"), n=("hum", "size"))
    cur = cur[cur.n >= 3]
    return (cur.x.values, cur.y.values, ah, h)


def cooling_hum_excess(env=None):
    """날짜별 '냉각실 습도 − 바깥 수분량으로 예상한 습도'(%p). +면 바깥에 비해 습함."""
    m = cooling_hum_model(env)
    if m is None:
        return pd.Series(dtype=float)
    x, y, ah, h = m
    d = pd.DataFrame({"hum": h, "ah": ah}).dropna()
    return (d.hum - np.interp(d.ah, x, y)).round(1)


def paengi_stage_table(K=None, PE=None, env=None):
    """팽이 배치마다 전 공정 지표를 한 줄로: 종균(탱크)·살균·접종·배양·발이·생육·수확."""
    import re
    from . import etl_retort
    K = paengi_chain() if K is None else K.copy()
    if K.empty:
        return pd.DataFrame()
    env = env_daily() if env is None else env
    PE = paengi_batch_env(K, env) if PE is None else PE
    # 종균: 접종일 + 탱크 번호
    try:
        S = tank_batches()
    except Exception:
        S = pd.DataFrame()
    if not S.empty:
        S = S.dropna(subset=["접종일"]).copy(); S["탱크NO"] = pd.to_numeric(S["탱크NO"], errors="coerce")
        rows = []
        for _, r in K.iterrows():
            tanks = [int(t) for t in re.split(r"[,/. ]+", str(r.get("탱크") or "")) if t.strip().isdigit()]
            m = S[(S["접종일"] == r["접종일"]) & (S["탱크NO"].isin(tanks))] if tanks else S.iloc[0:0]
            if m.empty and pd.notna(r["접종일"]):
                m = S[(S["접종일"] == r["접종일"]) & (S["품종"] == "팽이")]
            rows.append({"bid": r.bid, "종균코드": ", ".join(m["코드"].astype(str)) or None, "종균유래": m["유래"].iloc[0] if len(m) else None,
                         "종균세대": m["세대"].mean() if len(m) else np.nan, "종균pH": m["pH"].mean() if len(m) else np.nan,
                         "액배양일": m["액배양일"].mean() if len(m) else np.nan, "종균교반": m["교반"].iloc[0] if len(m) else None,
                         "탱크대기일": m["살균후대기일"].max() if len(m) and "살균후대기일" in m else np.nan})
        K = K.merge(pd.DataFrame(rows), on="bid", how="left")
    # 살균: 접종 전날 배지 사이클
    try:
        CY = etl_retort.load_cycles()
    except Exception:
        CY = pd.DataFrame()
    if not CY.empty and "구분" in CY:
        C = CY[CY["구분"] == "배지"].copy(); C["d"] = C.start.dt.normalize()
        g = C.groupby("d").agg(살균솥수=("unit", "size"), 살균솥=("unit", lambda x: ",".join(sorted(set(x)))), 살균F0=("F0", "min"), 살균2차유지분=("2차유지분", "min"),
                              살균최고온도=("최고온도", "min"), 살균중단=("중단횟수", "sum")).reset_index()
        K["살균일"] = K["접종일"] - pd.Timedelta(days=1)
        K = K.merge(g, left_on="살균일", right_on="d", how="left").drop(columns=["d"])
    # 솥 단위 입병 기록 (배지 pH·수분·품온, 살균기별 사이클)
    try:
        K = loads_stage_for_paengi(K)
    except Exception:
        pass
    # 냉각: 살균일 저녁 입고 → 접종일 아침까지 냉각1실·냉각실2 (방 배정 기록 없음 → 두 방 평균)
    if "살균일" not in K:
        K["살균일"] = K["접종일"] - pd.Timedelta(days=1)
    cool = env[env.room.isin(["냉각1실", "냉각실2"])] if not env.empty else pd.DataFrame()
    if not cool.empty:
        c = cool.groupby("date").agg(t=("temp", "mean"), tmin=("temp_min", "min"), tmax=("temp_max", "max"), h=("hum", "mean"))
        rows = []
        for _, r in K.iterrows():
            d0, d1 = r.get("살균일"), r.get("접종일")
            if pd.isna(d0) or pd.isna(d1):
                continue
            a, b = c.loc[d0] if d0 in c.index else None, c.loc[d1] if d1 in c.index else None
            rows.append({"bid": r.bid, "냉각temp": np.nanmean([x.t for x in (a, b) if x is not None]) if (a is not None or b is not None) else np.nan,
                         "냉각temp_max": a.tmax if a is not None else np.nan, "냉각temp_min": b.tmin if b is not None else np.nan,
                         "냉각hum": np.nanmean([x.h for x in (a, b) if x is not None]) if (a is not None or b is not None) else np.nan})
        if rows:
            K = K.merge(pd.DataFrame(rows), on="bid", how="left")
        # 바깥 대비 냉각실 습도: 냉각실은 헤파로 바깥 공기를 계속 넣는 양압 구조라 습도가 바깥 수분량을 따라간다.
        #  그날 바깥 수분량으로 예상한 습도와 실제의 차이(%p)를 살균일·접종일 평균으로 → 계절 효과를 뺀 냉각실 상태
        try:
            ex = cooling_hum_excess(env)
            if not ex.empty:
                K["냉각hum_ex"] = [np.nanmean([ex.get(d) for d in (r.get("살균일"), r.get("접종일")) if pd.notna(d) and d in ex.index] or [np.nan])
                                  for _, r in K.iterrows()]
        except Exception:
            pass
    # 환경 요약: 구간별 평균
    if not PE.empty:
        def summ(ph, name):
            e = PE[PE.phase == ph]
            if e.empty:
                return pd.DataFrame(columns=["bid"])
            a = e.groupby("bid").agg(**{f"{name}temp": ("temp", "mean"), f"{name}hum": ("hum", "mean"), f"{name}co2": ("co2", "mean"), f"{name}track": ("track_err", "mean")})
            return a.reset_index()
        for ph, name in (("배양", "배양"), ("발이실", "발이"), ("생육실", "생육")):
            K = K.merge(summ(ph, name), on="bid", how="left")
        sup = PE[(PE.phase == "발이실") & PE.cday.between(12, 14)].groupby("bid").temp.mean().rename("억제12_14").reset_index()
        K = K.merge(sup, on="bid", how="left")
        WX = _phase_weather(PE, [("배양", "배양"), ("발이실", "발이"), ("생육실", "생육")])
        if not WX.empty:
            K = K.merge(WX, on="bid", how="left")
    return K


def dossier_group(ST, b, ref="같은 계절"):
    """배치 이력서의 비교 배치(수확 완료). ref: '같은 계절'(입상 계절) | '전체' | '같은 달'(입상 월).
    배치가 8개 미만이면 한 단계 넓힌다(같은 달 → 같은 계절 → 전체). 반환 (DataFrame, 실제로 쓴 기준 설명)"""
    done = ST[ST["완결"]] if "완결" in ST else ST
    if ref == "같은 달" and "month" in done and pd.notna(b.get("month")):
        g = done[done.month == b.month]
        if len(g) >= 8:
            return g, f"같은 달({b.month} 입상)"
        ref, note = "같은 계절", " — 그 달 배치가 적어 같은 계절로"
    else:
        note = ""
    if ref == "같은 계절" and "season" in done and pd.notna(b.get("season")):
        g = done[done.season == b.season]
        if len(g) >= 8:
            return g, f"같은 계절({b.season} 입상){note}"
        note = " — 같은 계절 배치가 적어 전체로"
    return done, f"전체{note}"


def batch_dossier(bid, ST, ref="같은 계절"):
    """배치 하나의 단계별 지표 표: 항목, 값, 평균(비교군), 차이, 판정, n(비교 배치 수). ref: '같은 계절' | '전체' | '같은 달'.
    QC 점수는 서식(2026-06-19 A→B)이 바뀌면 점수 수준이 달라 같은 서식 배치끼리만 견준다."""
    if ST.empty or bid not in set(ST.bid):
        return pd.DataFrame(), None
    b = ST[ST.bid == bid].iloc[0]
    done, _ = dossier_group(ST, b, ref)
    rows = []
    e0 = env_start()
    for col, stage, name, unit, direction in STAGE_METRICS:
        if col not in ST:
            continue
        grp = done
        if col == "QC" and "QC서식" in done and pd.notna(b.get("QC서식")):
            grp = done[done["QC서식"] == b["QC서식"]]
        v = b.get(col); mu = grp[col].mean(); sd = grp[col].std(); nn = int(grp[col].notna().sum())
        if pd.isna(v):
            why = "자료 없음"
            if col in STAGE_ENV_COLS and pd.notna(e0):
                bd = b.get("입상일") if pd.notna(b.get("입상일")) else b.get("접종일")
                if pd.notna(bd) and pd.Timestamp(bd) < e0:
                    why = "환경 기록 이전"
            rows.append({"단계": stage, "항목": name, "값": None, "평균": mu, "차이": None, "z": None, "판정": why, "단위": unit, "n": nn}); continue
        z = (v - mu) / sd if sd and sd > 0 else 0
        # v1.22.0: 주의 z 1.5·나쁨 2.0·평소와 다름 2.0 (예전 1.0/1.5/1.5 는 배치마다 7~8개씩 표시돼 산만했음). '약간 다름'은 없앰
        zw, zb, zd = C.RULES.get("z_warn", 1.0), C.RULES.get("z_bad", 1.5), C.RULES.get("z_diff", 1.5)
        if direction == 0:
            verdict = "평소와 다름" if abs(z) >= zd else "보통"
        else:
            good = z * direction
            verdict = "나쁨" if good <= -zb else ("주의" if good <= -zw else ("좋음" if good >= zw else "보통"))
        rows.append({"단계": stage, "항목": name, "값": v, "평균": mu, "차이": v - mu, "z": z, "판정": verdict, "단위": unit, "n": nn})
    return pd.DataFrame(rows), b


# ───────────────────────── 배치 순위 (비교 기준별, v1.23.2) ─────────────────────────
RANK_BASES = ("같은 계절", "전체", "같은 달")
# (열, 이름, 단위, 방향 +1 높을수록 좋음 / -1 낮을수록 좋음, 소수 자리)
RANK_METRICS = (("QC", "QC 점수", "점", 1, 1), ("_불량", "불량률 (긁기+권지)", "%", -1, 2), ("병당중량_표시", "병당중량", "g", 1, 0))


def _rank_frame(ST):
    d = ST.copy()
    num = lambda c: pd.to_numeric(d[c], errors="coerce") if c in d else pd.Series(np.nan, index=d.index)
    b1, b2 = num("긁기불량률%"), num("권지불량률%")
    bad = b1.fillna(0) + b2.fillna(0)
    bad[b1.isna() & b2.isna()] = np.nan
    d["_불량"], d["QC"], d["병당중량_표시"] = bad, num("QC"), num("병당중량_표시")
    d["_fmt"] = d["QC서식"].fillna("").astype(str) if "QC서식" in d else ""
    d["_done"] = d["완결"].fillna(False).astype(bool) if "완결" in d else True
    return d


def _rank_members(d, b, basis):
    """순위를 매기는 비교군(수확 완료). 같은 계절 = 공식 종합평가와 같은 묶음, 전체 = 같은 QC 서식 전부, 같은 달 = 입상 월·QC 서식이 같은 배치"""
    if not b.get("_fmt"):                       # QC 기록이 아직 없는 배치: 서식을 따지지 않고 묶음만 (순위는 매기지 않음)
        if basis == "같은 계절":
            return d["_done"] & (d["season"] == b.get("season"))
        if basis == "같은 달":
            return d["_done"] & (d["month"] == b.get("month"))
        return d["_done"]
    if basis == "같은 계절":
        keys = str(b.get("비교군키") or f"{b.get('season')}|{b.get('_fmt')}").split("+")
        return d["_done"] & (d["season"].fillna("") + "|" + d["_fmt"]).isin(keys)
    if basis == "같은 달":
        return d["_done"] & (d["month"] == b.get("month")) & (d["_fmt"] == b.get("_fmt"))
    return d["_done"] & (d["_fmt"] == b.get("_fmt"))


def _rank_scores(m):
    """비교군 m 안에서 지표별 백분위 점수(100 = 가장 좋음)와 종합 점수(셋의 평균, 셋 다 있어야)"""
    p = {}
    for col, _, _, hi, _ in RANK_METRICS:
        v = m[col]
        r = v.rank(pct=True) * 100
        p[col] = (r if hi > 0 else 100 - r) if v.notna().sum() >= 5 else pd.Series(np.nan, index=m.index)
    return p, (p["QC"] + p["_불량"] + p["병당중량_표시"]) / 3


def _grade_of(top):
    return np.where(pd.isna(top), "—", np.where(top <= 25, "좋음", np.where(top > 75, "미흡", "보통")))


def pos_text(rank, n):
    """순위 → 위쪽 절반은 '상위 n%', 아래쪽 절반은 '하위 n%' (꼴찌를 '상위 100%'라고 쓰지 않게). 1% 아래는 1%"""
    try:
        rank, n = int(rank), int(n)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    if 100 * rank / n <= 50:
        return f"상위 {max(1, round(100 * rank / n))}%"
    return f"하위 {max(1, round(100 * (n - rank + 1) / n))}%"


RANK_MIN_N = 8      # 같은 달 묶음(순위가 매겨지는 배치)이 이보다 적으면 같은 계절(공식)로 — 배치 이력서 비교 배치(dossier_group)와 같은 규칙


def rank_table(ST, basis="같은 계절"):
    """비교 기준별 배치 순위 (팽이). 같은 계절은 공식 종합평가(grade_batches) 그대로.
    반환 DataFrame(index=bid): 점수(0~100), 순위, 배치수, 상위%, 등급, 기준(실제로 쓴 비교 기준 — 같은 달이 적으면 '같은 계절')"""
    if ST is None or ST.empty:
        return pd.DataFrame(columns=["점수", "순위", "배치수", "상위%", "등급", "기준"])
    d = _rank_frame(ST)
    official = pd.DataFrame({"점수": d.get("종합점수"), "순위": d.get("계절순위"), "배치수": d.get("계절배치수"),
                             "상위%": d.get("계절상위%"), "등급": d.get("종합평가")}, index=d.index)
    if basis == "같은 계절":
        out = official.assign(기준="같은 계절")
    else:
        key = d["_fmt"] if basis == "전체" else d["month"].fillna("").astype(str) + "|" + d["_fmt"]
        sc_all, rk, nn = (pd.Series(np.nan, index=d.index) for _ in range(3))
        for k in key[d["_done"]].unique():
            m = d[d["_done"] & (key == k)]
            _, sc = _rank_scores(m)
            ok = sc.notna()
            if ok.any():
                r = sc[ok].rank(ascending=False, method="min")
                sc_all[r.index], rk[r.index], nn[r.index] = sc[ok], r, int(ok.sum())
        top = (100 * rk / nn).round(0).clip(lower=1)
        out = pd.DataFrame({"점수": sc_all.round(0), "순위": rk, "배치수": nn, "상위%": top, "등급": _grade_of(top), "기준": basis}, index=d.index)
        if basis == "같은 달":
            small = d["_done"] & official["순위"].notna() & ~(nn >= RANK_MIN_N)
            out.loc[small, ["점수", "순위", "배치수", "상위%", "등급"]] = official.loc[small, ["점수", "순위", "배치수", "상위%", "등급"]].values
            out.loc[small, "기준"] = "같은 계절"
    out.index = d["bid"].values
    return out


def rank_detail(ST, bid, basis="같은 계절"):
    """화면 설명용 종합평가 근거. 반환 dict — label(비교군 설명), n, rank, top, grade, score,
    rows(지표별 이 배치·비교군 중앙값·비교군 안 위치·백분위 점수), worst/best(가장 깎인·좋은 지표 문장)"""
    if ST is None or ST.empty or bid not in set(ST.bid):
        return None
    d = _rank_frame(ST)
    b = d[d.bid == bid].iloc[0]
    used = basis
    mem = d[_rank_members(d, b, used)]
    p, sc = _rank_scores(mem) if len(mem) else ({}, pd.Series(dtype=float))
    if basis == "같은 달" and int(sc.notna().sum()) < RANK_MIN_N and b["_fmt"]:      # 그 달 배치가 적으면 같은 계절(공식)로 — rank_table 과 같은 규칙
        used = "같은 계절"
        mem = d[_rank_members(d, b, used)]
        p, sc = _rank_scores(mem) if len(mem) else ({}, pd.Series(dtype=float))
    fmt_txt = f" · QC 서식 {b['_fmt']}" if b["_fmt"] else ""
    if used == "같은 계절":
        keys = str(b.get("비교군키") or "").split("+")
        seasons = [k.split("|")[0] for k in keys if k]
        label = (f"같은 계절({'·'.join(seasons)} 합쳐서 — 이번 계절 배치가 아직 적음)" if len(seasons) > 1 and b["_fmt"] else f"같은 계절({b.get('season')} 입상)") + fmt_txt
        if used != basis:
            label += f" — 그 달({b.get('month')}) 배치가 적어 같은 계절로"
    elif used == "같은 달":
        label = f"같은 달({b.get('month')} 입상){fmt_txt}"
    else:
        label = f"전체 기간{fmt_txt}"
    ok = sc.notna()
    rank = int(sc[ok].rank(ascending=False, method="min").get(b.name)) if ok.any() and b.name in sc[ok].index else None
    n = int(ok.sum())
    score = float(sc.get(b.name)) if b.name in sc.index and pd.notna(sc.get(b.name)) else np.nan
    top = max(1, round(100 * rank / n)) if rank and n else np.nan
    rows, pv = [], {}
    for col, name, unit, hi, nd in RANK_METRICS:
        v = b[col]; s = mem[col].dropna(); med = float(s.median()) if len(s) else np.nan
        u = "" if unit == "점" else unit
        if col == "_불량" and pd.notna(v):
            parts = lambda x: f"{float(x):.2f}" if pd.notna(pd.to_numeric(x, errors="coerce")) else "—"
            vt = f"{v:.{nd}f}% (긁기 {parts(b.get('긁기불량률%'))} + 권지 {parts(b.get('권지불량률%'))})"
        elif col == "병당중량_표시" and pd.notna(v):
            vt = f"{v:.{nd}f}g" + (f" ({b.get('중량기준')})" if str(b.get("중량기준") or "—") not in ("—", "nan") else "")
        elif col == "QC" and pd.notna(v):
            vt = f"{v:.{nd}f}" + (" (점검수확)" if b.get("QC종류") == "점검수확" else "")
        else:
            vt = "—"
        if pd.isna(v) or s.empty:
            pos, pc = "—", np.nan
        else:
            worse = int((s < v).sum() if hi > 0 else (s > v).sum())
            better = int((s > v).sum() if hi > 0 else (s < v).sum())
            pos = f"{len(s)}개 중 나쁜 쪽 {worse + 1}번째" if worse <= better else f"{len(s)}개 중 좋은 쪽 {better + 1}번째"
            pc = float(p[col].get(b.name)) if col in p and pd.notna(p[col].get(b.name)) else np.nan
        pv[col] = pc
        rows.append({"지표": name, "이 배치": vt, "비교군 중앙값": (f"{med:.{nd}f}{u}" if pd.notna(med) else "—"), "비교군 안 위치": pos,
                     "백분위 점수": (round(pc) if pd.notna(pc) else None)})

    def _gap(col):
        v, s = b[col], mem[col].dropna()
        med = s.median() if len(s) else np.nan
        if pd.isna(v) or pd.isna(med):
            return ""
        if col == "_불량":
            return f"비교군 중앙값 {med:.2f}%의 {v / med:.1f}배" if med > 0 and v > med else f"비교군 중앙값 {med:.2f}%보다 {abs(v - med):.2f}%p {'낮음' if v < med else '높음'}"
        if col == "QC":
            return f"비교군 중앙값 {med:.1f}보다 {abs(v - med):.1f}점 {'높음' if v > med else '낮음'}"
        return f"비교군 중앙값 {med:.0f}g보다 {abs(v - med):.0f}g {'무거움' if v > med else '가벼움'}"
    have = {k: v for k, v in pv.items() if pd.notna(v)}
    names = {c: nm for c, nm, *_ in RANK_METRICS}
    worst = best = ""
    if have:
        kw = min(have, key=have.get); kb = max(have, key=have.get)
        if have[kw] < 50:
            worst = f"{names[kw]} — {_gap(kw)}"
        if have[kb] >= 50:
            best = f"{names[kb]} — {_gap(kb)}"
    return {"label": label, "basis_used": used, "n": n, "rank": rank, "top": top, "grade": str(_grade_of(top)) if pd.notna(top) else "—",
            "score": score, "rows": rows, "worst": worst, "best": best, "official": (b.get("종합평가"), b.get("계절상위%"), b.get("계절순위"), b.get("계절배치수")),
            "qc_band": b.get("QC판정")}


def bottleneck(ST, outcome="병당중량_표시", worst_frac=0.25, period=None, side="나쁨"):
    """성적이 나쁜(side='나쁨', 하위 worst_frac) 또는 좋은(side='좋음', 상위 worst_frac) 배치들과 나머지의 단계별 지표 차이.
    반환: (지표 차이 표, 대상 배치 표). 표의 '대상 평균' = 고른 쪽 평균."""
    if ST.empty or outcome not in ST:
        return pd.DataFrame(), pd.DataFrame()
    D = ST[ST["완결"]].dropna(subset=[outcome]).copy() if "완결" in ST else ST.dropna(subset=[outcome]).copy()
    if period:
        D = D[D["입상일"] >= D["입상일"].max() - pd.Timedelta(days=period)]
    if len(D) < 8:
        return pd.DataFrame(), D
    name, direction = OUTCOMES[outcome]
    d_eff = direction if side == "나쁨" else -direction          # 좋은 쪽을 고를 땐 방향을 뒤집는다
    q = D[outcome].quantile(worst_frac if d_eff == 1 else 1 - worst_frac)
    bad = D[outcome] <= q if d_eff == 1 else D[outcome] >= q
    D["구분"] = np.where(bad, side, "나머지")
    rows = []
    for col, stage, nm, unit, d_ in STAGE_METRICS:
        if col not in D or col == outcome:
            continue
        a, c = D.loc[bad, col].dropna(), D.loc[~bad, col].dropna()
        if len(a) < 3 or len(c) < 3:
            continue
        sd = D[col].std()
        diff = a.mean() - c.mean()
        eff = diff / sd if sd and sd > 0 else 0
        # 고른 쪽이 이 지표에서 '불리한/유리한 방향'으로 치우쳤는지
        if abs(eff) < 0.5:
            note = "차이 작음"
        elif d_ == 0:
            note = "평소와 다름"
        else:
            note = "불리한 방향" if eff * d_ < 0 else "유리한 방향"
        rows.append({"단계": stage, "항목": nm, "대상 평균": a.mean(), "나머지 평균": c.mean(), "차이": diff, "효과크기": eff, "단위": unit,
                     "n": f"{len(a)}/{len(c)}", "해석": note})
    R = pd.DataFrame(rows)
    if not R.empty:
        R["중요도"] = R["효과크기"].abs()
        R = R.sort_values("중요도", ascending=False)
    return R, D[bad].sort_values(outcome, ascending=(d_eff == 1))

def retort_vs_scrape():
    """살균일(배지 사이클) → 다음날 접종 → 균긁기 불량률. 살균 조건과 배양 결과를 날짜로 잇는다."""
    from . import etl_retort
    CY = etl_retort.load_cycles()
    if CY.empty or "구분" not in CY:
        return pd.DataFrame()
    C = CY[CY["구분"] == "배지"].copy(); C["살균일"] = C.start.dt.normalize()
    g = C.groupby("살균일").agg(솥수=("unit", "size"), 솥=("unit", lambda x: ",".join(sorted(set(x)))), F0최소=("F0", "min"), F0평균=("F0", "mean"),
                              이차유지최소=("2차유지분", "min"), 최고온도최소=("최고온도", "min"), 중단=("중단횟수", "sum"), 총가동최대=("총가동분", "max")).reset_index()
    g["접종일"] = g["살균일"] + pd.Timedelta(days=1)
    J = etl_logs.load("cult_inoc")
    if not J.empty:
        J = J.groupby("일자").agg(품목=("품목", lambda x: "/".join(sorted(set(map(str, x))))), 접종량=("접종량", "sum"), 접종손실=("손실", "sum")).reset_index()
        g = g.merge(J, left_on="접종일", right_on="일자", how="left").drop(columns=["일자"])
    parts = []
    for name, crop in (("cult_scrape_paengi", "팽이"), ("cult_scrape_ss", "새송이")):
        P = scrapes_paengi_raw() if crop == "팽이" else etl_logs.load(name)
        if not P.empty:
            q = P.dropna(subset=["접종일"]).groupby("접종일").agg(배양출고=("배양출고", "sum"), 긁기불량=("불량", "sum"), 긁기일=("긁기일", "min")).reset_index()
            q["품목_긁기"] = crop; parts.append(q)
    if parts:
        Q = pd.concat(parts).groupby("접종일").agg(배양출고=("배양출고", "sum"), 긁기불량=("긁기불량", "sum"), 긁기일=("긁기일", "min"), 품목_긁기=("품목_긁기", "first")).reset_index()
        g = g.merge(Q, on="접종일", how="left")
        g["긁기불량률%"] = (100 * g["긁기불량"] / g["배양출고"]).round(2)
        if "품목" in g:
            g["품목"] = g["품목"].fillna(g["품목_긁기"])
        else:
            g["품목"] = g["품목_긁기"]
        g = g.drop(columns=["품목_긁기"])
    return g.sort_values("살균일", ascending=False).reset_index(drop=True)

# ───────────────────────── 일일 작업 확인표 ─────────────────────────
def _scrape_rooms(g):
    """균긁기 줄들의 방 표시. 재배일보에 '2-8'·'1동3'처럼 적힌 것은 발이실이 아니라 새송이 재배사로 들어간 팽이(전환 방)다 (v1.41.0)."""
    out = []
    for raw, no in zip(g["방_raw"] if "방_raw" in g else [None] * len(g), g["방"] if "방" in g else [None] * len(g)):
        t = str(raw).strip() if raw is not None and str(raw) not in ("", "nan", "None") else ""
        if t and re.search(r"\d\s*(?:-|동)\s*\d", t):
            lab = "재배사 " + re.sub(r"\s*(?:번|호)\s*$", "", re.sub(r"\s*동\s*", "-", t))
        elif pd.notna(no):
            lab = str(int(no))
        else:
            lab = t
        if lab and lab not in out:
            out.append(lab)
    return ", ".join(out)


CHECK_ITEMS = [  # (구분, 항목, 데이터셋, 날짜열, 값 만들기, 요일 기대 규칙 키)
    ("배양센터", "입병·살균", "bottling", "date", lambda g: f"{g['crop'].iloc[0]} {g['bottles'].sum():,.0f}병 · {int(g['batches'].sum())}솥" if len(g) else None),
    ("배양센터", "살균솥 기록", "cycles", "d", lambda g: f"배지 {(g['구분']=='배지').sum()} · 액탱크 {(g['구분']=='액탱크').sum()}" + (f" · 이상 {(g['구분']=='이상').sum()}" if (g['구분']=='이상').any() else "") if len(g) else None),
    ("배양센터", "접종", "cult_inoc", "일자", lambda g: " / ".join(f"{r.품목} {r.접종량:,.0f}병(손실 {r.손실:.0f})" for r in g.itertuples()) if len(g) else None),
    ("배양센터", "액탱크 제조", "spawn_tanks", "일시", lambda g: ", ".join(f"{r.품종} 탱크{int(r.탱크NO) if pd.notna(r.탱크NO) else '?'}" for r in g.itertuples()) if len(g) else None),
    ("배양센터", "팽이 균긁기", "cult_scrape_paengi", "긁기일", lambda g: f"{g['배양출고'].sum():,.0f}병 → 발이실 {_scrape_rooms(g)} · 불량 {100*g['불량'].sum()/g['배양출고'].sum():.2f}%" if len(g) and g['배양출고'].sum() > 0 else None),
    ("배양센터", "새송이 균긁기", "cult_scrape_ss", "긁기일", lambda g: f"{g['배양출고'].sum():,.0f}병 → {', '.join(map(str, g['방_raw'].dropna().unique())) if '방_raw' in g else ''} · 불량 {100*g['불량'].sum()/g['배양출고'].sum():.2f}%" if len(g) and g['배양출고'].sum() > 0 else None),
    ("배양센터", "권지(생육실 입실)", "cult_kwonji", "권지일", lambda g: ", ".join(f"발이실{int(r.발이실)}→생육실{int(r.생육실)} {r.입상량:,.0f}병" for r in g.itertuples() if pd.notna(r.생육실)) if len(g) else None),
    ("팽이", "생산일지(입상·생산)", "paengi_daily", "date", lambda g: f"생산 {g['total_kg'].sum():,.0f}kg · 입상 {g['ipsang'].sum():,.0f}병 (발이실 {g['balsil'].iloc[0]}, 생육실 {g['saengsil'].iloc[0]})" if len(g) and (g['total_kg'].sum() > 0 or g['ipsang'].sum() > 0) else None),
    ("팽이", "수확·QC", "paengi_harvest", "date", lambda g: f"수확방 {g['harvest_rooms'].iloc[0]} · {g['bottles'].sum():,.0f}병 · {g['g_per_bottle'].mean():.0f}g/병" if len(g) else None),
    ("팽이", "제2농장 수확(연우)", "paengi2_harvest", "date", lambda g: f"수확방 {g['harvest_rooms'].iloc[0]} · {g['bottles'].sum():,.0f}병 · {g['g_per_bottle'].mean():.0f}g/병" if len(g) else None),
    ("팽이", "입출고 장부", "ledger_p", "date", lambda g: f"입고 {g[g['type'].isin(['입고','재고','매입','실사'])]['kg'].sum():,.0f}kg · 출고 {g[g['type'].isin(['출고','클레임출고','기타출고','폐기'])]['kg'].sum():,.0f}kg ({len(g)}건)" if len(g) else None),
    ("새송이", "작업일지(생산·작업)", "ss_daily", "date", lambda g: f"생산 {g['kg'].sum():,.0f}kg" + "".join(f" · {ev} {g[ev].iloc[0]}" for ev in ("입상", "뒤집기", "솎기", "수확", "폐상", "탈병") if ev in g and pd.notna(g[ev].iloc[0])) if len(g) and g['kg'].sum() > 0 else None),
    ("새송이", "입출고 장부", "ledger_s", "date", lambda g: f"입고 {g[g['type'].isin(['입고','재고','매입','실사'])]['kg'].sum():,.0f}kg · 출고 {g[g['type'].isin(['출고','클레임출고','기타출고','폐기'])]['kg'].sum():,.0f}kg ({len(g)}건)" if len(g) else None),
    ("환경", "유니팜 로그", "env", "date", lambda g: f"기록 {g['room'].nunique()}개 방 · 운전 중 {int((g['run'] > 0.5).sum())}개" if len(g) else None),
]


# 배양소관리·재배일보는 일과 중에 작업이 안 끝나면 다음날이나 이틀 뒤에 입력한다.
# 그 사이에 뜨는 '빠짐'은 진짜 누락이 아니라 아직 안 적은 것이므로 '입력 대기'로 본다.
CHECK_LAG = {"입병·살균": 2, "접종": 2, "팽이 균긁기": 2, "새송이 균긁기": 2, "권지(생육실 입실)": 2}

# 정규철 재배관리(솥 단위 기록)에 같은 날 기록이 있으면 작업 자체는 있었다는 뜻.
# 다만 이 파일은 앞날 예정까지 미리 적히므로, '입력 대기' 판정 근거가 아니라 참고 표시로만 쓴다.
LOADS_COL = {"입병·살균": ("입병일", None), "접종": ("접종일", None),
             "팽이 균긁기": ("균긁기일", "팽이"), "새송이 균긁기": ("균긁기일", "새송이"),
             "권지(생육실 입실)": ("권지일", None)}


def _loads_has(L, item, d):
    """정규철 재배관리에 그 항목·그 날짜 기록이 있나"""
    if L is None or L.empty or item not in LOADS_COL:
        return False
    col, crop = LOADS_COL[item]
    if col not in L:
        return False
    x = L if crop is None or "crop" not in L else L[L["crop"] == crop]
    if x.empty:
        return False
    return bool((pd.to_datetime(x[col], errors="coerce").dt.normalize() == d).any())


def _check_sources():
    from . import etl_retort
    src = {}
    for name in ("bottling", "cult_inoc", "spawn_tanks", "cult_scrape_paengi", "cult_scrape_ss", "cult_kwonji", "paengi_daily", "paengi_harvest", "ss_daily"):
        src[name] = etl_logs.load(name)
    h2 = etl_logs.load("paengi2_harvest")               # 제2농장: 수확이 있는 날만 (빈 날짜 시트는 기록으로 치지 않음)
    src["paengi2_harvest"] = h2[pd.to_numeric(h2["bottles"], errors="coerce").fillna(0) > 0] if not h2.empty else h2
    # 팽이 균긁기·권지는 배양소관리에 아직 안 적힌 날을 재배일보로 잇는다 (v1.41.0)
    src["cult_scrape_paengi"] = scrapes_paengi_raw()
    src["cult_kwonji"] = kwonji_paengi_raw()
    L = etl_logs.load("ledger")
    if not L.empty:
        L = L[L["kg"].fillna(0) > 0]
        src["ledger_p"] = L[L["crop"] == "팽이"]; src["ledger_s"] = L[L["crop"] == "새송이"]
    else:
        src["ledger_p"] = src["ledger_s"] = pd.DataFrame()
    CY = etl_retort.load_cycles()
    if not CY.empty:
        CY = CY.copy(); CY["d"] = CY.start.dt.normalize()
    src["cycles"] = CY
    E = env_daily()
    if not E.empty:
        E = E[E["rows"] > 0] if "rows" in E else E
    src["env"] = E
    src["loads"] = loads_all()
    return src


def daily_checklist(date, days=7, src=None, today=None):
    """date 부터 거꾸로 days일의 항목별 기록 표.
    반환: (표 [구분, 항목, 날짜1..날짜N], 기대여부 dict, 상태 dict)
    기대 규칙: 지난 8주 같은 요일에 기록이 절반 이상 있었으면 '기록이 있어야 하는 날'.
    상태: state[항목][날짜] = (상태, 재배관리에도 기록 있음)
          상태 = "ok" 기록 있음 / "none" 원래 없는 날 / "wait" 입력 대기 / "miss" 빠짐
    '입력 대기'는 오늘 기준 유예 일수(CHECK_LAG) 안이라 아직 안 적었을 수 있는 경우다."""
    src = src or _check_sources()
    end = pd.Timestamp(date).normalize()
    now = pd.Timestamp(today).normalize() if today is not None else pd.Timestamp.today().normalize()
    dates = [end - pd.Timedelta(days=i) for i in range(days)]
    L = src.get("loads")
    rows, expect, state = [], {}, {}
    for grp, item, ds, dcol, fn in CHECK_ITEMS:
        if not getattr(C, "SHOW_SS", True) and ("새송이" in grp or "새송이" in item):
            continue                                   # 새송이 재배 끝 — 화면에서 숨김 (v1.55.0)
        D = src.get(ds)
        rec = {"구분": grp, "항목": item}
        if D is None or D.empty or dcol not in D:
            for d in dates:
                rec[d] = None
            rows.append(rec); expect[item] = {d: False for d in dates}
            state[item] = {d: ("none", False) for d in dates}; continue
        dd = pd.to_datetime(D[dcol]).dt.normalize()
        # 요일별 기록 빈도 (최근 8주, 대상일 이전)
        hist = D[(dd < end - pd.Timedelta(days=0)) & (dd >= end - pd.Timedelta(weeks=8))]
        hd = pd.to_datetime(hist[dcol]).dt.normalize()
        wk = {}
        for w in range(7):
            n_weeks = 8
            has = hd[hd.dt.weekday == w].nunique()
            wk[w] = has >= n_weeks * 0.5
        expect[item], state[item] = {}, {}
        lag = CHECK_LAG.get(item, 0)
        for d in dates:
            g = D[dd == d]
            try:
                v = fn(g) if len(g) else None
            except Exception:
                v = f"{len(g)}건"
            rec[d] = v
            exp = wk.get(d.weekday(), False)
            expect[item][d] = exp
            corro = _loads_has(L, item, d) if v is None else False
            if v is not None:
                st = "ok"
            elif not exp:
                st = "none"
            elif (now - d).days <= lag:
                st = "wait"
            else:
                st = "miss"
            state[item][d] = (st, corro)
        rows.append(rec)
    return pd.DataFrame(rows), expect, state

# ───────────────────────── 솥 단위 입병 기록 ↔ 살균 사이클 ─────────────────────────
def _balsil_no(v):
    """솥 기록의 발이실 칸 → 발이실 번호. '2동8'·'1-3'(새송이 재배사로 들어간 전환 방)은 발이실이 아니므로 빈칸 (v1.41.0)."""
    t = str(v).strip() if v is not None else ""
    m = re.fullmatch(r"(\d+)(?:\.0)?\s*(?:번|호|실)?", t)
    return float(m.group(1)) if m else np.nan


_LOADS_STAGE = (("입상수량", "sum"), ("권지수량", "sum"), ("수확일", "count"), ("접종온도", "count"))


def loads_all():
    """솥 단위 입병 기록 = 정규철 재배관리(loads) + 권석현 팽이재배일보 종합관리(kwon_loads) (v1.41.0).
    정규철 이사 퇴사로 재배관리 파일은 2026-10-31 입병분(균긁기는 10/5, 권지 9/16, 수확 9/3 입병분)에서 멈췄다.
    두 파일은 같은 서식이고 2026년 717솥이 모두 짝지어진다. 입병일(하루 4솥) 단위로 한쪽을 통째로 고른다 —
    균긁기·권지 칸은 '그날 행 중 아무 행'에 적는 것이라 칸 단위로 섞으면 병 수가 두 번 들어간다.
      · 재배관리에 그날 기록이 없으면 재배일보
      · 재배관리에는 비어 있는데 재배일보에는 있는 단계(균긁기 입상·권지·수확·접종온도)가 있으면 재배일보
      · 그 밖(재배관리가 다 채워진 예전 날짜)은 재배관리 그대로
    '출처' 열 = 재배관리 / 재배일보."""
    J = etl_logs.load("loads")
    K = etl_logs.load("kwon_loads")
    if K is None or K.empty:
        return J.assign(출처="재배관리") if not J.empty else J
    K = K[K["crop"] == "팽이"].copy() if "crop" in K else K.copy()
    if J.empty:
        return K.assign(출처="재배일보")
    Jp = J[J["crop"] == "팽이"]

    def stage(D):
        g = D.groupby("입병일")
        return pd.DataFrame({c: (pd.to_numeric(D[c], errors="coerce").groupby(D["입병일"]).sum() if how == "sum" else g[c].count())
                             for c, how in _LOADS_STAGE if c in D})
    a, b = stage(Jp), stage(K)
    use_k = set(b.index) - set(a.index)
    both = a.index.intersection(b.index)
    if len(both):
        aa, bb = a.loc[both].fillna(0), b.loc[both].fillna(0)
        more = pd.Series(False, index=both)
        for c in aa.columns.intersection(bb.columns):
            more |= (aa[c] <= 0) & (bb[c] > 0)
        if "입상수량" in aa and "입상수량" in bb:          # 균긁기를 이틀에 나눠 넣는데 재배관리에는 첫날 몫만 적힌 날
            more |= bb["입상수량"] > aa["입상수량"] + 1000
        use_k |= set(both[more.values])
    out = pd.concat([J[~((J["crop"] == "팽이") & J["입병일"].isin(use_k))].assign(출처="재배관리"),
                     K[K["입병일"].isin(use_k)].assign(출처="재배일보")], ignore_index=True)
    return out.sort_values(["crop", "입병일", "입병순번"]).reset_index(drop=True)


def loads_status(today=None, crop="팽이"):
    """솥 단위 기록이 어디까지 들어와 있는지 — 접종 배지온도·살균 지연 경고는 이 기록이 있어야 판정한다 (v1.41.0).
    반환 {"입병": 마지막 입병일, "접종온도": 접종온도가 적힌 마지막 접종일, "끊김일": 오늘 − 마지막 입병일(일), "끊김": 기준 넘김 여부, "출처": 마지막 줄의 출처}"""
    now = pd.Timestamp(today).normalize() if today is not None else pd.Timestamp.today().normalize()
    L = loads_all()
    out = {"입병": None, "접종온도": None, "끊김일": None, "끊김": True, "출처": None}
    if L is None or L.empty:
        return out
    X = L[(L["crop"] == crop) & (pd.to_datetime(L["입병일"]) <= now)]
    X = X[pd.to_numeric(X.get("살균수량"), errors="coerce").fillna(0) > 0] if "살균수량" in X else X
    if X.empty:
        return out
    last = pd.to_datetime(X["입병일"]).max()
    it = X[pd.to_numeric(X["접종온도"], errors="coerce").notna()] if "접종온도" in X else X.iloc[0:0]
    out.update({"입병": last, "접종온도": pd.to_datetime(it["접종일"]).max() if len(it) else None, "끊김일": int((now - last).days),
                "끊김": (now - last).days > int(C.RULES.get("loads_stale_days", 6)),
                "출처": X.loc[pd.to_datetime(X["입병일"]) == last, "출처"].iloc[0] if "출처" in X else None})
    return out


def stocked_no_data(today=None, env=None):
    """입상해 키우는 중인데 유니팜 자료가 안 들어오는 방 (v1.46.0).
    대상: 새송이 재배사로 옮긴 팽이(전환 방)의 지금 배치 — 입상 뒤 RULES['stocked_active_days'] 일 안이고 다음 입상이 없는 것.
    판정: 그 방의 마지막 유니팜 기록일이 전체 수집의 마지막 날보다 이르면(오늘 자료가 다른 방엔 있는데 이 방엔 없음) '자료 없음'.
    (진성 발이실·생육실처럼 가동 기록으로 판단하는 방은 이상 감시·카톡의 '기록 끊김'이 따로 본다 — 전환 방은 새송이를 끝내고 쉬던 방이라
    최근 가동률로는 잡히지 않아서 따로 만든 규칙. 2026-11-30 3번 재배사 C03~C10 통신 끊김 때 C03·C04·C05 에 팽이 입상.)
    반환 DataFrame[방, 입상일, 경과일, 병수, 마지막기록, 끊긴날수, 내용]"""
    cols = ["방", "입상일", "경과일", "병수", "마지막기록", "끊긴날수", "내용"]
    env = env_daily() if env is None else env
    if env is None or env.empty:
        return pd.DataFrame(columns=cols)
    now = pd.Timestamp(today).normalize() if today is not None else pd.Timestamp.today().normalize()
    latest = min(pd.Timestamp(env["date"].max()).normalize(), now)
    T = paengi_in_ss_rooms(env=env, today=now)
    if T is None or T.empty:
        return pd.DataFrame(columns=cols)
    T = T[T["다음입상"].isna() & (T["입상일"] <= now) & (T["경과일"] <= int(C.RULES.get("stocked_active_days", 45)))]
    last = env.groupby("room")["date"].max()
    rows = []
    for _, r in T.iterrows():
        if r["방"] in C.UNLINKED_ROOMS:                  # 일부러 연결하지 않는 방
            continue
        lr = last.get(r["방"])
        lr = pd.Timestamp(lr).normalize() if lr is not None and pd.notna(lr) else None
        if lr is not None and lr >= latest:
            continue
        gap = int((latest - lr).days) if lr is not None else None
        since = f"유니팜 기록은 {lr:%m/%d}까지" if lr is not None else "유니팜 기록이 한 번도 없음"
        rows.append({"방": r["방"], "입상일": r["입상일"], "경과일": r["경과일"], "병수": r["병수"], "마지막기록": lr, "끊긴날수": gap,
                     "내용": f"{r['입상일']:%m/%d} 입상" + (f" {r['병수']:,.0f}병" if pd.notna(r["병수"]) else "") + f" · {since}"})
    return pd.DataFrame(rows, columns=cols).sort_values("방").reset_index(drop=True) if rows else pd.DataFrame(columns=cols)


def _fix_load_rates(L):
    """종합관리 loads 의 불량률을 기록 행 단위로 다시 계산 (제자리). 균긁기 칸은 솥별이 아니라 '그날 병을 어느 발이실에 몇 병 넣었나'이다."""
    if "긁기불량" not in L:
        return L
    b, n = pd.to_numeric(L["긁기불량"], errors="coerce"), pd.to_numeric(L.get("입상수량"), errors="coerce")
    tot = b.fillna(0) + n
    L["긁기불량률%"] = (100 * b / tot.where(tot > 0)).where(n.notna())
    if "권지불량" in L:
        kb, kn = pd.to_numeric(L["권지불량"], errors="coerce"), pd.to_numeric(L.get("권지수량"), errors="coerce")
        done = (L["권지일"].notna() if "권지일" in L else kb.notna()) & kb.notna() & kn.notna()
        kt = kb + kn                                   # 권지 기록 자체의 병수(불량+정상). 입상수량과 다른 묶음으로 적힌 행이 있어 이것을 분모로
        L["권지불량률%"] = (100 * kb / kt.where(kt > 0)).where(done)
    return L


def loads_daily(L):
    """종합관리 loads → 입병일(하루, 보통 4솥) 단위 표. 균긁기·권지 불량은 솥별이 아니라 입병일 단위로만 정확하다 (v1.24.8).
    긁기불량률 = Σ긁기불량 ÷ Σ(긁기불량+입상수량), 권지불량률 = Σ권지불량 ÷ Σ(권지불량+권지수량)(권지까지 끝난 기록), 합계 = 1 − (1−긁기)(1−권지).
    '기록률' = (긁기불량+입상수량) ÷ 접종수량 — 0.95 미만이면 그날 병이 아직 다 입상되지 않은 것(진행 중)."""
    if L is None or L.empty:
        return pd.DataFrame()
    L = _fix_load_rates(L.copy())
    num = lambda c: pd.to_numeric(L[c], errors="coerce") if c in L else pd.Series(np.nan, index=L.index)
    L["_b"], L["_n"], L["_kb"] = num("긁기불량"), num("입상수량"), num("권지불량")
    kdone = L["권지불량률%"].notna() if "권지불량률%" in L else pd.Series(False, index=L.index)
    L["_kn"] = (L["_kb"] + num("권지수량")).where(kdone)
    L["_kbb"] = L["_kb"].where(kdone)
    _s = lambda v: str(int(v)) if isinstance(v, (float, np.floating)) and float(v).is_integer() else str(v)
    joined = lambda s: " · ".join(dict.fromkeys(_s(v) for v in s if pd.notna(v) and str(v) not in ("", "nan", "None")))
    seq = lambda s: "·".join(_s(v) for v in s if pd.notna(v) and str(v) not in ("", "nan", "None"))
    _sum1 = lambda s: s.sum(min_count=1)           # 기록이 하나도 없으면 0 이 아니라 빈칸
    dts = lambda s: " · ".join(dict.fromkeys(pd.to_datetime(s.dropna()).dt.strftime("%m/%d")))
    agg = dict(솥수=("입병일", "size"), 살균기=("살균기NO", seq), 살균수량=("살균수량", "sum"), 접종수량=("접종수량", "sum"),
               pH=("pH", "mean"), 수분=("수분", "mean"), 배지품온=("배지품온", "mean"), 충진시간=("충진시간", "mean"), 함량=("함량", "mean"),
               접종일=("접종일", "min"), 종균=("종균", joined), 접종온도=("접종온도", "mean"), 균긁기일=("균긁기일", dts), 발이실=("발이실", joined),
               긁기불량=("_b", _sum1), 입상수량=("_n", _sum1), 기록행=("_n", "count"), 권지불량=("_kbb", _sum1), 권지대상=("_kn", _sum1), 권지기록=("_kn", "count"),
               비고=("긁기비고", joined))
    if "F0" in L:
        agg.update(F0최소=("F0", "min"), 이차유지최소=("2차유지분", "min"), 중단=("중단횟수", "sum"), 살균연결=("F0", "count"))
    agg = {k: v for k, v in agg.items() if v[0] in L}
    D = L.groupby(["crop", "입병일"]).agg(**agg).reset_index()
    tot = D["긁기불량"].fillna(0) + D["입상수량"]
    D["기록률"] = (tot / D["접종수량"].where(D["접종수량"] > 0)).round(3)
    ok = (D["기록행"] > 0) & (tot > 0)
    D["긁기불량률%"] = (100 * D["긁기불량"] / tot).where(ok).round(2)
    kok = D["권지기록"] > 0
    D["권지불량률%"] = (100 * D["권지불량"] / D["권지대상"].where(D["권지대상"] > 0)).where(kok).round(2)
    # 합계: 접종한 병 중 균긁기 또는 권지에서 버려진 비율 = 1 − (1−긁기)(1−권지)
    D["합계불량률%"] = (100 * (1 - (1 - D["긁기불량률%"] / 100) * (1 - D["권지불량률%"] / 100))).round(2)
    D["진행중"] = ok & (D["기록률"] < 0.95)
    D["상태"] = np.select([D["기록행"] == 0, D["진행중"], (D["권지기록"] == 0) & (D["crop"] == "팽이")], ["균긁기 전", "균긁기 진행 중", "권지 전"], "")
    return D


@_memo("all")
def loads_with_cycles():
    """재배 관리자 종합관리의 솥 단위 입병 기록(loads_all — 정규철 재배관리 + 권석현 재배일보)에 같은 날·같은 살균기의 살균 사이클을 붙인다.
    한 살균기가 하루 두 번 돌면 입병 종료 시각 뒤에 시작한 사이클 중 가장 가까운 것을 짝짓는다."""
    from . import etl_retort
    L = loads_all()
    if L.empty:
        return pd.DataFrame()
    L = L.copy()
    L["unit"] = L["살균기NO"].astype(str).str.extract(r"(\d)")[0].map(lambda x: f"{x}호기" if pd.notna(x) else None)
    # 불량률은 균긁기 기록 행 단위(그날 병 중 그 발이실로 간 몫)로: 긁기불량 ÷ (긁기불량+입상수량) (v1.24.8)
    # 권지불량률 = 권지불량 ÷ (권지불량+권지수량). 예전에는 긁기불량 ÷ 그 행 솥의 살균수량이라, 4솥치 불량이 한 행에 적힌 날은 181%처럼 나왔다.
    _fix_load_rates(L)
    CY = etl_retort.load_cycles()
    if CY.empty:
        return L
    C = CY[CY.get("구분", "배지") != "액탱크"].copy(); C["d"] = C.start.dt.normalize()
    # 예열 때문에 스팀은 입병이 끝나기 전에 켜질 수 있다 → 100℃ 도달 시각(시작+승온)이 입병 종료 뒤인 사이클을 짝짓는다
    C["cross"] = C.start.dt.hour * 60 + C.start.dt.minute + C["승온분"].fillna(0)
    C = C.sort_values("cross")
    used = set(); rows = []
    for i, r in L.sort_values(["입병일", "입병종료"]).iterrows():
        cand = C[(C.d == r["입병일"]) & (C.unit == r["unit"]) & (~C.index.isin(used))]
        pick = None
        if len(cand):
            after = cand[cand.cross >= (r["입병종료"] if pd.notna(r["입병종료"]) else 0) - 15]
            pick = after.iloc[0] if len(after) else cand.iloc[-1]
        if pick is not None:
            used.add(pick.name)
            rows.append({"idx": i, "살균시작": pick.start, "살균완료": pick.end, "F0": pick.F0, "2차유지분": pick["2차유지분"], "1차유지분": pick["1차유지분"],
                         "최고온도": pick.최고온도, "총가동분": pick.총가동분, "중단횟수": pick.get("중단횟수", 0), "살균구분": pick.get("구분", "배지")})
    M = pd.DataFrame(rows).set_index("idx") if rows else pd.DataFrame()
    return L.join(M) if not M.empty else L


def paengi_batch_pots(L, ipsang, balsil):
    """배치(입상일=균긁기일, 발이실) ↔ 솥 단위 기록(정규철) 잇기.
    기록 구조: 하루 4솥이 각각 한 행(살균수량·접종수량은 솥별로 정확). 균긁기 칸은 솥별이 아니라
    '그날 병 전체를 어느 방에 며칠에 나눠 넣었나'를 그날 행들 중 아무 행에나 적은 것이다.
    그래서 한 방(배치)은 보통 두 입병일의 병으로 채워진다(전날 남은 것 + 그날 것).
    반환 (pots, events):
      events — 이 방·이 날짜의 균긁기 기록 행: 입병일별 입상수량·긁기불량·권지수량·권지불량
      pots   — 기여한 입병일의 솥 전부(4솥씩) + 기여병수(그날 중 이 방으로 간 병 수)·기여비율"""
    if L is None or L.empty:
        return pd.DataFrame(), pd.DataFrame()
    P = L[L.crop == "팽이"].copy()
    P["발이실n"] = P["발이실"].map(_balsil_no)
    return _batch_pots(P, pd.to_datetime(P["균긁기일"]), ipsang, balsil)


def _batch_pots(P, d, ipsang, balsil):
    """paengi_batch_pots 의 본체. P = 팽이 솥 기록(발이실n 열 있음), d = P 의 균긁기일(날짜형).
    loads_stage_for_paengi 는 배치 600여 개마다 이 함수를 부르므로, 표 복사·발이실 번호 풀이를 한 번만 하고 여기로 바로 온다 (v1.60.0)."""
    ev = P[(d == pd.Timestamp(ipsang)) & (P["발이실n"] == balsil)].copy()
    if ev.empty:
        return pd.DataFrame(), pd.DataFrame()
    contrib = ev.groupby("입병일")["입상수량"].sum()
    pots = P[P["입병일"].isin(contrib.index)].copy().sort_values(["입병일", "입병순번"] if "입병순번" in P else ["입병일"])
    day_tot = pots.groupby("입병일")["접종수량"].transform("sum")
    pots["기여병수"] = pots["입병일"].map(contrib)
    pots["기여비율"] = pots["기여병수"] / day_tot.where(day_tot > 0)
    return pots, ev


def loads_stage_for_paengi(K):
    """팽이 배치마다 기여한 입병일의 솥 전부를 모아 배지·살균·접종 지표를 붙인다 (paengi_batch_pots 기준).
    배지 pH·수분·품온·함량·충진·접종온도는 솥 평균을 입병일 기여비율로 가중, 살균 F0·유지분·최고온도는 최소, 중단은 합."""
    L = loads_with_cycles()
    if L.empty or K.empty:
        return K
    P = L[L.crop == "팽이"].copy()
    P["발이실n"] = P["발이실"].map(_balsil_no)
    P["_d"] = pd.to_datetime(P["균긁기일"])
    rows = []
    for _, b in K.iterrows():
        pots, ev = _batch_pots(P, P["_d"], b["입상일"], b["발이실"])
        if pots.empty:
            continue
        w = pots["기여비율"].fillna(0)
        wm = lambda c: float(np.average(pd.to_numeric(pots[c], errors="coerce").fillna(pots[c].astype(float).mean()), weights=w)) if c in pots and pots[c].notna().any() and w.sum() > 0 else np.nan
        joined = lambda c: ",".join(sorted({str(int(v)) if isinstance(v, (int, float, np.integer, np.floating)) and float(v).is_integer() else str(v)
                                            for v in pots[c] if pd.notna(v) and str(v) not in ("", "nan", "None")})) or None
        r = {"bid": b.bid, "배지pH": wm("pH"), "배지수분": wm("수분"), "배지품온": wm("배지품온"), "충진시간": wm("충진시간"), "배지함량": wm("함량"),
             "접종온도": wm("접종온도"), "솥수": len(pots), "살균기": joined("살균기NO"), "혼합기": joined("혼합기"),
             "입병일": pots["입병일"].min(), "입병일수": pots["입병일"].nunique(), "입병수량": pots["살균수량"].sum(),
             "접종수량_솥": pots["접종수량"].sum(), "접종LOSS_솥": pots["접종LOSS"].sum(), "기여병수": ev["입상수량"].sum(),
             "종균_솥": joined("종균") if "종균" in pots else None}
        for src, dst in (("설정1차온도", "살균1차온도"), ("설정1차분", "살균1차분"), ("설정2차온도", "살균2차온도"), ("설정2차분", "살균2차분")):
            if src in pots:
                r[dst] = pots[src].dropna().iloc[0] if pots[src].notna().any() else np.nan
        if "F0" in pots:
            r.update({"살균F0_솥": pots["F0"].min(), "살균2차유지_솥": pots["2차유지분"].min(), "살균최고온도_솥": pots["최고온도"].min(), "살균중단_솥": pots["중단횟수"].sum()})
        rows.append(r)
    if not rows:
        return K
    G = pd.DataFrame(rows)
    K = K.merge(G, on="bid", how="left")
    # 솥 단위 살균값이 있으면 날짜 기준값을 덮어쓴다
    for a, b in (("살균F0", "살균F0_솥"), ("살균2차유지분", "살균2차유지_솥"), ("살균최고온도", "살균최고온도_솥"), ("살균중단", "살균중단_솥")):
        if b in K:
            if a not in K:
                K[a] = np.nan
            K[a] = K[b].where(K[b].notna(), K[a]); K = K.drop(columns=[b])
    return K


def batch_materials(month, crop="팽이"):
    """원재료입고.xlsx 월 블록에서 그 달 작물의 재료 구성을 한 줄로. 반환 (구성 문자열(비율, 총 kg), 병당 재료비 원, 입병수) — 자료 없으면 (None, nan, nan).
    배치 단위 재료 기록은 없으므로 '입병한 달' 기준이다."""
    M = etl_logs.load("materials"); B = etl_logs.load("materials_block")
    if M.empty or "month" not in M:
        return None, np.nan, np.nan
    kg, won = f"{crop}_kg", f"{crop}_원"
    m = M[(M["month"] == month) & (pd.to_numeric(M.get(kg), errors="coerce") > 0)].copy()
    if m.empty:
        return None, np.nan, np.nan
    m[kg] = pd.to_numeric(m[kg], errors="coerce"); m = m.sort_values(kg, ascending=False)
    tot = m[kg].sum()
    parts = [f"{r['item']} {100 * r[kg] / tot:.0f}%" for _, r in m.iterrows() if 100 * r[kg] / tot >= 0.5]
    cost = pd.to_numeric(m.get(won), errors="coerce").sum() if won in m else np.nan
    n = np.nan
    if not B.empty and "month" in B and f"{crop}_입병수" in B:
        bb = B[B["month"] == month]
        if len(bb):
            n = pd.to_numeric(bb[f"{crop}_입병수"], errors="coerce").iloc[0]
    per = cost / n if (pd.notna(n) and n > 0 and pd.notna(cost)) else np.nan
    return " · ".join(parts) + f" (총 {tot:,.0f}kg)", per, n


def sales_from_ledger(skip=None, today=None):
    """포장실 생산 상세일지 '입출고내역'의 출고 줄 합계 → 월 매출 (v1.41.0).
    재배관리 매출분석 시트(정규철)는 이 장부를 달마다 옮겨 적은 것이다 — 2026-01~09 출고 kg·금액이 같다(금액 차이 0.3% 이내).
    skip = 이미 있는 (작물, 월) 은 빼고, 끝난 달만 낸다. '단가미입력%' = 출고 줄 가운데 금액이 아직 0 인 kg 비율(경락가가 늦게 적힌다 — 평소 2~3%)."""
    G = etl_logs.load("ledger")
    if G.empty or "type" not in G:
        return pd.DataFrame()
    now = pd.Timestamp(today) if today is not None else pd.Timestamp.today()
    O = G[(G["type"] == "출고") & G["month"].notna() & (G["month"] < now.strftime("%Y-%m"))].copy()
    if O.empty:
        return pd.DataFrame()
    O["kg"] = pd.to_numeric(O["kg"], errors="coerce").fillna(0); O["amt"] = pd.to_numeric(O["amt"], errors="coerce").fillna(0)
    O["_nokg"] = O["kg"].where(O["amt"] <= 0, 0)
    g = O.groupby(["crop", "month"]).agg(출고kg=("kg", "sum"), 매출원=("amt", "sum"), _nokg=("_nokg", "sum")).reset_index()
    g = g[(g["출고kg"] > 0) & (g["매출원"] > 0)]
    if skip:
        g = g[[(c, m) not in skip for c, m in zip(g["crop"], g["month"])]]
    if g.empty:
        return pd.DataFrame()
    g["단가kg"] = g["매출원"] / g["출고kg"]
    g["단가박스"] = (g["단가kg"] * 5.1).where(g["crop"] == "팽이")        # 매출분석 시트와 같은 셈(팽이 한 박스 5.1kg)
    g["단가미입력%"] = (100 * g["_nokg"] / g["출고kg"]).round(1)
    return g.drop(columns=["_nokg"]).assign(출처="상세일지")


def sales_monthly():
    """월별 매출·출고 + 원가(cost_monthly) → 병당 매출·원가·마진.
    매출은 재배관리 매출분석 시트(정규철, 2026-09 까지)가 기본, 그 뒤 달은 포장실 상세일지 출고 합계로 잇는다 (v1.41.0)."""
    S = etl_logs.load("sales")
    if not S.empty:
        S = S.assign(출처="매출분석")
    try:
        X = sales_from_ledger(skip=set(zip(S["crop"], S["month"])) if not S.empty else None)
    except Exception:
        X = pd.DataFrame()
    if not X.empty:
        S = pd.concat([S, X], ignore_index=True) if not S.empty else X
    if S.empty:
        return pd.DataFrame()
    S = S.rename(columns={"month": "월", "crop": "작물"})
    try:
        cost, _ = cost_monthly()
    except Exception:
        cost = pd.DataFrame()
    if cost is not None and not cost.empty:
        S = S.merge(cost[["월", "작물", "입병수", "합계"]].rename(columns={"합계": "병당원가"}), on=["월", "작물"], how="left")
        S["병당매출"] = S["매출원"] / S["입병수"]
        # 입병을 그만두는 달(2026-10 새송이: 입병 3.5만 병, 출하는 그대로)은 '매출 ÷ 그 달 입병수'가 뜻이 없다 → 빈칸 (v1.41.0)
        S = S.sort_values(["작물", "월"]).reset_index(drop=True)
        _med = S.groupby("작물")["입병수"].transform(lambda x: x.shift(1).rolling(6, min_periods=3).median())
        S.loc[S["입병수"] < 0.3 * _med, "병당매출"] = np.nan
        S["병당마진"] = S["병당매출"] - S["병당원가"]
        S["월원가"] = S["병당원가"] * S["입병수"]
    S["연"] = S["월"].str[:4]; S["월n"] = S["월"].str[5:].astype(int)
    return S.sort_values(["작물", "월"]).reset_index(drop=True)


# ───────────────────────── 냉각실 1분 곡선: 입고 → 식는 시간 ─────────────────────────
COOL_TARGET = 20.0      # '식었다'로 보는 온도. 설정(14~15℃)+2 는 만솥일 때 밤새 16.x℃에 머물러 기준이 흔들려서 20℃로 잰다
COOL_HOT = 22.0
COOL_RISE = 8.0
COOL_UNDER = C.RULES.get("overcool_c", 3.0)               # 설정보다 이만큼 낮으면 과냉
COOL_UNDER_MIN = int(C.RULES.get("overcool_min", 30))     # 과냉이 하루(또는 냉각 창) 이 분 이상이면 경고
COOL_UNDER_ALERT = bool(C.RULES.get("overcool_alert", False))  # 과냉을 경고로 낼지 (v1.54.2 끔 — 냉각실은 SYSNET 제어)
COOL_SLOW_RATIO = C.RULES.get("cool_slow_ratio", 1.3)     # 냉각 느림: 평소의 이 배이면서
COOL_SLOW_ADD = C.RULES.get("cool_slow_add_min", 60)      #           평소보다 이 분 넘게 더 걸릴 때


def cooling_slow(minutes, med):
    """냉각 소요분이 평소(med)보다 뚜렷이 긴가 — 이상 감시·배치 보고서가 같은 기준을 쓴다."""
    return bool(pd.notna(med) and pd.notna(minutes) and minutes > max(COOL_SLOW_RATIO * med, med + COOL_SLOW_ADD))


def env_minute(rooms=None, d1=None, d2=None):
    return etl_env.load_minute(rooms, d1, d2)


def cooling_events(M=None, target=COOL_TARGET, min_peak=28.0):
    """냉각실 1분 곡선에서 '뜨거운 솥 입고' 사건을 찾는다.
    사건 = 30분 안에 8℃ 넘게 올라 22℃ 이상이 되면 시작(그 30분의 최저점) → 20℃ 아래로 10분 연속이면 끝.
    끝나기 전에 또 오르면(다음 솥) 같은 사건으로 묶고 솥수를 센다. 소요분 = 마지막 솥이 들어온 뒤 최고점 → 20℃."""
    M = env_minute() if M is None else M
    out = []
    if M is None or M.empty:
        return pd.DataFrame(columns=["room", "입고일", "시작", "최고시각", "최고온도", "솥수", "도달", "소요분", "완료", "설정"])
    for room, g in M.dropna(subset=["temp"]).groupby("room"):
        g = g.sort_values("ts").reset_index(drop=True)
        ts = g.ts.values; T = pd.Series(g.temp.values.astype(float)).rolling(3, center=True, min_periods=1).median().values
        sp = pd.Series(g.sp_temp.values.astype(float)).ffill().values
        n, i = len(T), 30
        while i < n:
            if (ts[i] - ts[i - 30]) / np.timedelta64(1, "m") > 90:   # 기록이 끊긴 구간은 건너뛴다
                i += 1; continue
            lo = i - 30 + int(np.argmin(T[i - 30:i + 1]))
            if T[i] >= COOL_HOT and T[i] - T[lo] >= COOL_RISE:
                s, pk, ipk, pots, j = lo, T[i], i, 1, i
                armed, runmin, lastmax, ilast = False, T[i], T[i], i
                end, done = None, False
                while j < n - 1:
                    j += 1
                    if T[j] > pk:
                        pk, ipk = T[j], j
                    if not armed:
                        if T[j] > lastmax:
                            lastmax, ilast = T[j], j          # 마지막 솥 들어온 뒤의 최고점
                        if T[j] <= lastmax - 3:
                            armed, runmin = True, T[j]
                    else:
                        runmin = min(runmin, T[j])
                        if T[j] >= COOL_HOT and T[j] - runmin >= COOL_RISE:
                            pots += 1; armed, lastmax, ilast = False, T[j], j
                    if T[j] <= target and (T[j:j + 10] <= target).all():
                        end, done = j, True; break
                    if (ts[j] - ts[s]) / np.timedelta64(1, "h") > 30 or (ts[j] - ts[j - 1]) / np.timedelta64(1, "m") > 90:
                        end = j; break
                if end is None or (not done and end >= n - 1):
                    i = n; continue                       # 기록 끝에 걸린 사건은 아직 판정 못 함
                t0 = pd.Timestamp(ts[s])
                out.append({"room": room, "입고일": (t0 - pd.Timedelta(hours=4)).normalize(), "시작": t0, "최고시각": pd.Timestamp(ts[ipk]),
                            "최고온도": round(float(pk), 1), "솥수": pots, "마지막최고시각": pd.Timestamp(ts[ilast]), "마지막최고": round(float(lastmax), 1),
                            "도달": pd.Timestamp(ts[end]), "소요분": int((ts[end] - ts[ilast]) / np.timedelta64(1, "m")),     # 마지막 솥 최고점 → 20℃
                            "완료": done, "설정": float(sp[end]) if pd.notna(sp[end]) else np.nan})
                i = end + 1
            else:
                i += 1
    E = pd.DataFrame(out)
    return E[E["최고온도"] >= min_peak].reset_index(drop=True) if len(E) else E     # 문 여닫이 정도의 작은 봉우리는 뺀다


def cooling_typical(E, room, peak, before, pots=None, days=90, tol=6.0, min_n=5):
    """같은 방·같은 솥수·비슷한 최고온도(±tol)·직전 days일 사건의 소요분 중앙값/75%. 부족하면 조건을 하나씩 푼다."""
    if E is None or E.empty:
        return np.nan, np.nan, 0
    e = E[(E.room == room) & E["완료"] & (E["시작"] < before)]
    for d, t, use_pots in ((days, tol, True), (365, tol, True), (365, 99, True), (365, tol, False), (365, 99, False)):
        s = e[(e["시작"] >= before - pd.Timedelta(days=d)) & ((e["최고온도"] - peak).abs() <= t)]
        if use_pots and pots is not None:
            s = s[s["솥수"] == pots]
        if len(s) >= min_n:
            return float(s["소요분"].median()), float(s["소요분"].quantile(0.75)), int(len(s))
    return np.nan, np.nan, 0


def batch_cooling(pairs, M=None, E=None, rooms=("냉각1실", "냉각실2")):
    """배치의 (살균일, 접종일) 쌍마다: 냉각실 곡선 창(살균일 12:00 → 접종일 10:00), 그 안의 입고 사건과 판정, 접종 아침 온도.
    반환 [(쌍, 창 1분표, 사건표, 아침온도 dict)]"""
    out = []
    if not pairs:
        return out
    d_lo = min(a for a, _ in pairs) - pd.Timedelta(days=1); d_hi = max(c for _, c in pairs) + pd.Timedelta(days=1)
    M = env_minute(list(rooms), d_lo - pd.Timedelta(days=100), d_hi) if M is None else M
    if M is None or M.empty:
        return out
    E = cooling_events(M) if E is None else E
    for a, c in pairs:
        w0, w1 = a + pd.Timedelta(hours=12), c + pd.Timedelta(hours=10)
        W = M[(M.ts >= w0) & (M.ts <= w1)]
        ev = E[(E["시작"] >= w0) & (E["시작"] <= w1)].copy() if not E.empty else pd.DataFrame()
        rows = []
        for _, r in ev.iterrows():
            med, p75, nref = cooling_typical(E, r.room, r["최고온도"], r["시작"], pots=int(r["솥수"]))
            slow = bool(r["완료"]) and cooling_slow(r["소요분"], med)
            rows.append({**r.to_dict(), "평소분": med, "평소75분": p75, "기준수": nref, "느림": bool(slow)})
        morning = {}
        for room in rooms:
            g = W[W.room == room]
            m = g[(g.ts >= c + pd.Timedelta(hours=6)) & (g.ts < c + pd.Timedelta(hours=8))]["temp"]
            # 과냉: 설정보다 COOL_UNDER ℃ 넘게 낮은 분이 COOL_UNDER_MIN 분 이상 (배지가 너무 차가워도 문제)
            spv = g["sp_temp"].ffill()
            under = g[(g["temp"] < spv - COOL_UNDER)]
            morning[room] = {"아침": float(m.mean()) if len(m) else np.nan, "설정": float(spv.median()) if spv.notna().any() else np.nan,
                             "최저": float(g["temp"].min()) if len(g) else np.nan, "최저시각": g.loc[g["temp"].idxmin(), "ts"] if g["temp"].notna().any() else pd.NaT,
                             "과냉분": int(len(under)), "과냉": bool(len(under) >= COOL_UNDER_MIN)}
        out.append(((a, c), W, pd.DataFrame(rows), morning))
    return out


def sterilization_delays(P, L=None, CY=None):
    """솥별 '입병 끝 → 살균 시작' 대기분과 '살균 시작 → 100℃' 승온분을 평소와 비교. P: 배치 솥 표(loads 행).
    반환 DataFrame [입병일, 입병순번, unit, 대기분, 승온분, 승온평소, 대기이슈, 승온이슈]"""
    if P is None or P.empty:
        return pd.DataFrame()
    CY = etl_retort.load_cycles() if CY is None else CY
    med_rise = CY[CY["구분"] == "배지"].groupby("unit")["승온분"].median() if not CY.empty else pd.Series(dtype=float)
    rows = []
    for _, r in P.iterrows():
        end_t = pd.to_datetime(r["입병일"]) + pd.to_timedelta(r["입병종료"], unit="m") if pd.notna(r.get("입병종료")) else pd.NaT
        st = pd.to_datetime(r.get("살균시작")) if pd.notna(r.get("살균시작")) else pd.NaT
        wait = (st - end_t).total_seconds() / 60 if pd.notna(st) and pd.notna(end_t) else np.nan
        rise = np.nan; typ = np.nan
        if pd.notna(st) and not CY.empty:
            c = CY[(CY.unit == r.get("unit")) & (CY.start == st)]
            if len(c):
                rise = float(c.iloc[0]["승온분"]); typ = float(med_rise.get(r.get("unit"), np.nan))
        rows.append({"입병일": r["입병일"], "입병순번": r.get("입병순번"), "unit": r.get("unit"), "입병종료": end_t, "살균시작": st,
                     "대기분": wait, "승온분": rise, "승온평소": typ,
                     "대기이슈": bool(pd.notna(wait) and wait > 60), "승온이슈": bool(pd.notna(rise) and pd.notna(typ) and rise > typ + 25)})
    return pd.DataFrame(rows)


@_memo("all")
def process_alerts(d1, d2, E=None, L=None):
    """냉각·살균·접종 공정 경고 (d1~d2 날짜, 양끝 포함): 냉각 느림 / 냉각실 과냉(낮음, v1.54.2 부터 기본 꺼짐) / 살균 지연(입병 끝→살균 시작, 승온 늦음) / 접종 배지온도.
    반환 DataFrame [날짜, 분류, 방, 내용, 값, 심각도]"""
    d1, d2 = pd.Timestamp(d1).normalize(), pd.Timestamp(d2).normalize()
    out = []
    # 냉각실 1분 곡선
    M = env_minute(d1=d1 - pd.Timedelta(days=100), d2=d2 + pd.Timedelta(days=1))
    if M is not None and not M.empty:
        E = cooling_events(M) if E is None else E
        for _, r in E[(E["입고일"] >= d1) & (E["입고일"] <= d2)].iterrows():
            med, p75, n = cooling_typical(E, r.room, r["최고온도"], r["시작"], pots=int(r["솥수"]))
            if r["완료"] and cooling_slow(r["소요분"], med):
                out.append({"날짜": r["입고일"].date(), "분류": "냉각 느림", "방": r.room, "심각도": "중간",
                            "내용": f"{r['시작']:%H:%M} 입고분 {r.get('마지막최고', r['최고온도']):.0f}℃ → 20℃ {r['소요분'] / 60:.1f}시간 (평소 {med / 60:.1f}시간). 냉각 느림.", "값": int(r["소요분"])})
            elif not r["완료"]:
                out.append({"날짜": r["입고일"].date(), "분류": "냉각 느림", "방": r.room, "심각도": "중간",
                            "내용": f"{r['시작']:%H:%M} 입고분이 기록 안에서 20℃ 아래로 내려오지 않음", "값": None})
        Mw = M[(M.ts >= d1) & (M.ts < d2 + pd.Timedelta(days=1))].copy()
        Mw["sp"] = Mw.groupby("room")["sp_temp"].ffill()
        # 냉각실은 SYSNET 이 따로 제어 — uni-farm 센서 기준 과냉은 자주 떠 헷갈려 끔 (v1.54.2, config RULES overcool_alert)
        u = Mw[Mw["temp"] < Mw["sp"] - COOL_UNDER] if COOL_UNDER_ALERT else Mw.iloc[0:0]
        for (room, d), g in u.groupby(["room", u.ts.dt.normalize()]):
            if len(g) >= COOL_UNDER_MIN:
                i = g["temp"].idxmin()
                # 냉각실은 자체 시스템이 제어하고 uni-farm 센서는 모니터링용 — 실제 문제는 접종 때 배지온도로 본다(아래 '접종 배지온도') (v1.30.0)
                out.append({"날짜": d.date(), "분류": "냉각실 과냉", "방": room, "심각도": "낮음",
                            "내용": f"설정 {g['sp'].median():.0f}℃보다 {COOL_UNDER:.0f}℃ 넘게 낮은 시간 {len(g) // 60}시간 {len(g) % 60:02d}분 (최저 {g.loc[i, 'temp']:.1f}℃ {g.loc[i, 'ts']:%H:%M}) — uni-farm 모니터링 센서 기준, 참고용.", "값": int(len(g))})
    # 살균 지연 (솥 단위 기록)
    try:
        L = loads_with_cycles() if L is None else L
    except Exception:
        L = pd.DataFrame()
    if L is not None and not L.empty:
        P = L[(pd.to_datetime(L["입병일"]) >= d1) & (pd.to_datetime(L["입병일"]) <= d2)]
        D = sterilization_delays(P) if len(P) else pd.DataFrame()
        for _, r in (D.iterrows() if len(D) else []):
            unit = r["unit"] if isinstance(r["unit"], str) else "살균솥"
            crop = P.loc[P["입병일"].eq(r["입병일"]) & P["입병순번"].eq(r["입병순번"]), "crop"]
            crop = f"{crop.iloc[0]} " if len(crop) else ""
            if r["대기이슈"]:
                out.append({"날짜": pd.Timestamp(r["입병일"]).date(), "분류": "살균 지연", "방": unit, "심각도": "높음" if r["대기분"] > 180 else "중간",
                            "내용": f"{crop}순번{int(r['입병순번']) if pd.notna(r['입병순번']) else '?'}: 입병 {r['입병종료']:%H:%M} 완료 후 살균 {r['살균시작']:%H:%M} 시작 — {r['대기분'] / 60:.1f}시간 대기 (평소 10분 안). 살균 대기 지연.", "값": int(r["대기분"])})
            if r["승온이슈"]:
                out.append({"날짜": pd.Timestamp(r["입병일"]).date(), "분류": "살균 지연", "방": unit, "심각도": "중간",
                            "내용": f"{crop}순번{int(r['입병순번']) if pd.notna(r['입병순번']) else '?'}: 100℃까지 {r['승온분']:.0f}분 (평소 {r['승온평소']:.0f}분). 승온 지연(밀폐·압력 의심).", "값": int(r["승온분"])})
        out += inoc_temp_alerts(L, d1, d2)
    A = pd.DataFrame(out, columns=["날짜", "분류", "방", "심각도", "내용", "값"])
    return A.sort_values(["날짜", "분류"], ascending=[False, True]).reset_index(drop=True) if len(A) else A


def inoc_temp_alerts(L, d1, d2):
    """접종 시 배지온도 (종합관리 '접종온도', 솥 단위) — 너무 차갑거나(과냉) 덜 식은 채 접종한 솥을 접종일·작물별 한 줄로 (v1.30.0).
    기준: RULES inoc_temp_low~high 밖이면 중간, inoc_temp_low_hi 미만·inoc_temp_high_hi 초과면 높음."""
    R = C.RULES
    lo, hi = R.get("inoc_temp_low", 13.0), R.get("inoc_temp_high", 16.0)
    lo2, hi2 = R.get("inoc_temp_low_hi", 12.0), R.get("inoc_temp_high_hi", 17.0)
    if L is None or L.empty or "접종온도" not in L or "접종일" not in L:
        return []
    X = L.copy()
    X["접종일"] = pd.to_datetime(X["접종일"], errors="coerce")
    X["접종온도"] = pd.to_numeric(X["접종온도"], errors="coerce")
    X = X[(X["접종일"] >= d1) & (X["접종일"] <= d2) & X["접종온도"].notna()]
    out = []
    for (crop, d), g in X.groupby(["crop", "접종일"]):
        bad = g[(g["접종온도"] < lo) | (g["접종온도"] > hi)].sort_values("입병순번")
        if bad.empty:
            continue
        cold, hot = bad[bad["접종온도"] < lo], bad[bad["접종온도"] > hi]
        sev = "높음" if ((bad["접종온도"] < lo2) | (bad["접종온도"] > hi2)).any() else "중간"
        sq = lambda b: "·".join(f"{int(n)}" if pd.notna(n) else "?" for n in b["입병순번"])
        tv = lambda b: "·".join(f"{t:.1f}" for t in b["접종온도"])
        parts = []
        if len(hot):
            parts.append(f"덜 식음 — 순번 {sq(hot)} 배지 {tv(hot)}℃")
        if len(cold):
            parts.append(f"과냉 — 순번 {sq(cold)} 배지 {tv(cold)}℃")
        inb = pd.to_datetime(g["입병일"]).min()
        val = float(hot["접종온도"].max()) if len(hot) else float(cold["접종온도"].min())
        out.append({"날짜": d.date(), "분류": "접종 배지온도", "방": f"{crop} 접종", "심각도": sev,
                    "내용": f"{inb:%m/%d} 입병분 {len(g)}솥 중 {len(bad)}솥: " + " / ".join(parts)
                            + f" (기준 {lo:g}~{hi:g}℃, 그날 범위 {g['접종온도'].min():.1f}~{g['접종온도'].max():.1f}℃)", "값": val})
    return out
